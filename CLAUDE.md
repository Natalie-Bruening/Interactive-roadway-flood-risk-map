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
- Pipeline steps are numbered scripts in `scripts/` (`01_`, `02_`, ...). Shared logic goes in `src/floodrisk/`: `pipeline.py` has `run_step` (skip if output exists, `--overwrite`), `check_wbt`, and `terrain_layers(cfg)`, the single place that builds the 02/03 raster file names from config. Look layers up there; don't rebuild names in scripts.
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
- KYTC `AllRds` is EPSG:6473 (NAD83(2011)), not 3089; NHDPlus HR is EPSG:4269 with Z+M geometry (pyogrio warns "Measured (M) geometry types are not supported"; harmless, `04_roads.py` forces 2D).
- Bare-earth DEM has no bridge decks: segments with `crosses_stream` have HAND ~0 and grade spikes at the bridge. Handle in scoring.
- Git Bash has no `conda`/`unzip`; run env Python via PowerShell `conda run --no-capture-output -n ky-flood-risk python ...`.

## Status

- Done: conda env; county boundary (`scripts/00_get_county_boundary.py` → `data/raw/boundaries/breathitt_county.gpkg`); DEM download (651 dem_phase1 tiles, full county coverage verified) and VRT mosaic (`data/processed/breathitt_dem_phase1_dem.vrt`), checked in QGIS.
- Done: `scripts/02_prepare_dem.py` run and committed. Outputs in `data/processed/` (10 ft grid, ~6.5 GB total): `breathitt_dem_10ft.tif`, `_breached.tif`, `breathitt_d8_pointer_10ft.tif`, `breathitt_flow_acc_sqft_10ft.tif` (catchment area, sq ft), `breathitt_dem_change_10ft.tif` (breached minus original; strong negatives = likely culvert/road crossings). Tunable in `config.yaml` under `dem_prep` (use `resolution_ft: 20` if memory is a problem).
- Caveat: flow accumulation is only valid for small catchments inside the county buffer; use NHDPlus HR drainage areas (`TotDASqKm`) for mainstem rivers (North Fork Kentucky River drains from upstream counties).
- Known context: surface-mined (reclaimed) land on the east/southeast side drains differently from natural slopes; mention in limitations.
- Done: `scripts/03_terrain.py` (settings under `terrain`): slope (%), DEM-derived streams (>= 100 acres), HAND, Euclidean stream distance, sink depth (original DEM), and `breathitt_breach_cuts_3ft.gpkg` (likely culverts: clusters of cells cut >= 3 ft by breaching).
- Downloaded: KYTC All Roads (`data/raw/roads/AllRds/AllRds.shp`, statewide, state+county+city+private) and NHDPlus HR HU-4 0510 GDB (`data/raw/streams/NHDPLUS_H_0510_HU4_GDB.gdb`). Logged in docs/data_sources.md.
- Done: `scripts/04_roads.py` (settings under `roads`, `nhdplus`): `breathitt_nhd_flowlines.gpkg` (county + 1 mi, 2D, 3089, `da_sqmi`, `stream_order`) and `breathitt_road_segments.gpkg` layer `segments`: 11,186 segments (~328 ft), 680 mi. Columns: KYTC fields, grade_pct / max_grade_pct, hand_min/mean_ft, slope_mean_pct, stream_dist_min_ft, sink_depth_max_ft, local_da_acres, crosses_stream / crossing_da_sqmi, nearest_stream_* and major_stream_* (>= 10 sq mi) distance/DA/name, n_culverts / culvert_max_cut_ft. 15 segments have no HAND (county edge).
- Manual downloads pending: FEMA NFHL, NOAA Atlas 14, flood events (see docs/data_sources.md).
- Done: `scripts/05_score.py` (settings under `score`): `breathitt_road_scores.gpkg` layer `segments` = segment columns + `f_<factor>` (0-1), `is_crossing`, `hand_used_ft`, `da_used_sqmi`, `score` (0-100), `score_class`, `score_pctile`, `top_factor`. Weights: low_lying 0.35, stream_size 0.20, stream_proximity 0.15, crossing 0.15, depression 0.10, flatness 0.05. Crossing segments (NHD crossing or culvert) use hand_mean_ft instead of hand_min_ft. First run: median 41, ~90 mi High, ~3 mi Very high (Very high effectively requires a crossing; revisit breaks/weights in validation). HAND is the top factor for ~95% of High segments.
- Next: download FEMA NFHL and July 2022 high-water marks, then validation (`06_validate.py`: score vs FEMA zone and HWMs, tune weights/breaks); optionally burn NHDPlus flowlines into the HAND stream network, validation vs FEMA and July 2022 high-water marks, interactive Folium map (planned extras: storm-scenario selector, cut-off community analysis).
- Windows terminal: activate the env (`conda activate ky-flood-risk`) before running scripts; prompt must show `(ky-flood-risk)`.
