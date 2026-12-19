"""
Step 6: Flood susceptibility score for each road segment.

Input:  data/processed/<county>_road_segments.gpkg   (from 04_roads.py)
Output: data/processed/<county>_road_scores.gpkg     (layer "segments")
        All segment columns, plus:
          f_low_lying, f_stream_size, f_stream_proximity, f_crossing, f_depression, f_flatness
                       each factor scaled 0 (no concern) .. 1 (high concern)
          is_crossing  road crosses an NHDPlus stream, a likely culvert or a bridge
          is_bridge    a bridge from bridges.sources (config.yaml) is on the segment
          approach_hand_ft  lowest HAND of the adjacent non-crossing segments (bridges only)
          approach_pctile   highest score percentile of the adjacent non-crossing segments
          hand_used_ft HAND value the low_lying factor used
          da_used_sqmi drainage area the stream_size factor used
          score        weighted sum of the factors, 0-100
          score_class  Very low / Low / Moderate / High / Very high (score.class_breaks)
          score_pctile percentile rank of the score among the county's segments (0-100)
          top_factor   factor contributing most to the score

Bridges: the DEM has no bridge decks, so a bridge segment's own HAND is the stream bed. When
bridge files are configured, bridge segments use the HAND of the road approaches instead and a
smaller `crossing` factor (score.bridges); culverts and unmatched crossings are scored as before.
With no bridge files the scores are unchanged.

The score is a relative, terrain-based susceptibility index: which roads in the county are
most likely to flood in a given storm, not a probability or a depth. Rainfall (NOAA Atlas 14)
is not included yet; within one county it varies little, so terrain drives the differences.
Weights and breakpoints are in config.yaml under `score`, so they can be tuned once the
scores are checked against FEMA flood zones and July 2022 high-water marks.

Usage:
    python scripts/05_score.py
    python scripts/05_score.py --overwrite
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from floodrisk.bridges import add_bridge_columns, adjacent_pairs, neighbour_stat
from floodrisk.config import load_config
from floodrisk.pipeline import rel, run_step

FACTORS = ["low_lying", "stream_size", "stream_proximity", "crossing", "depression", "flatness"]
CLASS_LABELS = ["Very low", "Low", "Moderate", "High", "Very high"]
ACRES_PER_SQMI = 640


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Score road segments for flood susceptibility.")
    p.add_argument("--overwrite", action="store_true", help="Recompute outputs that already exist")
    return p.parse_args()


def ramp(x: pd.Series, lo: float, hi: float) -> pd.Series:
    """0 at or below lo, 1 at or above hi, linear between. NaN stays NaN."""
    return ((x - lo) / (hi - lo)).clip(0, 1)


def compute_factors(seg: gpd.GeoDataFrame, sc: dict) -> pd.DataFrame:
    """Scale each susceptibility factor to 0..1 (1 = most flood-prone)."""
    f = pd.DataFrame(index=seg.index)

    # Crossings: HAND is ~0 right at a bridge (no deck in the DEM) or culvert (breach cut through
    # the embankment), so use the segment's mean HAND there and the minimum elsewhere.
    is_bridge = seg["is_bridge"].astype(bool) if "is_bridge" in seg else pd.Series(False, index=seg.index)
    is_crossing = seg["crosses_stream"].astype(bool) | (seg["n_culverts"] > 0) | is_bridge
    hand = seg["hand_min_ft"].where(~is_crossing, seg["hand_mean_ft"])
    bc = sc.get("bridges", {})
    if is_bridge.any() and bc.get("approach_hand", True):
        # The deck is about as high as the road beside it, not the stream bed under it
        approach = seg["approach_hand_ft"]
        hand = hand.where(~is_bridge | approach.isna(), approach)
    lo, hi = sc.get("hand_ft", [0, 30])
    f["low_lying"] = 1 - ramp(hand, lo, hi)

    # Largest stream the road crosses or runs beside (within stream_size_max_dist_ft).
    # Culvert crossings without an NHDPlus line use the DEM catchment area (valid for small streams).
    near_ft = float(sc.get("stream_size_max_dist_ft", 1000))
    candidates = pd.concat([
        seg["crossing_da_sqmi"],
        seg["nearest_stream_da_sqmi"].where(seg["nearest_stream_ft"] <= near_ft),
        seg["major_stream_da_sqmi"].where(seg["major_stream_ft"] <= near_ft),
        (seg["local_da_acres"] / ACRES_PER_SQMI).where(seg["n_culverts"] > 0),
    ], axis=1)
    da = candidates.max(axis=1)
    lo, hi = sc.get("stream_da_sqmi", [0.1, 1000])
    f["stream_size"] = ramp(np.log10(da.clip(lower=1e-6)), np.log10(lo), np.log10(hi)).fillna(0)

    lo, hi = sc.get("stream_dist_ft", [0, 1000])
    f["stream_proximity"] = 1 - ramp(seg["nearest_stream_ft"], lo, hi)

    # Bridges still carry scour and debris risk, but less than a culvert that can plug and overtop
    f["crossing"] = is_crossing.astype(float).where(~is_bridge, float(bc.get("crossing_factor", 0.5)))

    lo, hi = sc.get("sink_depth_ft", [0, 3])
    f["depression"] = ramp(seg["sink_depth_max_ft"].fillna(0), lo, hi)

    if "slope_mean_pct" in seg:
        slope_pct = seg["slope_mean_pct"]
    elif "slope_mean_deg" in seg:
        slope_pct = np.tan(np.radians(seg["slope_mean_deg"])) * 100
    else:
        sys.exit("ERROR: road segments have no slope_mean_pct / slope_mean_deg column.")
    lo, hi = sc.get("slope_pct", [2, 15])
    f["flatness"] = 1 - ramp(slope_pct, lo, hi)

    f["is_crossing"] = is_crossing
    f["is_bridge"] = is_bridge
    f["hand_used_ft"] = hand
    f["da_used_sqmi"] = da
    return f


def combine(f: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Weighted mean of the factors (0-100), renormalising weights where a factor is missing."""
    w = pd.Series({k: float(weights.get(k, 0)) for k in FACTORS})
    if (w < 0).any() or w.sum() <= 0:
        sys.exit("ERROR: score.weights must be non-negative and not all zero.")
    vals = f[FACTORS]
    wmat = vals.notna().mul(w, axis=1)
    return (vals.fillna(0).mul(w, axis=1).sum(axis=1) / wmat.sum(axis=1)) * 100


def score_segments(cfg, seg_path: Path, output: Path, sc: dict) -> None:
    seg = gpd.read_file(seg_path, layer="segments")
    seg = add_bridge_columns(seg, cfg)
    f = compute_factors(seg, sc)
    score = combine(f, sc.get("weights", {}))

    breaks = [float(b) for b in sc.get("class_breaks", [20, 40, 60, 80])]
    if len(breaks) != len(CLASS_LABELS) - 1 or breaks != sorted(breaks):
        sys.exit(f"ERROR: score.class_breaks must be {len(CLASS_LABELS) - 1} increasing values.")
    bins = [-np.inf, *breaks, np.inf]

    w = pd.Series({k: float(sc.get("weights", {}).get(k, 0)) for k in FACTORS})
    contrib = f[FACTORS].fillna(0).mul(w, axis=1)

    out = seg.copy()
    for k in FACTORS:
        out[f"f_{k}"] = f[k].round(3)
    out["is_crossing"] = f["is_crossing"]
    out["is_bridge"] = f["is_bridge"]
    out["hand_used_ft"] = f["hand_used_ft"].round(2)
    out["da_used_sqmi"] = f["da_used_sqmi"].round(3)
    out["score"] = score.round(1)
    out["score_class"] = pd.cut(score, bins=bins, labels=CLASS_LABELS, right=False).astype(str)
    out["score_pctile"] = (score.rank(pct=True) * 100).round(1)
    out["top_factor"] = contrib.idxmax(axis=1).where(contrib.max(axis=1) > 0, "none")
    # How the roads beside each segment scored: 08_cutoff.py closes a bridge only if these close
    out["approach_pctile"] = neighbour_stat(out, out["score_pctile"], ~out["is_crossing"], "max",
                                            adjacent_pairs(out)).round(1)
    out.to_file(output, driver="GPKG", layer="segments")


def summarize(path: Path) -> None:
    s = gpd.read_file(path, layer="segments")
    s["mi"] = s["length_ft"] / 5280
    print(f"\nScore: median {s['score'].median():.1f}, p90 {s['score'].quantile(0.9):.1f}, "
          f"max {s['score'].max():.1f}")

    print("\nMiles by class:")
    by_class = s.groupby("score_class")["mi"].agg(["size", "sum"]).reindex(CLASS_LABELS).fillna(0)
    for label, row in by_class.iterrows():
        print(f"  {label:<10} {int(row['size']):>6,} segments  {row['sum']:>7,.1f} mi")

    print("\nShare of each route type's miles scored High or Very high:")
    hi = s["score_class"].isin(["High", "Very high"])
    rt = (s[hi].groupby("ROUTE_TYPE")["mi"].sum() / s.groupby("ROUTE_TYPE")["mi"].sum()).fillna(0)
    for k, v in rt.sort_values(ascending=False).items():
        print(f"  {k:<6} {v:>6.1%}")

    print("\nMost susceptible roads (miles of High/Very high):")
    lbl, name = s["ROUTE_LBL"].fillna(""), s["RD_NAME"].fillna("")
    s["road"] = (lbl + " " + name).where(lbl != name, lbl).str.strip()  # state routes: name == label
    top = s[hi].groupby("road").agg(mi=("mi", "sum"), max_score=("score", "max"))
    print(top.sort_values("mi", ascending=False).head(10).round(2).to_string())

    if "is_bridge" in s and s["is_bridge"].any():
        b = s[s["is_bridge"]]
        print(f"\nBridge segments: {len(b):,} ({b['mi'].sum():.1f} mi), median score {b['score'].median():.1f}, "
              f"{b['score_class'].isin(['High', 'Very high']).mean():.0%} High/Very high")

    print("\nTop factor among High/Very high segments:",
          s.loc[hi, "top_factor"].value_counts().to_dict())


def main() -> None:
    args = parse_args()
    cfg = load_config()
    sc = cfg.raw.get("score", {})
    slug, out = cfg.county_slug, cfg.processed_dir
    seg_path = out / f"{slug}_road_segments.gpkg"
    scores = out / f"{slug}_road_scores.gpkg"
    if not seg_path.exists():
        sys.exit(f"ERROR: {rel(seg_path)} not found. Run scripts/04_roads.py first.")

    run_step("Score road segments", scores, args.overwrite, lambda: score_segments(cfg, seg_path, scores, sc))
    summarize(scores)
    print(
        "\nDone. In QGIS, style "
        f"{scores.name} by score_class (or score, 0-100) and check that the High/Very high roads\n"
        "follow the valley floors along the North Fork, Troublesome Creek and Quicksand Creek."
    )


if __name__ == "__main__":
    main()
