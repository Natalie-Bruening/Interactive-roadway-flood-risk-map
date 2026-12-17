"""
Step 8: Interactive web map of the road flood susceptibility scores.

Inputs:
    - data/processed/<county>_road_scores.gpkg    (from 05_score.py)
    - county boundary (study_area.boundary)
    - optional: data/processed/<county>_road_cutoff.gpkg (from 08_cutoff.py)
    - optional: FEMA S_FLD_HAZ_AR (validation.fema_dir) and the flood report CSV
      (validation.flood_reports)

Output:
    - outputs/maps/<county>_flood_map.html   one file; double-click to open it in a browser
      (needs an internet connection for the background map)

Folium writes the HTML and JavaScript, so there is no web code to edit by hand.

Usage:
    python scripts/07_map.py
    python scripts/07_map.py --overwrite
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

import folium
import geopandas as gpd
import pandas as pd
import shapely

from floodrisk.config import REPO_ROOT, load_config
from floodrisk.pipeline import rel, run_step

# (score class, line color, line width): one orange hue, darker and wider = more susceptible
STYLES = [
    ("Very low", "#b9b7b0", 1.0),
    ("Low", "#f4a261", 1.5),
    ("Moderate", "#e06c1f", 2.0),
    ("High", "#b63b0f", 3.0),
    ("Very high", "#6b1600", 5.0),
]
FACTOR_NAMES = {
    "low_lying": "Low above the stream", "stream_size": "Large stream nearby",
    "stream_proximity": "Close to a stream", "crossing": "Stream or culvert crossing",
    "depression": "Sits in a low spot", "flatness": "Flat ground", "none": "None",
}
FEMA_COLOR = "#2a78d6"
CUTOFF_COLOR = "#4a3aa7"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Build the interactive flood susceptibility map.")
    p.add_argument("--overwrite", action="store_true", help="Recompute outputs that already exist")
    return p.parse_args()


def to_geojson(gdf: gpd.GeoDataFrame, simplify_ft: float) -> dict:
    """Simplify (in feet), convert to lon/lat and round coordinates to keep the file small."""
    g = gdf.copy()
    g["geometry"] = g.geometry.simplify(simplify_ft)
    g = g.to_crs(4326)
    g["geometry"] = shapely.set_precision(g.geometry.values, 0.00001)  # ~3 ft
    return json.loads(g.to_json(drop_id=True))


def add_roads(m: folium.Map, seg: gpd.GeoDataFrame) -> None:
    """One switchable layer per score class, with details on hover."""
    lbl, name = seg["ROUTE_LBL"].fillna(""), seg["RD_NAME"].fillna("")
    seg = seg.assign(
        road=(lbl + " " + name).where(lbl != name, lbl).str.strip(),
        why=seg["top_factor"].map(FACTOR_NAMES).fillna(seg["top_factor"]),
        score=seg["score"].round().astype(int),
    )
    for label, color, width in STYLES:
        part = seg[seg["score_class"] == label]
        if part.empty:
            continue
        miles = part["length_ft"].sum() / 5280
        folium.GeoJson(
            to_geojson(part[["road", "score", "score_class", "why", "geometry"]], 5),
            name=(f'<span style="display:inline-block;width:18px;height:{max(2, round(width))}px;'
                  f'background:{color};vertical-align:middle"></span> {label} ({miles:,.0f} mi)'),
            style_function=lambda _, c=color, w=width: {"color": c, "weight": w, "opacity": 0.95},
            highlight_function=lambda _: {"color": "#111111", "weight": 7},
            tooltip=folium.GeoJsonTooltip(fields=["road", "score", "score_class", "why"],
                                          aliases=["Road", "Score (0-100)", "Class", "Biggest factor"]),
        ).add_to(m)


def add_cutoff(m: folium.Map, path: Path, cutoff: dict) -> None:
    """Highlight the roads cut off in one closure scenario (switched off until ticked)."""
    if not path.exists():
        print(f"       note: {rel(path)} not found; run scripts/08_cutoff.py to add the cut-off layer")
        return
    pct = float(cutoff.get("map_top_pct", 5))
    closes = bool(cutoff.get("map_crossings_close", False))
    column = f"status_top{pct:g}" + ("" if closes else "_crossings_open")
    net = gpd.read_file(path, layer="segments")
    if column not in net:
        print(f"       warning: no {column} in {path.name}; rerun 08_cutoff.py --overwrite")
        return
    part = net[net[column] == "cut_off"]
    miles = part["length_ft"].sum() / 5280
    note = "" if closes else ", bridges stay open"
    folium.GeoJson(
        to_geojson(part[["geometry"]], 5),
        name=(f'<span style="display:inline-block;width:18px;height:7px;background:{CUTOFF_COLOR};'
              f'vertical-align:middle"></span> Cut off if top {pct:g}% close{note} ({miles:,.0f} mi)'),
        style_function=lambda _: {"color": CUTOFF_COLOR, "weight": 8, "opacity": 0.45},
        interactive=False,
        show=False,
    ).add_to(m)


def add_fema(m: folium.Map, fema_dir: Path, county: gpd.GeoDataFrame) -> None:
    path = fema_dir / "S_FLD_HAZ_AR.shp"
    if not path.exists():
        print(f"       warning: {rel(path)} not found; map has no FEMA layer")
        return
    fz = gpd.read_file(path).to_crs(county.crs)
    fz = fz[fz["SFHA_TF"] == "T"]
    merged = shapely.union_all(shapely.make_valid(fz.geometry.values))
    merged = gpd.clip(gpd.GeoDataFrame(geometry=[merged], crs=county.crs), county)
    folium.GeoJson(
        to_geojson(merged, 20),
        name="FEMA 100-year floodplain",
        style_function=lambda _: {"color": FEMA_COLOR, "weight": 0.5,
                                  "fillColor": FEMA_COLOR, "fillOpacity": 0.25},
        interactive=False,  # so it never blocks hovering over a road
    ).add_to(m)


def add_reports(m: folium.Map, path: Path) -> None:
    """Flood report points. Reports sharing a rounded coordinate are listed in one popup."""
    if not path.exists():
        print(f"       warning: {rel(path)} not found; map has no flood reports")
        return
    rep = pd.read_csv(path).fillna("")
    layer = folium.FeatureGroup(name=f"July 2022 flood reports ({len(rep)}, approximate locations)")
    for (lat, lon), group in rep.groupby(["latitude", "longitude"]):
        lines = [
            f"<p><b>{html.escape(str(r['date']))} {html.escape(str(r['time_local']))}, "
            f"{html.escape(str(r['location']))}</b><br>{html.escape(str(r['description']))}"
            + (f"<br><i>Roads: {html.escape(str(r['roads']))}</i>" if r["roads"] else "") + "</p>"
            for _, r in group.iterrows()
        ]
        folium.CircleMarker(
            [lat, lon], radius=7, color="#ffffff", weight=2, fill=True,
            fill_color="#111111", fill_opacity=0.9,
            popup=folium.Popup("".join(lines), max_width=320, max_height=300),
            tooltip=f"{len(group)} flood report{'s' if len(group) > 1 else ''} (click)",
        ).add_to(layer)
    layer.add_to(m)


def build_map(cfg, scores: Path, output: Path) -> None:
    v = cfg.raw.get("validation", {})
    seg = gpd.read_file(scores, layer="segments")
    county = gpd.read_file(cfg.boundary).to_crs(cfg.crs)

    west, south, east, north = county.to_crs(4326).total_bounds
    m = folium.Map(tiles=None, prefer_canvas=True, control_scale=True)
    m.fit_bounds([[south, west], [north, east]])
    # Esri tiles need no API key and still load when the map is opened straight from disk
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        attr="Map &copy; Esri and contributors", name="Topographic map", opacity=0.7,
    ).add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Imagery &copy; Esri and contributors", name="Aerial imagery", show=False,
    ).add_to(m)

    add_fema(m, REPO_ROOT / v.get("fema_dir", ""), county)
    folium.GeoJson(
        to_geojson(county[["geometry"]], 50), control=False, interactive=False,
        style_function=lambda _: {"color": "#52514e", "weight": 1.5, "fill": False},
    ).add_to(m)
    add_cutoff(m, cfg.processed_dir / f"{cfg.county_slug}_road_cutoff.gpkg", cfg.raw.get("cutoff", {}))
    add_roads(m, seg)
    if v.get("flood_reports"):
        add_reports(m, REPO_ROOT / v["flood_reports"])

    folium.LayerControl(collapsed=False).add_to(m)
    title = (
        '<div style="position:fixed;bottom:24px;right:10px;z-index:1000;max-width:280px;'
        'background:#fff;color:#111;padding:8px 10px;border-radius:6px;'
        'box-shadow:0 1px 4px rgba(0,0,0,.3);font:12px/1.4 sans-serif">'
        f'<b>{html.escape(cfg.county)} County road flood susceptibility</b><br>'
        'A relative score from terrain and streams: which roads are likely to flood first. '
        'It is not a forecast, a probability, or a road closure list.</div>'
    )
    m.get_root().html.add_child(folium.Element(title))
    output.parent.mkdir(parents=True, exist_ok=True)
    m.save(output)


def main() -> None:
    args = parse_args()
    cfg = load_config()
    slug = cfg.county_slug
    scores = cfg.processed_dir / f"{slug}_road_scores.gpkg"
    if not scores.exists():
        sys.exit(f"ERROR: {rel(scores)} not found. Run scripts/05_score.py first.")
    output = cfg.outputs_dir / "maps" / f"{slug}_flood_map.html"

    run_step("Interactive map", output, args.overwrite, lambda: build_map(cfg, scores, output))
    print(f"\nDone. Open {rel(output)} ({output.stat().st_size / 1e6:,.1f} MB) in a web browser.")


if __name__ == "__main__":
    main()
