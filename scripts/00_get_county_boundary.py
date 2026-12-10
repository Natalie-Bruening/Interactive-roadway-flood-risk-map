"""
Step 1: Get the pilot county's boundary from the Census TIGER/Line county file.

Downloads the national county shapefile (~80 MB, once), extracts the county named
in config.yaml, reprojects it to the project CRS and saves it as a GeoPackage.

Usage:
    python scripts/00_get_county_boundary.py
Then set in config.yaml:
    study_area:
      boundary: data/raw/boundaries/<county>_county.gpkg
"""

from __future__ import annotations

import sys
import urllib.request

import geopandas as gpd

from floodrisk.config import REPO_ROOT, load_config

TIGER_YEAR = 2024
TIGER_URL = f"https://www2.census.gov/geo/tiger/TIGER{TIGER_YEAR}/COUNTY/tl_{TIGER_YEAR}_us_county.zip"
KENTUCKY_FIPS = "21"


def main() -> None:
    cfg = load_config()
    out_dir = cfg.raw_dir / "boundaries"
    out_dir.mkdir(parents=True, exist_ok=True)

    zip_path = out_dir / f"tl_{TIGER_YEAR}_us_county.zip"
    if not zip_path.exists():
        print(f"Downloading {TIGER_URL} ...")
        urllib.request.urlretrieve(TIGER_URL, zip_path)
    else:
        print(f"Using cached {zip_path.name}")

    counties = gpd.read_file(zip_path)
    match = counties[(counties["STATEFP"] == KENTUCKY_FIPS) & (counties["NAME"].str.lower() == cfg.county.lower())]
    if match.empty:
        sys.exit(f"ERROR: no Kentucky county named '{cfg.county}' in the TIGER file.")

    county = match[["GEOID", "NAME", "NAMELSAD", "geometry"]].to_crs(cfg.crs)
    out_path = out_dir / f"{cfg.county_slug}_county.gpkg"
    county.to_file(out_path, driver="GPKG")

    area_sq_mi = county.geometry.area.iloc[0] / 27_878_400  # sq ft -> sq mi
    print(f"Saved {county['NAMELSAD'].iloc[0]} ({area_sq_mi:,.0f} sq mi) -> {out_path.relative_to(REPO_ROOT)}")
    print("\nNow set this in config.yaml under study_area:")
    print(f"  boundary: {out_path.relative_to(REPO_ROOT).as_posix()}")


if __name__ == "__main__":
    main()
