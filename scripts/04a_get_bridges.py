"""
Step 4a: Download bridge locations from OpenStreetMap for the study area.

OpenStreetMap maps bridges as lines (`bridge=*` on the road), including short spans that the
National Bridge Inventory leaves out (it only lists structures over 20 ft). It is only as complete
as local mappers made it, so use it with the NBI, not instead of it.

Output: data/raw/bridges/osm_bridges.gpkg (EPSG:3089; columns name, highway, bridge, length_ft)

The NBI is a manual download (see docs/data_sources.md, section 8). Save it as
data/raw/bridges/nbi_ky.gpkg (or .geojson / .shp / .csv with latitude and longitude columns).
Paths and matching distances are in config.yaml under `bridges.sources`.

Needs a network connection and the `osmnx` package (environment.yml).

Usage:
    python scripts/04a_get_bridges.py
    python scripts/04a_get_bridges.py --overwrite
"""

from __future__ import annotations

import argparse
import sys

import geopandas as gpd

from floodrisk.config import REPO_ROOT, load_config
from floodrisk.pipeline import rel, run_step

BUFFER_FT = 1000  # fetch a little past the county line so edge bridges match


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Download OpenStreetMap bridges for the study area.")
    p.add_argument("--overwrite", action="store_true", help="Download again even if the file exists")
    return p.parse_args()


def fetch(cfg, output) -> None:
    try:
        import osmnx as ox
    except ImportError:
        sys.exit("ERROR: osmnx is not installed. Run: conda install -n ky-flood-risk -c conda-forge osmnx")

    county = gpd.read_file(cfg.boundary).to_crs(cfg.crs)
    area = county.geometry.buffer(BUFFER_FT).union_all()
    area_ll = gpd.GeoSeries([area], crs=cfg.crs).to_crs(4326).iloc[0]

    feats = ox.features_from_polygon(area_ll, tags={"bridge": True})
    feats = feats[feats.geom_type.isin(["LineString", "MultiLineString"])]
    feats = feats[~feats["bridge"].astype(str).isin(["no", "nan"])]
    keep = [c for c in ("name", "highway", "bridge") if c in feats.columns]
    out = feats[keep + ["geometry"]].reset_index(drop=True).to_crs(cfg.crs)
    out["length_ft"] = out.length.round(1)
    output.parent.mkdir(parents=True, exist_ok=True)
    out.to_file(output, driver="GPKG")
    print(f"       {len(out):,} OpenStreetMap bridge lines")


def main() -> None:
    args = parse_args()
    cfg = load_config()
    if not cfg.boundary or not cfg.boundary.exists():
        sys.exit("ERROR: set study_area.boundary in config.yaml (run scripts/00_get_county_boundary.py).")
    output = REPO_ROOT / "data" / "raw" / "bridges" / "osm_bridges.gpkg"
    run_step("OpenStreetMap bridges", output, args.overwrite, lambda: fetch(cfg, output))
    nbi = REPO_ROOT / "data" / "raw" / "bridges" / "nbi_ky.gpkg"
    if not nbi.exists():
        print(f"\nNote: no NBI file at {rel(nbi)} yet. See docs/data_sources.md, section 8.")


if __name__ == "__main__":
    main()
