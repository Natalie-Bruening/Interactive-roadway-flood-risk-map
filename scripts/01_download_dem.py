"""
Step 2a: Download KyFromAbove LiDAR-derived DEM tiles for the pilot county.

Reads the county and DEM product from config.yaml, finds the covering tiles
with abovepy, downloads them, saves the tile footprints for QGIS, and builds
a virtual mosaic (VRT) of the whole county.

Usage:
    python scripts/01_download_dem.py --dry-run     # tile count + size estimate only
    python scripts/01_download_dem.py               # download + mosaic
    python scripts/01_download_dem.py --county Perry --product dem_phase3
"""

from __future__ import annotations

import argparse
import difflib
import sys

import abovepy

from floodrisk.config import REPO_ROOT, load_config


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Download KyFromAbove DEM tiles for a county.")
    p.add_argument("--county", help="Override study_area.county from config.yaml")
    p.add_argument("--product", help="Override dem.product from config.yaml (e.g. dem_phase1, dem_phase3)")
    p.add_argument("--dry-run", action="store_true", help="Report tile count and size, download nothing")
    p.add_argument("--yes", "-y", action="store_true", help="Skip the large-download confirmation prompt")
    p.add_argument("--overwrite", action="store_true", help="Re-download tiles that already exist")
    p.add_argument("--workers", type=int, default=4, help="Parallel download threads (default 4)")
    return p.parse_args()


def validate_county(county: str) -> str:
    """Return the county name as abovepy spells it, or exit with a suggestion."""
    counties = abovepy.list_counties()
    lookup = {c.lower(): c for c in counties}
    if county.lower() in lookup:
        return lookup[county.lower()]
    guess = difflib.get_close_matches(county, counties, n=3)
    hint = f" Did you mean: {', '.join(guess)}?" if guess else ""
    sys.exit(f"ERROR: '{county}' is not a Kentucky county abovepy recognizes.{hint}")


def validate_product(product: str) -> None:
    dem_products = [p.key for p in abovepy.list_products() if p.key.startswith("dem_")]
    if product not in dem_products:
        sys.exit(f"ERROR: '{product}' is not a DEM product. Choose one of: {', '.join(dem_products)}")


def study_area_search(cfg) -> tuple[dict, str]:
    """Pick the most accurate way to select tiles: boundary file > bbox > abovepy county box."""
    if cfg.boundary:
        if not cfg.boundary.exists():
            sys.exit(f"ERROR: boundary file not found: {cfg.boundary}")
        import geopandas as gpd

        area = gpd.read_file(cfg.boundary).to_crs(cfg.crs)
        # Buffer 500 ft so tiles straddling the county line are included
        geom = gpd.GeoSeries([area.union_all().buffer(500)], crs=cfg.crs).to_crs("EPSG:4326").iloc[0]
        return {"intersects": geom}, f"boundary file {cfg.boundary.name}"
    if cfg.bbox:
        return {"bbox": cfg.bbox}, f"bbox {list(cfg.bbox)}"
    print("  WARNING: no boundary or bbox in config.yaml; abovepy's county boxes are approximate.")
    return {"county": cfg.county}, "abovepy built-in county box (approximate!)"


def main() -> None:
    args = parse_args()
    cfg = load_config()

    county = validate_county(args.county or cfg.county)
    product = args.product or cfg.dem_product
    validate_product(product)
    slug = county.lower().replace(" ", "_")

    # ---- 1. Find tiles --------------------------------------------------
    # abovepy caps results at 500 by default, which truncates a full county; raise the cap
    max_items = 20000
    if args.county:
        # County overridden on the command line: config boundary/bbox belong to the config county
        search_kwargs, method = {"county": county}, "abovepy built-in county box (approximate!)"
    else:
        search_kwargs, method = study_area_search(cfg)
    print(f"Searching {product} tiles for {county} County using {method}...")
    result = abovepy.search(product=product, max_items=max_items, **search_kwargs)
    if result.count >= max_items:
        print(f"  WARNING: hit the {max_items}-tile search cap; results may be incomplete.")
    if result.empty:
        sys.exit(
            f"No {product} tiles found for {county} County. "
            "Phase 2/3 coverage may be incomplete; try dem_phase1."
        )

    size = result.estimate_size()
    print(f"  Tiles found:     {size['tile_count']}")
    print(f"  Estimated size:  ~{size['total_mb']:,.0f} MB (rough, based on average tile size)")

    # Save tile footprints so you can check coverage in QGIS before/after downloading
    dem_dir = cfg.raw_dir / "dem"
    dem_dir.mkdir(parents=True, exist_ok=True)
    index_path = dem_dir / f"{slug}_{product}_tile_index.gpkg"
    tiles = result.tiles.copy()
    # Keep only columns GeoPackage can store (drop lists/dicts some STAC fields contain)
    keep = [c for c in tiles.columns if c == "geometry" or tiles[c].map(
        lambda v: v is None or isinstance(v, (str, int, float, bool))
    ).all()]
    tiles[keep].to_crs(cfg.crs).to_file(index_path, driver="GPKG")
    print(f"  Tile index:      {index_path.relative_to(REPO_ROOT)}")

    if args.dry_run:
        print("\nDry run: nothing downloaded.")
        return

    # ---- 2. Confirm large downloads -----------------------------------
    if size["total_mb"] > cfg.max_download_mb and not args.yes:
        reply = input(
            f"\nThis is larger than max_download_mb ({cfg.max_download_mb:,.0f} MB). Continue? [y/N] "
        )
        if reply.strip().lower() not in ("y", "yes"):
            sys.exit("Cancelled.")

    # ---- 3. Download ----------------------------------------------------
    tile_dir = dem_dir / f"{slug}_{product}"
    print(f"\nDownloading to {tile_dir} ...")
    paths = result.download(output_dir=tile_dir, overwrite=args.overwrite, max_workers=args.workers)
    print(f"  {len(paths)} tiles on disk")

    # ---- 4. Mosaic --------------------------------------------------------
    vrt_path = cfg.processed_dir / f"{slug}_{product}_dem.vrt"
    print(f"\nBuilding virtual mosaic -> {vrt_path}")
    abovepy.mosaic(paths, output=vrt_path)

    print(
        "\nDone. Open the VRT in QGIS to inspect it.\n"
        "Next: clip to the county boundary, then breach depressions before flow accumulation."
    )


if __name__ == "__main__":
    main()
