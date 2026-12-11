"""
Step 5: Split roads into ~100 m segments and attach terrain and stream values to each.

Inputs:
    - KYTC All Roads centerlines (roads.path in config.yaml)
    - NHDPlus HR flowlines + VAA (nhdplus.gdb)
    - Rasters from 02_prepare_dem.py / 03_terrain.py, and the breach-cut points

Outputs (data/processed/):
    1. <county>_nhd_flowlines.gpkg
         NHDPlus HR flowlines within 1 mile of the county, 2D, EPSG:3089, with total
         drainage area (da_sqmi, includes area upstream of the county) and stream order.
    2. <county>_road_segments.gpkg   (layer "segments")
         One row per road segment, with the KYTC attributes in roads.keep_fields plus:

         seg_id, road_id, part      segment id; source road record; piece number within it
         length_ft
         elev_min_ft, elev_max_ft   road-surface elevation range (original DEM)
         grade_pct                  end-to-end road grade, |z_end - z_start| / length
         max_grade_pct              steepest grade over any roads.grade_window_ft stretch
         hand_min_ft, hand_mean_ft  height above nearest drainage (lowest point = floods first)
         slope_mean_<units>         mean terrain slope under the road
         stream_dist_min_ft         closest approach to the DEM-derived stream network
         sink_depth_max_ft          deepest closed depression the road passes through
         local_da_acres             largest DEM catchment area the road crosses (3x3 cell max).
                                    Only meaningful for small streams; see crossing_da_sqmi
         crosses_stream             road crosses an NHDPlus flowline (bridge or culvert)
         crossing_da_sqmi, crossing_stream
                                    total drainage area / name of the largest stream crossed
         nearest_stream_ft, nearest_stream_da_sqmi, nearest_stream_name
         major_stream_ft, major_stream_da_sqmi, major_stream_name
                                    nearest stream draining >= roads.major_stream_min_sqmi
         n_culverts, culvert_max_cut_ft
                                    breach-cut points (likely culverts) within
                                    roads.culvert_search_ft, assigned to their nearest segment
         valid_frac                 share of sample points with DEM data (should be ~1)

Caveats:
    - The bare-earth DEM has no bridge decks. Where a road crosses a bridge, the samples fall on
      the stream bed, so hand_min_ft drops to ~0 and max_grade_pct spikes. Use crosses_stream
      to recognise these segments when scoring (bridge data would fix this properly).
    - Elevation, HAND and slope are sampled at points every roads.sample_spacing_ft along the
      centerline, so they describe the 10 ft cells the line passes through.

Usage:
    python scripts/04_roads.py
    python scripts/04_roads.py --overwrite
"""

from __future__ import annotations

import argparse
import sys
import warnings
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
import shapely
from rasterio.windows import Window
from shapely.ops import substring

from floodrisk.config import REPO_ROOT, load_config
from floodrisk.pipeline import rel, run_step, terrain_layers

SQKM_PER_SQMI = 2.589988
SQFT_PER_ACRE = 43_560
FLOWLINE_BUFFER_FT = 5280  # keep streams just across the county line: they can be a road's nearest
CHUNK_ROWS = 1024  # raster rows read at a time when sampling


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Split roads into segments and attach terrain/stream values.")
    p.add_argument("--overwrite", action="store_true", help="Recompute outputs that already exist")
    return p.parse_args()


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------
def prepare_flowlines(cfg, county: gpd.GeoDataFrame, output: Path) -> None:
    """Clip NHDPlus HR flowlines to the county (+1 mile), join VAA, flatten to 2D, reproject."""
    nhd = cfg.raw.get("nhdplus", {})
    gdb = REPO_ROOT / nhd.get("gdb", "")
    if not gdb.exists():
        sys.exit(f"ERROR: NHDPlus HR geodatabase not found: {gdb} (see docs/data_sources.md).")
    exclude = [int(v) for v in nhd.get("exclude_ftypes", [420, 428, 566])]

    area = county.geometry.buffer(FLOWLINE_BUFFER_FT).union_all()
    src_crs = pyogrio.read_info(gdb, layer="NHDFlowline")["crs"]
    bbox = tuple(gpd.GeoSeries([area], crs=cfg.crs).to_crs(src_crs).total_bounds)
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Measured")  # Z/M geometries: M is dropped
        fl = gpd.read_file(gdb, layer="NHDFlowline", bbox=bbox,
                           columns=["NHDPlusID", "GNIS_Name", "FType", "FCode"])
        vaa = gpd.read_file(gdb, layer="NHDPlusFlowlineVAA", read_geometry=False,
                            columns=["NHDPlusID", "TotDASqKm", "StreamOrde"])

    fl = fl[~fl["FType"].isin(exclude)].merge(vaa, on="NHDPlusID", how="left")
    fl = fl.set_geometry(gpd.GeoSeries(shapely.force_2d(fl.geometry.values), index=fl.index, crs=fl.crs))
    fl = gpd.clip(fl.to_crs(cfg.crs), area)
    fl["da_sqmi"] = fl["TotDASqKm"] / SQKM_PER_SQMI
    fl = fl.rename(columns={"StreamOrde": "stream_order"})
    n_no_vaa = int(fl["TotDASqKm"].isna().sum())
    if n_no_vaa:
        print(f"       warning: {n_no_vaa} flowlines have no VAA drainage area")
    fl.to_file(output, driver="GPKG", layer="flowlines")
    print(f"       {len(fl):,} flowlines; largest: "
          f"{fl.loc[fl['da_sqmi'].idxmax(), 'GNIS_Name']} ({fl['da_sqmi'].max():,.0f} sq mi)")


def load_roads(cfg, county: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Read KYTC roads in the county, reprojected to the project CRS, as single LineStrings."""
    rc = cfg.raw.get("roads", {})
    path = REPO_ROOT / rc.get("path", "")
    if not path.exists():
        sys.exit(f"ERROR: roads file not found: {path} (see docs/data_sources.md).")
    keep = list(rc.get("keep_fields", []))
    exclude = list(rc.get("exclude_route_types", []))
    if exclude and "ROUTE_TYPE" not in keep:
        keep.append("ROUTE_TYPE")

    info = pyogrio.read_info(path)
    missing = [f for f in keep if f not in list(info["fields"])]
    if missing:
        sys.exit(f"ERROR: roads.keep_fields not in {path.name}: {missing}")

    bbox = tuple(county.to_crs(info["crs"]).total_bounds)
    roads = gpd.read_file(path, bbox=bbox, columns=keep)
    if exclude:
        roads = roads[~roads["ROUTE_TYPE"].isin(exclude)]
    roads = gpd.clip(roads.to_crs(cfg.crs), county).explode(ignore_index=True)
    # Clipping can leave points where a road just touches the county line
    roads = roads[(roads.geom_type == "LineString") & (roads.length > 0)].reset_index(drop=True)
    roads.insert(0, "road_id", np.arange(len(roads)))
    print(f"       {len(roads):,} road lines, {roads.length.sum() / 5280:,.1f} miles")
    return roads


# ---------------------------------------------------------------------------
# Segmenting and sampling
# ---------------------------------------------------------------------------
def split_segments(roads: gpd.GeoDataFrame, target_ft: float) -> gpd.GeoDataFrame:
    """Cut each road line into equal pieces as close to target_ft long as possible."""
    geoms, src, part = [], [], []
    for i, line in enumerate(roads.geometry.values):
        n = max(1, round(line.length / target_ft))
        if n == 1:
            geoms.append(line)
            src.append(i)
            part.append(0)
            continue
        d = np.linspace(0, line.length, n + 1)
        for k in range(n):
            geoms.append(substring(line, d[k], d[k + 1]))
            src.append(i)
            part.append(k)
    seg = roads.drop(columns="geometry").iloc[src].reset_index(drop=True)
    seg["part"] = part
    seg = gpd.GeoDataFrame(seg, geometry=geoms, crs=roads.crs)
    seg.insert(0, "seg_id", np.arange(len(seg)))
    seg["length_ft"] = seg.length
    return seg


def points_along(geoms: np.ndarray, spacing_ft: float):
    """Evenly spaced points (ends included) along each line.

    Returns (segment index, distance along segment, x, y) arrays, ordered by segment then distance.
    """
    lengths = shapely.length(geoms)
    n = np.maximum(2, np.ceil(lengths / spacing_ft).astype(int) + 1)
    seg_idx = np.repeat(np.arange(len(geoms)), n)
    k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    frac = k / np.repeat(n - 1, n)
    xy = shapely.get_coordinates(shapely.line_interpolate_point(geoms[seg_idx], frac, normalized=True))
    return seg_idx, frac * lengths[seg_idx], xy[:, 0], xy[:, 1]


def sample_raster(path: Path, x: np.ndarray, y: np.ndarray, radius: int = 0) -> np.ndarray:
    """Raster value under each point (NaN for nodata / outside the grid).

    With radius > 0, returns the max over the (2*radius+1)^2 cells around the point. Reads the
    raster in strips of rows so the whole grid is never in memory.
    """
    out = np.full(len(x), np.nan)
    with rasterio.open(path) as src:
        col, row = ~src.transform * (x, y)
        col = np.floor(col).astype(np.int64)
        row = np.floor(row).astype(np.int64)
        order = np.argsort(row, kind="stable")
        rows_sorted = row[order]
        first = max(0, int(rows_sorted[0]))
        last = min(src.height, int(rows_sorted[-1]) + 1)
        for r0 in range(first, last, CHUNK_ROWS):
            r1 = min(r0 + CHUNK_ROWS, src.height)
            i0, i1 = np.searchsorted(rows_sorted, [r0, r1])
            if i0 == i1:
                continue
            sel = order[i0:i1]
            w0, w1 = max(0, r0 - radius), min(src.height, r1 + radius)
            a = src.read(1, window=Window(0, w0, src.width, w1 - w0)).astype("float64")
            if src.nodata is not None:
                a[a == src.nodata] = np.nan
            best = np.full(len(sel), np.nan)
            for dr in range(-radius, radius + 1):
                for dc in range(-radius, radius + 1):
                    rr, cc = row[sel] + dr - w0, col[sel] + dc
                    ok = (rr >= 0) & (rr < a.shape[0]) & (cc >= 0) & (cc < src.width)
                    v = np.full(len(sel), np.nan)
                    v[ok] = a[rr[ok], cc[ok]]
                    best = np.fmax(best, v)
            out[sel] = best
    return out


def terrain_stats(seg: gpd.GeoDataFrame, L: dict[str, Path], spacing_ft: float, window_ft: float,
                  slope_col: str) -> pd.DataFrame:
    """Sample terrain rasters along every segment and summarise per segment."""
    seg_idx, dist, x, y = points_along(seg.geometry.values, spacing_ft)
    print(f"       sampling {len(x):,} points every {spacing_ft:g} ft")
    df = pd.DataFrame({"seg": seg_idx, "dist": dist})
    for key, col, radius in [("dem", "z", 0), ("hand", "hand", 0), ("slope", "slope", 0),
                             ("stream_dist", "sdist", 0), ("sink_depth", "sink", 0),
                             ("flow_acc", "facc", 1)]:
        df[col] = sample_raster(L[key], x, y, radius=radius)

    # Steepest grade over any ~window_ft stretch (k sample steps ahead, same segment)
    k = max(1, round(window_ft / spacing_ft))
    g = df.groupby("seg")
    dz = g["z"].shift(-k) - df["z"]
    dd = g["dist"].shift(-k) - df["dist"]
    df["local_grade"] = (dz.abs() / dd * 100).where(dd > 0)

    g = df.groupby("seg")
    stats = pd.DataFrame({
        "elev_min_ft": g["z"].min(),
        "elev_max_ft": g["z"].max(),
        "z_start": g["z"].first(),
        "z_end": g["z"].last(),
        "max_grade_pct": g["local_grade"].max(),
        "hand_min_ft": g["hand"].min(),
        "hand_mean_ft": g["hand"].mean(),
        slope_col: g["slope"].mean(),
        "stream_dist_min_ft": g["sdist"].min(),
        "sink_depth_max_ft": g["sink"].max(),
        "local_da_acres": g["facc"].max() / SQFT_PER_ACRE,
        "valid_frac": g["z"].count() / g.size(),
    })
    length = seg["length_ft"].to_numpy()[stats.index.to_numpy()]
    stats["grade_pct"] = (stats["z_end"] - stats["z_start"]).abs() / length * 100
    # Segments shorter than the grade window: fall back to the end-to-end grade
    stats["max_grade_pct"] = stats["max_grade_pct"].fillna(stats["grade_pct"])
    return stats.drop(columns=["z_start", "z_end"])


# ---------------------------------------------------------------------------
# Streams and culverts
# ---------------------------------------------------------------------------
def stream_stats(seg: gpd.GeoDataFrame, fl: gpd.GeoDataFrame, major_sqmi: float) -> pd.DataFrame:
    """Stream crossings and distance to the nearest (and nearest major) NHDPlus flowline."""
    fl = fl[["GNIS_Name", "da_sqmi", "geometry"]]
    s = seg[["geometry"]]
    out = pd.DataFrame(index=seg.index)

    # Crossings: keep the largest stream each segment intersects
    x = gpd.sjoin(s, fl, predicate="intersects", how="inner")
    x = x.sort_values("da_sqmi", ascending=False)
    x = x[~x.index.duplicated(keep="first")]
    out["crosses_stream"] = out.index.isin(x.index)
    out["crossing_da_sqmi"] = x["da_sqmi"]
    out["crossing_stream"] = x["GNIS_Name"]

    def nearest(lines: gpd.GeoDataFrame, prefix: str) -> None:
        n = gpd.sjoin_nearest(s, lines, how="inner", distance_col="dist_ft")
        n = n.sort_values("da_sqmi", ascending=False)  # ties: prefer the bigger stream
        n = n[~n.index.duplicated(keep="first")]
        out[f"{prefix}_ft"] = n["dist_ft"]
        out[f"{prefix}_da_sqmi"] = n["da_sqmi"]
        out[f"{prefix}_name"] = n["GNIS_Name"]

    nearest(fl, "nearest_stream")
    major = fl[fl["da_sqmi"] >= major_sqmi]
    if len(major):
        nearest(major, "major_stream")
    else:
        print(f"       warning: no flowlines drain >= {major_sqmi:g} sq mi")
    return out


def culvert_stats(seg: gpd.GeoDataFrame, cuts_path: Path, search_ft: float) -> pd.DataFrame:
    """Count breach-cut points (likely culverts) near each segment."""
    out = pd.DataFrame(index=seg.index)
    cuts = gpd.read_file(cuts_path)
    if cuts.empty:
        out["n_culverts"] = 0
        out["culvert_max_cut_ft"] = np.nan
        return out
    j = gpd.sjoin_nearest(cuts[["cut_ft", "geometry"]], seg[["geometry"]], how="inner",
                          max_distance=search_ft, distance_col="dist_ft")
    j = j[~j.index.duplicated(keep="first")]  # a point equidistant to two segments counts once
    agg = j.groupby("index_right").agg(n_culverts=("cut_ft", "size"), culvert_max_cut_ft=("cut_ft", "max"))
    out = out.join(agg)
    out["n_culverts"] = out["n_culverts"].fillna(0).astype(int)
    return out


# ---------------------------------------------------------------------------
def build_segments(cfg, county, L, flowlines_path: Path, output: Path) -> None:
    rc = cfg.raw.get("roads", {})
    slope_units = str(cfg.raw.get("terrain", {}).get("slope_units", "percent")).lower()
    slope_col = f"slope_mean_{'deg' if slope_units == 'degrees' else 'pct'}"

    roads = load_roads(cfg, county)
    seg = split_segments(roads, float(rc.get("segment_length_ft", 328)))
    print(f"       {len(seg):,} segments (median {seg['length_ft'].median():,.0f} ft)")

    terrain = terrain_stats(seg, L, float(rc.get("sample_spacing_ft", 5)),
                            float(rc.get("grade_window_ft", 50)), slope_col)
    fl = gpd.read_file(flowlines_path, layer="flowlines")
    streams = stream_stats(seg, fl, float(rc.get("major_stream_min_sqmi", 10)))
    culverts = culvert_stats(seg, L["breach_cuts"], float(rc.get("culvert_search_ft", 50)))

    seg = seg.join(terrain).join(streams).join(culverts)
    num = seg.select_dtypes("float").columns
    seg[num] = seg[num].round(2)
    seg.to_file(output, driver="GPKG", layer="segments")

    low_cov = int((seg["valid_frac"] < 0.9).sum())
    if low_cov:
        print(f"       warning: {low_cov} segments have DEM data at < 90% of their sample points")


def summarize(path: Path) -> None:
    seg = gpd.read_file(path, layer="segments")
    miles = seg["length_ft"].sum() / 5280
    print(f"\nSummary: {len(seg):,} segments, {miles:,.1f} miles")
    for col in ["hand_min_ft", "grade_pct", "max_grade_pct", "nearest_stream_ft", "major_stream_ft"]:
        if col in seg:
            q = seg[col].quantile([0.05, 0.5, 0.95])
            print(f"  {col:<20} p5 {q[0.05]:>8,.1f}  median {q[0.5]:>8,.1f}  p95 {q[0.95]:>8,.1f}")
    print(f"  crosses an NHDPlus stream: {seg['crosses_stream'].sum():,} segments")
    print(f"  with a likely culvert:     {(seg['n_culverts'] > 0).sum():,} segments")
    print(f"  HAND <= 5 ft somewhere:    {(seg['hand_min_ft'] <= 5).sum():,} segments "
          f"({seg.loc[seg['hand_min_ft'] <= 5, 'length_ft'].sum() / 5280:,.1f} mi)")


def main() -> None:
    args = parse_args()
    cfg = load_config()
    if not cfg.boundary or not cfg.boundary.exists():
        sys.exit("ERROR: set study_area.boundary in config.yaml (run scripts/00_get_county_boundary.py).")

    L = terrain_layers(cfg)
    needed = ["dem", "flow_acc", "slope", "hand", "stream_dist", "sink_depth", "breach_cuts"]
    missing = [L[k].name for k in needed if not L[k].exists()]
    if missing:
        sys.exit(f"ERROR: missing {', '.join(missing)}. Run scripts/02_prepare_dem.py and "
                 f"scripts/03_terrain.py first (with the current config.yaml settings).")

    county = gpd.read_file(cfg.boundary).to_crs(cfg.crs)
    slug, out = cfg.county_slug, cfg.processed_dir
    flowlines = out / f"{slug}_nhd_flowlines.gpkg"
    segments = out / f"{slug}_road_segments.gpkg"

    run_step("NHDPlus HR flowlines", flowlines, args.overwrite,
             lambda: prepare_flowlines(cfg, county, flowlines))
    run_step("Road segments", segments, args.overwrite,
             lambda: build_segments(cfg, county, L, flowlines, segments))

    summarize(segments)
    print(
        "\nDone. In QGIS, check:\n"
        f"  - {rel(segments)}: style by hand_min_ft (0-20 ft); low values should line the valley floors\n"
        f"  - segments with crosses_stream = true sit on bridges/culverts over {flowlines.name} lines\n"
        "  - spot-check a few grade_pct values against the hillshade / contours"
    )


if __name__ == "__main__":
    main()
