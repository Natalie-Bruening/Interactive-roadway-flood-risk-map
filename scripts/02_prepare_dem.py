"""
Step 3-4a: Prepare the DEM for hydrologic analysis.

1. Clip the DEM mosaic to the county boundary (+ buffer), resample to the analysis
   resolution, and save a single GeoTIFF.
2. Breach depressions (WhiteboxTools BreachDepressionsLeastCost). LiDAR bare-earth DEMs
   don't contain culverts or bridges, so road embankments act like dams; breaching cuts
   a channel through them so water can flow downstream, then fills any remaining pits.
3. D8 flow direction (pointer).
4. D8 flow accumulation as upstream catchment area (sq ft).
5. DEM change (breached - original): negative = where a channel was cut (often a road
   crossing a drainage, i.e. a likely culvert); positive = depressions that were filled.

Each step is skipped if its output already exists (use --overwrite to redo).

Usage:
    python scripts/02_prepare_dem.py
    python scripts/02_prepare_dem.py --overwrite
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

import geopandas as gpd
from osgeo import gdal

from floodrisk.config import REPO_ROOT, load_config

gdal.UseExceptions()


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Clip DEM and compute breached DEM, flow direction and accumulation.")
    p.add_argument("--overwrite", action="store_true", help="Recompute outputs that already exist")
    return p.parse_args()


def rel(p: Path) -> str:
    return str(p.relative_to(REPO_ROOT))


def run_step(name: str, output: Path, overwrite: bool, func) -> None:
    """Run one pipeline step unless its output already exists."""
    if output.exists() and not overwrite:
        print(f"[skip] {name}: {rel(output)} exists")
        return
    print(f"[run ] {name} -> {rel(output)}")
    t0 = time.time()
    func()
    if not output.exists():
        sys.exit(f"ERROR: {name} did not produce {output}")
    print(f"       done in {time.time() - t0:,.0f} s")


def check_wbt(ret: int, tool: str) -> None:
    if ret != 0:
        sys.exit(f"ERROR: WhiteboxTools {tool} failed (return code {ret}). See messages above.")


def main() -> None:
    args = parse_args()
    cfg = load_config()
    prep = cfg.raw.get("dem_prep", {})
    res = float(prep.get("resolution_ft", 10))
    buffer_ft = float(prep.get("clip_buffer_ft", 500))
    breach_dist_cells = max(1, math.ceil(float(prep.get("breach_dist_ft", 300)) / res))

    if not cfg.boundary or not cfg.boundary.exists():
        sys.exit("ERROR: set study_area.boundary in config.yaml (run scripts/00_get_county_boundary.py).")

    slug = cfg.county_slug
    out = cfg.processed_dir
    tag = f"{int(res) if res.is_integer() else res}ft"
    vrt = out / f"{slug}_{cfg.dem_product}_dem.vrt"
    if not vrt.exists():
        sys.exit(f"ERROR: DEM mosaic not found: {vrt}. Run scripts/01_download_dem.py first.")

    clip_area = out / f"{slug}_clip_area.gpkg"
    dem = out / f"{slug}_dem_{tag}.tif"
    breached = out / f"{slug}_dem_{tag}_breached.tif"
    pointer = out / f"{slug}_d8_pointer_{tag}.tif"
    flow_acc = out / f"{slug}_flow_acc_sqft_{tag}.tif"
    dem_change = out / f"{slug}_dem_change_{tag}.tif"

    # ---- 1. Clip + resample ------------------------------------------------
    def clip_dem() -> None:
        area = gpd.read_file(cfg.boundary).to_crs(cfg.crs)
        clip = gpd.GeoDataFrame(geometry=[area.union_all().buffer(buffer_ft)], crs=cfg.crs)
        clip.to_file(clip_area, driver="GPKG")

        xmin, ymin, xmax, ymax = clip.total_bounds
        cells = ((xmax - xmin) / res) * ((ymax - ymin) / res)
        print(f"       grid ~{cells / 1e6:,.0f}M cells at {res:g} ft "
              f"(~{cells * 4 / 1e9:,.1f} GB on disk, uncompressed float32)")

        gdal.Warp(
            str(dem),
            str(vrt),
            options=gdal.WarpOptions(
                format="GTiff",
                dstSRS=cfg.crs,
                xRes=res,
                yRes=res,
                targetAlignedPixels=True,
                resampleAlg="average" if res > 5 else "bilinear",
                cutlineDSName=str(clip_area),
                cropToCutline=True,
                dstNodata=-9999,
                outputType=gdal.GDT_Float32,
                multithread=True,
                warpMemoryLimit=1024,
                # Plain striped GeoTIFF: the format WhiteboxTools reads most reliably
                creationOptions=["BIGTIFF=IF_SAFER"],
                callback=gdal.TermProgress_nocb,
            ),
        )

    run_step("Clip/resample DEM", dem, args.overwrite, clip_dem)

    # ---- 2-5. WhiteboxTools ------------------------------------------------------
    import whitebox  # imported here: first use downloads the WhiteboxTools binary

    wbt = whitebox.WhiteboxTools()
    wbt.set_verbose_mode(False)

    run_step(
        f"Breach depressions (max {breach_dist_cells} cells)",
        breached,
        args.overwrite,
        lambda: check_wbt(
            wbt.breach_depressions_least_cost(str(dem), str(breached), dist=breach_dist_cells, fill=True),
            "BreachDepressionsLeastCost",
        ),
    )
    run_step(
        "D8 flow direction",
        pointer,
        args.overwrite,
        lambda: check_wbt(wbt.d8_pointer(str(breached), str(pointer)), "D8Pointer"),
    )
    run_step(
        "D8 flow accumulation (catchment area, sq ft)",
        flow_acc,
        args.overwrite,
        lambda: check_wbt(
            wbt.d8_flow_accumulation(str(pointer), str(flow_acc), out_type="catchment area", pntr=True),
            "D8FlowAccumulation",
        ),
    )
    run_step(
        "DEM change (breached - original)",
        dem_change,
        args.overwrite,
        lambda: check_wbt(wbt.subtract(str(breached), str(dem), str(dem_change)), "Subtract"),
    )

    print(
        "\nDone. In QGIS, check:\n"
        f"  - {dem.name}: hillshade, no gaps inside the county\n"
        f"  - {flow_acc.name}: style as Singleband pseudocolor; drainage lines should trace the valleys\n"
        f"  - {dem_change.name}: strong negative values where roads cross drainages (breach cuts)"
    )


if __name__ == "__main__":
    main()
