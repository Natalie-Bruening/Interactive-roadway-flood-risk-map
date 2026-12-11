"""Small helpers shared by the numbered pipeline scripts."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Callable

from floodrisk.config import REPO_ROOT


def rel(p: Path) -> str:
    """Path relative to the repo root, for log messages."""
    try:
        return str(p.relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


def run_step(name: str, output: Path, overwrite: bool, func: Callable[[], None]) -> None:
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
    """Exit if a WhiteboxTools call returned a non-zero code."""
    if ret != 0:
        sys.exit(f"ERROR: WhiteboxTools {tool} failed (return code {ret}). See messages above.")


def res_tag(res: float) -> str:
    """File-name tag for a cell size, e.g. 10.0 -> '10ft'."""
    return f"{int(res) if float(res).is_integer() else res}ft"


def terrain_layers(cfg) -> dict[str, Path]:
    """Paths of the rasters written by 02_prepare_dem.py and 03_terrain.py.

    Names depend on dem_prep.resolution_ft and the terrain settings in config.yaml, so this is
    the one place that builds them; later steps look layers up here instead of rebuilding names.
    """
    res = float(cfg.raw.get("dem_prep", {}).get("resolution_ft", 10))
    terr = cfg.raw.get("terrain", {})
    stream_acres = float(terr.get("stream_threshold_acres", 100))
    slope_units = str(terr.get("slope_units", "percent")).lower()
    min_cut_ft = float(terr.get("culvert_min_cut_ft", 3))

    slug, out, tag = cfg.county_slug, cfg.processed_dir, res_tag(res)
    ac = f"{stream_acres:g}ac"
    return {
        # 02_prepare_dem.py
        "dem": out / f"{slug}_dem_{tag}.tif",
        "breached": out / f"{slug}_dem_{tag}_breached.tif",
        "flow_acc": out / f"{slug}_flow_acc_sqft_{tag}.tif",
        "dem_change": out / f"{slug}_dem_change_{tag}.tif",
        # 03_terrain.py
        "slope": out / f"{slug}_slope_{'deg' if slope_units == 'degrees' else 'pct'}_{tag}.tif",
        "streams": out / f"{slug}_streams_{ac}_{tag}.tif",
        "hand": out / f"{slug}_hand_ft_{ac}_{tag}.tif",
        "stream_dist": out / f"{slug}_stream_dist_ft_{ac}_{tag}.tif",
        "sink_depth": out / f"{slug}_sink_depth_ft_{tag}.tif",
        "breach_cuts": out / f"{slug}_breach_cuts_{min_cut_ft:g}ft.gpkg",
    }
