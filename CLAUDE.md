# CLAUDE.md

Context for Claude Code working in this repo.

## Project

Geospatial pipeline that scores flood susceptibility for road segments in a Kentucky pilot county, combining KyFromAbove LiDAR DEMs, NOAA Atlas 14 rainfall, KYTC road centerlines and NHDPlus HR streams, validated against FEMA NFHL flood zones and past flood events (July 2022 eastern Kentucky flood). Portfolio project; the README lists the 9 project steps.

## Environment

- Windows, PowerShell, VS Code.
- Conda env `ky-flood-risk` defined in `environment.yml` (conda-forge). After creating it: `pip install -e .` so `src/floodrisk` is importable.
- Run scripts from the repo root: `python scripts/01_download_dem.py --dry-run`.

## Conventions

- All settings (county, CRS, DEM product, paths) live in `config.yaml`; load with `floodrisk.config.load_config()`. Don't hardcode counties or paths in scripts.
- Project CRS is **EPSG:3089** (NAD83 / Kentucky Single Zone, US survey feet). Reproject every layer to it. Elevations and distances are in **feet**.
- Pipeline steps are numbered scripts in `scripts/` (`01_`, `02_`, ...). Shared logic goes in `src/floodrisk/`.
- Raw downloads go in `data/raw/<layer>/` and are never modified. Derived layers go in `data/processed/`. Neither is tracked by git.
- Data sources and manual download instructions are in `docs/data_sources.md`.
- Prefer GeoPandas, Rasterio and WhiteboxTools (`whitebox` package). Keep large rasters out of memory where possible (windowed reads, VRTs).

## Technical notes

- LiDAR bare-earth DEMs have no culverts/bridges, so road embankments act as dams. Breach depressions (e.g., WhiteboxTools `BreachDepressionsLeastCost`) or burn in streams before flow accumulation.
- Planned susceptibility factors: low points / depressions, flow accumulation, HAND (height above nearest drainage), slope and road grade, proximity to streams, design-storm rainfall depth.
- NOAA Atlas 14 grids need unit rescaling and reprojection; check metadata.

## Gotchas found so far

- `abovepy.search()` defaults to `max_items=500`, which silently truncates a county. The script passes a high cap.
- `abovepy`'s built-in county bounding boxes are approximate; Breathitt's is shifted north. Tiles are selected with the Census TIGER county boundary (`study_area.boundary` in config.yaml).
- `abovepy.mosaic()` needs GDAL's Python bindings (`gdal` in environment.yml).
- Windows: QGIS locks files it has open; remove the layer before rerunning a script that overwrites it.

## Status

- Done: conda env; county boundary (`scripts/00_get_county_boundary.py` → `data/raw/boundaries/breathitt_county.gpkg`); DEM download (651 dem_phase1 tiles, full county coverage verified) and VRT mosaic (`data/processed/breathitt_dem_phase1_dem.vrt`), checked in QGIS.
- Done: `scripts/02_prepare_dem.py` run and committed. Outputs in `data/processed/` (10 ft grid, ~6.5 GB total): `breathitt_dem_10ft.tif`, `_breached.tif`, `breathitt_d8_pointer_10ft.tif`, `breathitt_flow_acc_sqft_10ft.tif` (catchment area, sq ft), `breathitt_dem_change_10ft.tif` (breached minus original; strong negatives = likely culvert/road crossings). Tunable in `config.yaml` under `dem_prep` (use `resolution_ft: 20` if memory is a problem).
- Caveat: flow accumulation is only valid for small catchments inside the county buffer; use NHDPlus HR drainage areas (`TotDASqKm`) for mainstem rivers (North Fork Kentucky River drains from upstream counties).
- Known context: surface-mined (reclaimed) land on the east/southeast side drains differently from natural slopes; mention in limitations.
- Manual downloads pending: KYTC roads (state + local), NHDPlus HR (HU-4 0510, vector GDB only), FEMA NFHL, NOAA Atlas 14, flood events (see docs/data_sources.md).
- Next: `03_terrain.py` (slope, HAND, low spots), `04_roads.py` (split roads into ~100 m segments, attach terrain/flow values and road grade), `05_score.py`, validation vs FEMA and July 2022 high-water marks, interactive Folium map (planned extras: storm-scenario selector, cut-off community analysis).
- Windows terminal: activate the env (`conda activate ky-flood-risk`) before running scripts; prompt must show `(ky-flood-risk)`.
