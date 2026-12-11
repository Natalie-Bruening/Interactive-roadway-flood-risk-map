"""
Step 4b: Terrain susceptibility factors from the prepared DEM.

Inputs (from scripts/02_prepare_dem.py, all on the same 10 ft grid):
    <county>_dem_<res>.tif             original (clipped, resampled) DEM
    <county>_dem_<res>_breached.tif    hydrologically conditioned DEM
    <county>_flow_acc_sqft_<res>.tif   upstream catchment area, sq ft
    <county>_dem_change_<res>.tif      breached - original

Outputs (data/processed/):
    1. <county>_slope_<units>_<res>.tif
         Slope of the ORIGINAL DEM, so road embankments and road grade are kept.
    2. <county>_streams_<N>ac_<res>.tif
         Cells draining >= terrain.stream_threshold_acres (1 = stream, 0 = not).
    3. <county>_hand_ft_<res>.tif
         Height Above Nearest Drainage: how far (ft) a cell sits above the stream cell
         it drains to, along the D8 flow path of the breached DEM. Low HAND = floods first.
    4. <county>_stream_dist_ft_<res>.tif
         Straight-line distance (ft) to the nearest stream cell.
    5. <county>_sink_depth_ft_<res>.tif
         Depth (ft) of each closed depression in the ORIGINAL DEM (filled - original);
         0 outside depressions. Marks low spots where water ponds. Many of the deep ones are
         ponds behind road embankments that in reality have a culvert, so read it together
         with the culvert points below.
    6. <county>_breach_cuts.gpkg
         One point per group of connected cells where breaching cut >= culvert_min_cut_ft,
         at the deepest cell: likely culverts / drainage crossings under roads.

Caveats:
    - Streams come from flow accumulation, so a river entering the county only becomes a
      "stream" a short way downstream of the boundary (its upstream area is outside the grid).
      Replace with / burn in NHDPlus HR flowlines once they are downloaded.
    - HAND assumes every cell drains to a stream inside the grid.

Each step is skipped if its output already exists (use --overwrite to redo).

Usage:
    python scripts/03_terrain.py
    python scripts/03_terrain.py --overwrite
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio.windows import Window

from floodrisk.config import load_config
from floodrisk.pipeline import check_wbt, run_step, terrain_layers

SQFT_PER_ACRE = 43_560
ROWS_PER_CHUNK = 1024  # rows read at a time when scanning the DEM change raster


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Compute slope, streams, HAND, stream distance, sinks, culvert points.")
    p.add_argument("--overwrite", action="store_true", help="Recompute outputs that already exist")
    return p.parse_args()


def find_breach_cuts(dem_change: Path, output: Path, min_cut_ft: float, crs: str) -> None:
    """Write one point per connected cluster of cells cut >= min_cut_ft by breaching."""
    xs, ys, cuts = [], [], []
    with rasterio.open(dem_change) as src:
        nodata = src.nodata
        res = abs(src.res[0])
        for row_off in range(0, src.height, ROWS_PER_CHUNK):
            win = Window(0, row_off, src.width, min(ROWS_PER_CHUNK, src.height - row_off))
            a = src.read(1, window=win)
            mask = a <= -min_cut_ft
            if nodata is not None:
                mask &= a != nodata
            if not mask.any():
                continue
            r, c = np.nonzero(mask)
            x, y = rasterio.transform.xy(src.window_transform(win), r, c)  # cell centres
            xs.append(np.asarray(x))
            ys.append(np.asarray(y))
            cuts.append(-a[r, c].astype("float64"))

    if not xs:
        print(f"       no cells cut >= {min_cut_ft:g} ft; writing an empty layer")
        gpd.GeoDataFrame({"cut_ft": [], "n_cells": []}, geometry=[], crs=crs).to_file(output, driver="GPKG")
        return

    x, y, cut = np.concatenate(xs), np.concatenate(ys), np.concatenate(cuts)
    print(f"       {len(cut):,} cells cut >= {min_cut_ft:g} ft; grouping into clusters")

    # Slightly oversized cell squares so diagonal neighbours overlap (8-connectivity)
    h = res * 0.51
    merged = shapely.union_all(shapely.box(x - h, y - h, x + h, y + h))
    clusters = gpd.GeoDataFrame(geometry=list(shapely.get_parts(merged)), crs=crs)
    clusters["cluster_id"] = np.arange(len(clusters))

    cells = gpd.GeoDataFrame({"cut_ft": cut}, geometry=shapely.points(x, y), crs=crs)
    cells = gpd.sjoin(cells, clusters, how="inner", predicate="within").drop(columns="index_right")

    grouped = cells.groupby("cluster_id")["cut_ft"]
    pts = cells.loc[grouped.idxmax()].set_index("cluster_id")
    pts["n_cells"] = grouped.size()
    pts["mean_cut_ft"] = grouped.mean()
    pts = pts.reset_index()[["cluster_id", "cut_ft", "mean_cut_ft", "n_cells", "geometry"]]
    pts = pts.sort_values("cut_ft", ascending=False, ignore_index=True)
    pts[["cut_ft", "mean_cut_ft"]] = pts[["cut_ft", "mean_cut_ft"]].round(2)
    pts.to_file(output, driver="GPKG")
    print(f"       {len(pts):,} breach-cut points (max cut {pts['cut_ft'].max():,.1f} ft)")


def describe(path: Path, label: str) -> None:
    """Print quick summary statistics of a raster (sampled, so it stays fast)."""
    with rasterio.open(path) as src:
        step = max(1, src.height // 2000)  # ~2000 sampled rows
        a = src.read(1, out_shape=(src.height // step, src.width), masked=True)
    v = a.compressed()
    if v.size == 0:
        print(f"  {label:<22} (no data)")
        return
    q = np.percentile(v, [5, 50, 95])
    print(f"  {label:<22} min {v.min():>10,.1f}  p5 {q[0]:>9,.1f}  median {q[1]:>9,.1f}  "
          f"p95 {q[2]:>9,.1f}  max {v.max():>10,.1f}")


def main() -> None:
    args = parse_args()
    cfg = load_config()
    terr = cfg.raw.get("terrain", {})
    stream_acres = float(terr.get("stream_threshold_acres", 100))
    slope_units = str(terr.get("slope_units", "percent")).lower()
    min_cut_ft = float(terr.get("culvert_min_cut_ft", 3))
    if slope_units not in ("degrees", "percent"):
        sys.exit("ERROR: terrain.slope_units must be 'degrees' or 'percent'.")

    L = terrain_layers(cfg)

    # Inputs from 02_prepare_dem.py
    dem, breached, flow_acc, dem_change = L["dem"], L["breached"], L["flow_acc"], L["dem_change"]
    missing = [p.name for p in (dem, breached, flow_acc, dem_change) if not p.exists()]
    if missing:
        sys.exit(f"ERROR: missing {', '.join(missing)} in {cfg.processed_dir}. Run scripts/02_prepare_dem.py "
                 f"first (with the same dem_prep.resolution_ft).")

    # Outputs
    slope, streams, hand = L["slope"], L["streams"], L["hand"]
    stream_dist, sink_depth, breach_cuts = L["stream_dist"], L["sink_depth"], L["breach_cuts"]

    import whitebox  # imported here: first use downloads the WhiteboxTools binary

    wbt = whitebox.WhiteboxTools()
    wbt.set_verbose_mode(False)

    # ---- 1. Slope (original DEM: keeps embankments and road grade) -------------
    run_step(
        f"Slope ({slope_units})",
        slope,
        args.overwrite,
        lambda: check_wbt(wbt.slope(str(dem), str(slope), units=slope_units), "Slope"),
    )

    # ---- 2. Stream network from flow accumulation ------------------------------
    # zero_background so EuclideanDistance has real 0 cells to measure across
    run_step(
        f"Extract streams (>= {stream_acres:g} acres)",
        streams,
        args.overwrite,
        lambda: check_wbt(
            wbt.extract_streams(str(flow_acc), str(streams), threshold=stream_acres * SQFT_PER_ACRE,
                                zero_background=True),
            "ExtractStreams",
        ),
    )

    # ---- 3. HAND (breached DEM so every cell has a downhill path to a stream) ----
    run_step(
        "Height above nearest drainage (HAND)",
        hand,
        args.overwrite,
        lambda: check_wbt(wbt.elevation_above_stream(str(breached), str(streams), str(hand)),
                          "ElevationAboveStream"),
    )

    # ---- 4. Straight-line distance to streams ----------------------------------
    run_step(
        "Distance to nearest stream",
        stream_dist,
        args.overwrite,
        lambda: check_wbt(wbt.euclidean_distance(str(streams), str(stream_dist)), "EuclideanDistance"),
    )

    # ---- 5. Closed depressions in the original DEM (low spots) ------------------
    run_step(
        "Depression (sink) depth",
        sink_depth,
        args.overwrite,
        lambda: check_wbt(wbt.depth_in_sink(str(dem), str(sink_depth), zero_background=True), "DepthInSink"),
    )

    # ---- 6. Likely culverts / road crossings from breach cuts --------------------
    run_step(
        f"Breach-cut points (cut >= {min_cut_ft:g} ft)",
        breach_cuts,
        args.overwrite,
        lambda: find_breach_cuts(dem_change, breach_cuts, min_cut_ft, cfg.crs),
    )

    print("\nSummary (sampled):")
    describe(slope, f"slope ({'deg' if slope_units == 'degrees' else '%'})")
    describe(hand, "HAND (ft)")
    describe(stream_dist, "stream distance (ft)")
    describe(sink_depth, "sink depth (ft)")

    print(
        "\nDone. In QGIS, check:\n"
        f"  - {streams.name}: lines follow the valleys in the hillshade; North Fork Kentucky River "
        "is continuous except near where it enters the county\n"
        f"  - {hand.name}: near 0 along valley floors, rising up the hillsides; style 0-30 ft\n"
        f"  - {stream_dist.name}: values in feet (spot-check with the measure tool)\n"
        f"  - {sink_depth.name}: deep spots upstream of road embankments\n"
        f"  - {breach_cuts.name}: points where roads cross drainages (compare with aerial imagery)"
    )


if __name__ == "__main__":
    main()
