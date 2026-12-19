"""Bridge locations: attach them to road segments and find each segment's approach roads.

The bare-earth DEM has no bridge decks, so a road on a bridge samples the stream bed below it
(HAND ~0, grade spikes). Knowing which segments are bridges lets the score use the road
approaches instead, and lets the cut-off analysis close a bridge only when its approaches close.

Bridge files are listed in config.yaml under `bridges.sources` (any format GeoPandas reads, or a
CSV with latitude/longitude columns). Missing files are skipped, so the pipeline still runs
without them and gives the same scores as before.
"""

from __future__ import annotations

import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from floodrisk.config import REPO_ROOT

M_TO_FT = 3.280839895
COUNTY_BUFFER_FT = 500


# ---------------------------------------------------------------------------
# Reading bridge files
# ---------------------------------------------------------------------------
def _lower_cols(df: pd.DataFrame) -> dict[str, str]:
    return {str(c).lower(): c for c in df.columns}


def read_bridge_file(path: Path, crs: str) -> gpd.GeoDataFrame:
    """Read a bridge file into the project CRS."""
    if path.suffix.lower() == ".csv":
        df = pd.read_csv(path)
        cols = _lower_cols(df)
        lat = next((cols[c] for c in ("latitude", "lat", "latitude_dd", "y") if c in cols), None)
        lon = next((cols[c] for c in ("longitude", "lon", "long", "longitude_dd", "x") if c in cols), None)
        if lat is None or lon is None:
            sys.exit(f"ERROR: {path.name} has no latitude/longitude columns (expected decimal degrees).")
        df = df.dropna(subset=[lat, lon])
        g = gpd.GeoDataFrame(df, geometry=gpd.points_from_xy(df[lon], df[lat]), crs=4326)
    else:
        g = gpd.read_file(path)
        if g.crs is None:
            sys.exit(f"ERROR: {path.name} has no coordinate system; set one before using it.")
    g = g[g.geometry.notna() & ~g.geometry.is_empty]
    return g.to_crs(crs)


def bridge_length_ft(g: gpd.GeoDataFrame) -> pd.Series:
    """Bridge length in feet from whichever length column the file has (NaN if none)."""
    cols = _lower_cols(g)
    for name, k in (("structure_len_mt_049", M_TO_FT), ("length_m", M_TO_FT),
                    ("bridge_len_ft", 1.0), ("length_ft", 1.0)):
        if name in cols:
            return pd.to_numeric(g[cols[name]], errors="coerce") * k
    return pd.Series(np.nan, index=g.index)


# ---------------------------------------------------------------------------
# Matching bridges to segments
# ---------------------------------------------------------------------------
def match_source(seg: gpd.GeoDataFrame, g: gpd.GeoDataFrame, search_ft: float) -> pd.DataFrame:
    """Per segment: number of bridges and the longest, matching each bridge to the nearest
    segment that crosses an NHDPlus stream within search_ft (listed positions are often off)."""
    cand = seg.loc[seg["crosses_stream"].astype(bool), ["geometry"]]
    pts = gpd.GeoDataFrame({"len_ft": bridge_length_ft(g).to_numpy()},
                           geometry=g.geometry.values, crs=g.crs)
    j = gpd.sjoin_nearest(pts, cand, how="inner", max_distance=search_ft, distance_col="dist_ft")
    j = j.sort_values("dist_ft")
    j = j[~j.index.duplicated(keep="first")]  # equidistant ties: each bridge counts once
    agg = j.groupby("index_right").agg(n=("dist_ft", "size"), len_ft=("len_ft", "max"))
    print(f"       matched {len(j):,} of {len(pts):,} bridges to stream-crossing segments "
          f"(within {search_ft:g} ft)")
    return agg


def load_and_match(seg: gpd.GeoDataFrame, cfg, sources: list[dict]) -> pd.DataFrame:
    """Combine all configured bridge files into n_bridges / bridge_len_ft per segment."""
    out = pd.DataFrame({"n_bridges": 0, "bridge_len_ft": np.nan}, index=seg.index)
    county = gpd.read_file(cfg.boundary).to_crs(cfg.crs)
    area = county.geometry.buffer(COUNTY_BUFFER_FT).union_all()
    used = 0
    for src in sources:
        path = REPO_ROOT / str(src.get("path", ""))
        name = src.get("name", path.stem)
        if not path.is_file():
            print(f"       note: bridge file for '{name}' not found ({path.name}); skipped")
            continue
        g = read_bridge_file(path, cfg.crs)
        g = g[g.intersects(area)]
        print(f"       {name}: {len(g):,} bridges in/near the county")
        if g.empty:
            continue
        m = match_source(seg, g, float(src.get("search_ft", 100)))
        out.loc[m.index, "n_bridges"] += m["n"].astype(int).to_numpy()
        out.loc[m.index, "bridge_len_ft"] = np.fmax(out.loc[m.index, "bridge_len_ft"], m["len_ft"])
        used += 1
    out.attrs["sources_used"] = used
    return out


# ---------------------------------------------------------------------------
# Approach roads
# ---------------------------------------------------------------------------
def adjacent_pairs(seg: gpd.GeoDataFrame, snap_ft: float = 3.0) -> tuple[np.ndarray, np.ndarray]:
    """Pairs (i, j) of segments, as row positions, that share an end and have the same road name.

    The name test keeps side roads that meet at a bridge end out of the "approaches".
    Road records are often cut at bridges, so adjacency is by shared end, not by part number.
    """
    geoms = seg.geometry.values
    n = len(seg)
    ends = np.concatenate([shapely.get_point(geoms, 0), shapely.get_point(geoms, -1)])
    a, b = shapely.STRtree(ends).query(ends, predicate="dwithin", distance=snap_ft)
    i, j = a % n, b % n
    keep = i != j
    i, j = i[keep], j[keep]
    name = (seg["RD_NAME"].fillna("") if "RD_NAME" in seg else pd.Series("", index=seg.index)).to_numpy()
    same = name[i] == name[j]
    pairs = np.unique(np.column_stack([i[same], j[same]]), axis=0)
    return pairs[:, 0], pairs[:, 1]


def neighbour_stat(seg: gpd.GeoDataFrame, values: pd.Series, usable: pd.Series, how: str,
                   pairs: tuple[np.ndarray, np.ndarray]) -> pd.Series:
    """min/max of `values` over each segment's adjacent segments where `usable` is True (else NaN)."""
    i, j = pairs
    v = values.where(usable).to_numpy(dtype=float)
    df = pd.DataFrame({"i": i, "v": v[j]}).dropna()
    s = df.groupby("i")["v"].agg(how)
    out = np.full(len(seg), np.nan)
    out[s.index.to_numpy()] = s.to_numpy()
    return pd.Series(out, index=seg.index)


# ---------------------------------------------------------------------------
def add_bridge_columns(seg: gpd.GeoDataFrame, cfg) -> gpd.GeoDataFrame:
    """Add n_bridges, bridge_len_ft, is_bridge and approach_hand_ft to the road segments.

    approach_hand_ft is the lowest HAND among the adjacent non-crossing segments of the same
    road: the height of the road next to the bridge, which is about where the deck is.
    """
    seg = seg.copy()
    sources = list(cfg.raw.get("bridges", {}).get("sources", []))
    if not sources:
        print("       note: no bridges.sources in config.yaml; scoring without bridge data")
    b = load_and_match(seg, cfg, sources)
    seg["n_bridges"] = b["n_bridges"].astype(int)
    seg["bridge_len_ft"] = b["bridge_len_ft"].round(1)
    seg["is_bridge"] = seg["n_bridges"] > 0

    crossing = seg["crosses_stream"].astype(bool) | (seg["n_culverts"] > 0) | seg["is_bridge"]
    seg["approach_hand_ft"] = np.nan
    if seg["is_bridge"].any():
        pairs = adjacent_pairs(seg)
        approach = neighbour_stat(seg, seg["hand_min_ft"], ~crossing, "min", pairs).round(2)
        seg["approach_hand_ft"] = approach.where(seg["is_bridge"])
        have = seg.loc[seg["is_bridge"], "approach_hand_ft"].notna().sum()
        print(f"       {int(seg['is_bridge'].sum()):,} bridge segments; {int(have):,} have an approach HAND "
              f"(others keep the segment's mean HAND)")
    else:
        print("       no bridge segments found; scores are the same as without bridge data")
    return seg
