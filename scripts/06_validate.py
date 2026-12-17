"""
Step 7: Check the road flood susceptibility scores against FEMA flood maps and high-water marks.

Inputs:
    - data/processed/<county>_road_scores.gpkg   (from 05_score.py)
    - FEMA FIRM database (validation.fema_dir): S_FLD_HAZ_AR (flood zones), S_HWM (high-water
      marks at USGS gages, NGVD29), S_DATUM_CONV_PT (NGVD29 -> NAVD88 offsets)

Checks:
    1. FEMA floodplain agreement. Each segment gets the share of its length in the Special Flood
       Hazard Area (SFHA: Zones A/AE), in Zone AE, and in the 0.2% (500-yr) zone. Reports:
         - AUC: probability that a random SFHA segment scores higher than a random non-SFHA
           segment (0.5 = no better than chance, 1 = perfect ranking)
         - share of road miles in the SFHA by score class (should rise with the class)
         - how much of the SFHA road mileage the High/Very high classes capture
         - AUC of each factor on its own, and weights fitted to the FEMA floodplain with
           logistic regression, tested on a spatial split (west half vs east half)
    2. High-water marks. For each FEMA HWM (one is the July 2022 flood at Jackson), road segments
       within validation.hwm_radius_ft beside the same stream are split into "below the HWM"
       (flooded in that event) and "above", and their scores compared. Bridge/culvert segments
       are skipped: their DEM elevation is the stream bed, not the road.
    3. Flood reports (optional, validation.flood_reports). Roads named in July 2022 storm reports
       are matched to segments within validation.report_radius_ft of the report point. The share
       of those road miles rated High/Very high is compared with the whole county and with all
       roads within the same distance of the points. These reports were not used to tune the
       score. There are no "confirmed dry" roads, so no AUC is computed.

Read the FEMA results with care: FEMA only maps streams draining roughly 1 sq mi or more, and
most of Breathitt's SFHA is approximate Zone A. Small-hollow flash flooding (a big part of July
2022) is largely missing from the FEMA maps, so the suggested weights are not applied
automatically; they are a reference for tuning `score.weights` by hand.

Outputs:
    - data/processed/<county>_road_validation.gpkg (layer "segments"): scores + FEMA columns
    - outputs/validation/<county>_validation.md: tables for the write-up

Usage:
    python scripts/06_validate.py
    python scripts/06_validate.py --overwrite
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from floodrisk.config import REPO_ROOT, load_config
from floodrisk.pipeline import rel, run_step

FACTORS = ["low_lying", "stream_size", "stream_proximity", "crossing", "depression", "flatness"]
CLASS_LABELS = ["Very low", "Low", "Moderate", "High", "Very high"]
HIGH = ["High", "Very high"]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Validate road scores against FEMA flood zones and HWMs.")
    p.add_argument("--overwrite", action="store_true", help="Recompute outputs that already exist")
    return p.parse_args()


# ---------------------------------------------------------------------------
# Small statistics helpers (numpy only)
# ---------------------------------------------------------------------------
def auc(y: np.ndarray, s: np.ndarray) -> float:
    """ROC AUC via the rank-sum (Mann-Whitney) formula; ties count half. NaN scores dropped."""
    y, s = np.asarray(y, bool), np.asarray(s, float)
    ok = ~np.isnan(s)
    y, s = y[ok], s[ok]
    n_pos, n_neg = y.sum(), (~y).sum()
    if n_pos == 0 or n_neg == 0:
        return float("nan")
    ranks = pd.Series(s).rank(method="average").to_numpy()
    return float((ranks[y].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))


def fit_logit(X: np.ndarray, y: np.ndarray, l2: float = 1e-2, iters: int = 100) -> np.ndarray:
    """Logistic regression (intercept first) by Newton-Raphson with a small ridge penalty."""
    X1 = np.column_stack([np.ones(len(X)), X])
    b = np.zeros(X1.shape[1])
    pen = l2 * np.eye(X1.shape[1])
    pen[0, 0] = 0  # don't shrink the intercept
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(X1 @ b, -30, 30)))
        H = X1.T @ (X1 * (p * (1 - p))[:, None]) + pen
        step = np.linalg.solve(H, X1.T @ (y - p) - pen @ b)
        b += step
        if np.abs(step).max() < 1e-8:
            break
    return b


def md_table(df: pd.DataFrame) -> str:
    """Minimal Markdown table (avoids needing the tabulate package)."""
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for _, row in df.iterrows():
        lines.append("| " + " | ".join("" if pd.isna(v) else str(v) for v in row.tolist()) + " |")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# FEMA floodplain overlap
# ---------------------------------------------------------------------------
def overlap_frac(seg: gpd.GeoDataFrame, polys: gpd.GeoDataFrame, spacing_ft: float = 10) -> np.ndarray:
    """Share of each segment's length inside the polygons.

    Measured as the share of points (centres of equal pieces ~spacing_ft long) that fall inside,
    which is much faster than cutting the lines with FEMA's very detailed polygons.
    """
    if polys.empty:
        return np.zeros(len(seg))
    polys = gpd.GeoDataFrame(geometry=shapely.make_valid(polys.geometry.values), crs=seg.crs)
    n = np.maximum(1, np.ceil(seg.length.to_numpy() / spacing_ft).astype(int))
    idx = np.repeat(np.arange(len(seg)), n)
    k = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    pts = shapely.line_interpolate_point(seg.geometry.values[idx], (k + 0.5) / n[idx], normalized=True)
    hit = gpd.sjoin(gpd.GeoDataFrame(geometry=pts, crs=seg.crs), polys, predicate="within", how="inner")
    inside = np.zeros(len(idx))
    inside[hit.index.unique()] = 1  # polygons may overlap: count each point once
    return np.bincount(idx, weights=inside, minlength=len(seg)) / n


def add_fema_columns(seg: gpd.GeoDataFrame, fema_dir: Path, min_frac: float) -> gpd.GeoDataFrame:
    fz = gpd.read_file(fema_dir / "S_FLD_HAZ_AR.shp").to_crs(seg.crs)
    subty = fz["ZONE_SUBTY"].fillna("")
    seg = seg.copy()
    seg["fema_sfha_frac"] = overlap_frac(seg, fz[fz["SFHA_TF"] == "T"]).round(3)
    seg["fema_ae_frac"] = overlap_frac(seg, fz[fz["FLD_ZONE"] == "AE"]).round(3)
    seg["fema_500yr_frac"] = overlap_frac(seg, fz[(fz["FLD_ZONE"] == "X") & subty.str.contains("0.2")]).round(3)
    seg["in_sfha"] = seg["fema_sfha_frac"] >= min_frac
    seg["fema_zone"] = np.select(
        [seg["fema_ae_frac"] >= min_frac, seg["in_sfha"], seg["fema_500yr_frac"] >= min_frac],
        ["AE", "A", "X 0.2%"], default="X")
    return seg


# ---------------------------------------------------------------------------
# High-water marks
# ---------------------------------------------------------------------------
def load_hwms(fema_dir: Path, crs: str, county: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """FEMA high-water marks with elevations converted to NAVD88 (the DEM's datum).

    Some HWM points are digitised in the wrong place (Breathitt: two Jackson-gage HWMs sit ~11 mi
    south of the county). When a point lies outside the county but another HWM from the same USGS
    gage (8-digit id in LOC_DESC) lies inside, it is moved to that point and noted.
    """
    hwm = gpd.read_file(fema_dir / "S_HWM.shp").to_crs(crs)
    hwm["note"] = ""
    area = county.union_all()
    inside = hwm.within(area)
    gage = hwm["LOC_DESC"].fillna("").str.extract(r"(\d{8})")[0]
    for gid, grp in hwm.groupby(gage):
        good = grp[inside[grp.index]]
        for i in grp.index[~inside[grp.index]]:
            if good.empty:
                continue
            miles = hwm.geometry[i].distance(good.geometry.iloc[0]) / 5280
            hwm.loc[i, "geometry"] = good.geometry.iloc[0]
            hwm.loc[i, "note"] = f"FEMA point was {miles:.0f} mi away; moved to gage {gid}"
            inside[i] = True
    for i in hwm.index[~inside]:
        hwm.loc[i, "note"] = "outside the county; not checked"
    conv_path = fema_dir / "S_DATUM_CONV_PT.shp"
    hwm["elev_navd88_ft"] = hwm["ELEV"].astype(float)
    if conv_path.exists():
        conv = gpd.read_file(conv_path).to_crs(crs)
        conv = conv[(conv["FROM_DATUM"] == "NGVD29") & (conv["TO_DATUM"] == "NAVD88")]
        j = gpd.sjoin_nearest(hwm, conv[["CONVFACTOR", "geometry"]], how="left")
        j = j[~j.index.duplicated()]
        from_ngvd = hwm["V_DATUM"].eq("NGVD29")
        hwm.loc[from_ngvd, "elev_navd88_ft"] = hwm["ELEV"] + j["CONVFACTOR"].astype(float)
    elif hwm["V_DATUM"].eq("NGVD29").any():
        print("       warning: no S_DATUM_CONV_PT; NGVD29 HWMs used without datum conversion")
    return hwm


def hwm_check(seg: gpd.GeoDataFrame, hwm: gpd.GeoDataFrame, radius_ft: float) -> pd.DataFrame:
    """Compare scores of segments below vs above each HWM elevation."""
    rows = []
    centroids = seg.geometry.centroid
    for _, h in hwm.iterrows():
        if h["note"].startswith("outside"):
            near = pd.Series(False, index=seg.index)
        else:
            near = centroids.distance(h.geometry) <= radius_ft
        same_stream = (seg["nearest_stream_name"].eq(h["WTR_NM"]) | seg["major_stream_name"].eq(h["WTR_NM"]))
        s = seg[near & same_stream & ~seg["is_crossing"] & seg["elev_min_ft"].notna()]
        below = s["elev_min_ft"] <= h["elev_navd88_ft"]
        rows.append({
            "Event": f"{h['WTR_NM']}, {str(h['EVENT_DT'])[:10]}",
            "HWM (ft NAVD88)": round(h["elev_navd88_ft"], 1),
            "~Return period (yr)": h.get("APX_FREQ"),
            "Segments checked": len(s),
            "Below HWM": int(below.sum()),
            "Mean score below": round(s.loc[below, "score"].mean(), 1) if below.any() else None,
            "Mean score above": round(s.loc[~below, "score"].mean(), 1) if (~below).any() else None,
            "Below HWM rated High+": (f"{s.loc[below, 'score_class'].isin(HIGH).mean():.0%}"
                                      if below.any() else None),
            "AUC": round(auc(below.to_numpy(), s["score"].to_numpy()), 2),
            "Note": h["note"],
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Flood reports
# ---------------------------------------------------------------------------
def road_key(name: str) -> str:
    """Road name in KYTC style, without the road type: 'Puncheon Creek Rd' -> 'PUNCHEON CRK'."""
    words = {"FORK": "FRK", "CREEK": "CRK", "BRANCH": "BR", "ROAD": "RD"}
    parts = [words.get(w, w) for w in str(name).upper().split()]
    if parts and parts[-1] == "RD":
        parts = parts[:-1]
    return " ".join(parts)


def reports_check(seg: gpd.GeoDataFrame, path: Path, radius_ft: float, aliases: dict) -> list[str]:
    """Compare scores of road stretches named in flood reports with other roads.

    The CSV needs latitude, longitude, location and roads (names separated by ';') columns.
    """
    rep = pd.read_csv(path).fillna("")
    pts = gpd.GeoSeries(gpd.points_from_xy(rep["longitude"], rep["latitude"]), crs="EPSG:4269").to_crs(seg.crs)
    names, labels = seg["RD_NAME"].map(road_key), seg["ROUTE_LBL"].map(road_key)
    alias = {road_key(k): road_key(v) for k, v in aliases.items()}

    reported = pd.Series(False, index=seg.index)  # named road, near the report
    nearby = pd.Series(False, index=seg.index)    # any road, near the same reports
    by_road: dict[str, pd.Series] = {}
    unmatched: set[str] = set()
    n_named = n_used = 0
    for i, r in rep.iterrows():
        roads = [x.strip() for x in str(r["roads"]).split(";") if x.strip()]
        if not roads:
            continue
        n_named += 1
        close = seg.distance(pts[i]) <= radius_ft
        used = False
        for road in roads:
            key = alias.get(road_key(road), road_key(road))
            hit = close & ((names == key) | (labels == key))
            if not hit.any():
                unmatched.add(f"{road} ({r['location']})")
                continue
            used = True
            reported |= hit
            by_road[key] = by_road.get(key, pd.Series(False, index=seg.index)) | hit
        if used:
            n_used += 1
            nearby |= close

    out = ["## July 2022 flood reports", ""]
    if not reported.any():
        return out + ["No reported road names matched a road segment.", ""]

    mi = seg["length_ft"] / 5280
    hi = seg["score_class"].isin(HIGH)

    def row(label: str, m: pd.Series) -> dict:
        return {"Roads": label, "Road miles": round(mi[m].sum(), 1),
                "% of miles High+": f"{mi[m & hi].sum() / mi[m].sum():.0%}",
                "Median score": round(seg.loc[m, "score"].median(), 1)}

    summary = pd.DataFrame([row("Named in a report", reported),
                            row("All roads near the same reports", nearby),
                            row("Whole county", pd.Series(True, index=seg.index))])
    detail = pd.DataFrame([row(k, m) for k, m in sorted(by_road.items())]).rename(columns={"Roads": "Road"})
    out += [f"{n_used} of the {n_named} reports that name a road matched segments within "
            f"{radius_ft:,.0f} ft of the report point (from `{path.name}`, "
            f"{len(rep)} reports in all). These reports were not used to tune the score.", "",
            md_table(summary), "", "### By reported road", "", md_table(detail), ""]
    if unmatched:
        out += ["Not matched: " + "; ".join(sorted(unmatched)) + ".", ""]
    out += ["Report points are rounded to 0.01 degree, so a matched stretch can include road that did "
            "not flood. Roads without a report are not known to be dry.", ""]
    return out


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
def fema_tables(seg: gpd.GeoDataFrame, weights: dict) -> tuple[list[str], dict]:
    y = seg["in_sfha"].to_numpy()
    mi = seg["length_ft"] / 5280
    sfha_mi = seg["fema_sfha_frac"] * mi
    out: list[str] = []
    stats = {"auc": auc(y, seg["score"].to_numpy())}

    # By class
    g = pd.DataFrame({"cls": seg["score_class"], "mi": mi, "sfha_mi": sfha_mi}).groupby("cls")
    t = pd.DataFrame({"Road miles": g["mi"].sum(), "SFHA road miles": g["sfha_mi"].sum()}).reindex(CLASS_LABELS)
    t = t.fillna(0)
    t["% of class in SFHA"] = (t["SFHA road miles"] / t["Road miles"] * 100).round(1)
    t["% of all SFHA road miles"] = (t["SFHA road miles"] / t["SFHA road miles"].sum() * 100).round(1)
    t = t.round(1).reset_index().rename(columns={"cls": "Score class", "index": "Score class"})
    out += ["### Road miles in the FEMA 1% floodplain (SFHA) by score class", "", md_table(t), ""]
    hi = seg["score_class"].isin(HIGH)
    stats["capture"] = sfha_mi[hi].sum() / sfha_mi.sum()
    stats["hi_share_mi"] = mi[hi].sum() / mi.sum()

    # Factor AUCs
    fa = pd.DataFrame({
        "Factor": FACTORS,
        "Weight": [float(weights.get(k, 0)) for k in FACTORS],
        "AUC alone": [round(auc(y, seg[f"f_{k}"].to_numpy()), 3) for k in FACTORS],
    })

    # Logistic fit, spatial 2-fold (west/east) holdout
    X = seg[[f"f_{k}" for k in FACTORS]].fillna(0).to_numpy()
    x = seg.geometry.centroid.x.to_numpy()
    west = x < np.median(x)
    pred = np.full(len(seg), np.nan)
    for test in (west, ~west):
        b = fit_logit(X[~test], y[~test].astype(float))
        pred[test] = np.column_stack([np.ones(test.sum()), X[test]]) @ b
    stats["auc_fit_holdout"] = auc(y, pred)
    stats["auc_current_west"] = auc(y[west], seg["score"].to_numpy()[west])
    stats["auc_current_east"] = auc(y[~west], seg["score"].to_numpy()[~west])
    b_all = fit_logit(X, y.astype(float))
    coef = np.clip(b_all[1:], 0, None)
    fa["Logit coef"] = b_all[1:].round(2)
    fa["Suggested weight"] = (coef / coef.sum()).round(2) if coef.sum() > 0 else np.nan
    out += ["### Factors against the FEMA SFHA", "", md_table(fa), ""]

    # By FEMA zone
    z = pd.DataFrame({"zone": seg["fema_zone"], "mi": mi, "score": seg["score"], "hi": hi})
    zt = z.groupby("zone").agg(**{"Road miles": ("mi", "sum"), "Median score": ("score", "median"),
                                  "% High+": ("hi", "mean")})
    zt["% High+"] = (zt["% High+"] * 100).round(1)
    zt = zt.round(1).reindex(["AE", "A", "X 0.2%", "X"]).dropna(how="all").reset_index()
    zt = zt.rename(columns={"zone": "FEMA zone"})
    out += ["### Scores by FEMA zone", "", md_table(zt), ""]
    return out, stats


def validate(cfg, scores: Path, out_gpkg: Path, report: Path) -> None:
    v = cfg.raw.get("validation", {})
    fema_dir = REPO_ROOT / v.get("fema_dir", "")
    if not (fema_dir / "S_FLD_HAZ_AR.shp").exists():
        sys.exit(f"ERROR: S_FLD_HAZ_AR.shp not found in {fema_dir} (set validation.fema_dir).")
    min_frac = float(v.get("sfha_min_frac", 0.25))
    radius = float(v.get("hwm_radius_ft", 2640))

    seg = gpd.read_file(scores, layer="segments")
    seg = add_fema_columns(seg, fema_dir, min_frac)
    seg.to_file(out_gpkg, driver="GPKG", layer="segments")

    tables, st = fema_tables(seg, cfg.raw.get("score", {}).get("weights", {}))
    county = gpd.read_file(cfg.boundary).to_crs(cfg.crs)
    hwm_df = hwm_check(seg, load_hwms(fema_dir, cfg.crs, county), radius) if (fema_dir / "S_HWM.shp").exists() \
        else pd.DataFrame()

    lines = [
        f"# Validation: {cfg.county} County road flood susceptibility",
        "",
        f"Generated by `scripts/06_validate.py` from `{scores.name}` and FEMA `{fema_dir.name}`. "
        f"A segment is \"in the SFHA\" when >= {min_frac:.0%} of its length is in FEMA Zone A/AE.",
        "",
        "## Summary",
        "",
        f"- Segments: {len(seg):,}; in the SFHA: {int(seg['in_sfha'].sum()):,} "
        f"({seg.loc[seg['in_sfha'], 'length_ft'].sum() / 5280:,.1f} mi)",
        f"- AUC of the score against the SFHA: **{st['auc']:.3f}** "
        f"(west half {st['auc_current_west']:.3f}, east half {st['auc_current_east']:.3f})",
        f"- High/Very high segments are {st['hi_share_mi']:.0%} of road miles and contain "
        f"**{st['capture']:.0%}** of the road miles inside the SFHA",
        f"- Logistic weights fitted to the SFHA, tested on the other half of the county: "
        f"AUC {st['auc_fit_holdout']:.3f}",
        "",
        "## FEMA flood zones",
        "",
        *tables,
        "Suggested weights come from a logistic regression of SFHA membership on the six factors "
        "(negative coefficients set to 0). They fit FEMA's mapping, which leaves out small streams, so "
        "use them as a guide rather than copying them into config.yaml.",
        "",
    ]
    if not hwm_df.empty:
        lines += [
            "## FEMA high-water marks",
            "",
            f"Non-bridge segments within {radius:,.0f} ft of each gage HWM and beside the same stream. "
            "\"Below HWM\" = lowest road elevation (DEM, NAVD88) at or below the recorded flood elevation, "
            "i.e. the road was likely under water in that event. AUC = how well the score separates "
            "below from above.",
            "",
            md_table(hwm_df),
            "",
        ]
    reports = v.get("flood_reports")
    if reports:
        if (REPO_ROOT / reports).exists():
            lines += reports_check(seg, REPO_ROOT / reports, float(v.get("report_radius_ft", 5280)),
                                   v.get("road_aliases") or {})
        else:
            print(f"       warning: {reports} not found; flood report check skipped")
    lines += [
        "## Caveats",
        "",
        "- FEMA maps only streams draining about 1 sq mi or more, and most of Breathitt's SFHA is approximate "
        "Zone A; flash flooding in small hollows (a large part of the July 2022 damage) is underrepresented.",
        "- The score and the FEMA floodplain both depend on terrain near streams, so agreement is expected; "
        "it shows the score is sensible, not that it predicts road closures.",
        "- HWM elevations apply near the gage only (the water surface slopes downstream).",
        "- USGS July 2022 high-water marks (data/raw/events) would give an independent check across the county.",
        "",
    ]
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    args = parse_args()
    cfg = load_config()
    slug = cfg.county_slug
    scores = cfg.processed_dir / f"{slug}_road_scores.gpkg"
    if not scores.exists():
        sys.exit(f"ERROR: {rel(scores)} not found. Run scripts/05_score.py first.")
    out_gpkg = cfg.processed_dir / f"{slug}_road_validation.gpkg"
    report = cfg.outputs_dir / "validation" / f"{slug}_validation.md"

    # The report is written last, so it marks the step as done
    if args.overwrite and out_gpkg.exists():
        out_gpkg.unlink()
    run_step("Validate against FEMA", report, args.overwrite, lambda: validate(cfg, scores, out_gpkg, report))
    print(f"\n{report.read_text(encoding='utf-8')}")


if __name__ == "__main__":
    main()
