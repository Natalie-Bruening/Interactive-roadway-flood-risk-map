# Resilient-transportation-flood-risk-map-KY

A geospatial analysis pipeline that integrates LiDAR-derived terrain data with precipitation-frequency estimates to assess flood susceptibility across Kentucky road networks.

**Status:** In development

## Data Sources

| Layer | Source | How it's acquired |
|---|---|---|
| Elevation | KyFromAbove LiDAR-derived DEMs | Scripted (`scripts/01_download_dem.py`, via [`abovepy`](https://pypi.org/project/abovepy/)) |
| Rainfall | NOAA Atlas 14 precipitation-frequency estimates | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Roads | Kentucky Transportation Cabinet (KYTC) "All Roads" centerlines | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Streams | NHDPlus HR / USGS hydrography (HU-4 0510) | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Validation | FEMA flood hazard maps (NFHL) and past flood events | Manual download, see [docs/data_sources.md](docs/data_sources.md) |

## Project Steps

- [x] 1. Select a pilot county and define the study area (Breathitt County, ~495 sq mi)
- [ ] 2. Collect elevation, road, stream and rainfall data (done: 651 KyFromAbove 5-ft DEM tiles, KYTC roads, NHDPlus HR; rainfall pending)
- [x] 3. Clean the data and align coordinate systems and units
- [x] 4. Calculate road grade, terrain slope, low points and flow accumulation (10-ft grid; HAND, stream distance, likely culverts; ~11,200 road segments of ~100 m)
- [x] 5. Build a flood susceptibility score for each road segment (terrain-based 0-100 index; weights to be tuned in validation)
- [ ] 6. Compare results against FEMA maps and past flooding
- [ ] 7. Identify likely impacts, such as road closures and cut-off routes
- [ ] 8. Visualize the results on an interactive map
- [ ] 9. Document findings, limitations and future improvements

## Repository Layout

```
├── config.yaml            # Study area, CRS, data products, file paths
├── environment.yml        # Conda environment
├── pyproject.toml         # Makes src/floodrisk importable (pip install -e .)
├── scripts/               # Numbered pipeline steps, run in order
│   ├── 00_get_county_boundary.py
│   ├── 01_download_dem.py
│   ├── 02_prepare_dem.py      # clip, breach, flow direction/accumulation
│   ├── 03_terrain.py          # slope, streams, HAND, stream distance, sinks, culverts
│   ├── 04_roads.py            # road segments with terrain and stream attributes
│   └── 05_score.py            # flood susceptibility score per segment
├── src/floodrisk/         # Reusable functions shared by the scripts
├── notebooks/             # Exploration and figures
├── data/
│   ├── raw/               # Untouched downloads (not tracked by git)
│   └── processed/         # Reprojected, clipped, derived layers (not tracked)
├── outputs/
│   ├── maps/              # Interactive maps
│   └── figures/           # Static figures for the write-up
└── docs/
    └── data_sources.md    # Where each dataset comes from and how to get it
```

## Setup

Requires [Miniforge](https://github.com/conda-forge/miniforge) (or Anaconda) and, optionally, [QGIS](https://qgis.org) for viewing layers.

```bash
conda env create -f environment.yml
conda activate ky-flood-risk
pip install -e .
```

## Usage

1. Set the pilot county and DEM product in `config.yaml`.
2. Download the county boundary (Census TIGER/Line) and set `study_area.boundary` in `config.yaml` to the path it prints:
   ```bash
   python scripts/00_get_county_boundary.py
   ```
   Tiles are selected by this boundary. Don't rely on `abovepy`'s built-in county boxes: they are approximate, and Breathitt's is shifted north, missing the southern half of the county.
3. Check how many tiles and how much disk space the DEM will take before downloading anything:
   ```bash
   python scripts/01_download_dem.py --dry-run
   ```
4. Download the tiles and build the mosaic:
   ```bash
   python scripts/01_download_dem.py
   ```
   Outputs:
   - `data/raw/dem/<county>_<product>/` holds the individual DEM tiles (Cloud-Optimized GeoTIFFs)
   - `data/raw/dem/<county>_<product>_tile_index.gpkg` holds the tile footprints (open it in QGIS to see coverage; written even on a dry run)
   - `data/processed/<county>_<product>_dem.vrt` is a virtual mosaic of all tiles, readable by Rasterio and QGIS

   Run `python scripts/01_download_dem.py --help` for options such as `--county` and `--product` overrides.
5. Prepare the DEM for hydrology (settings under `dem_prep` in `config.yaml`):
   ```bash
   python scripts/02_prepare_dem.py
   ```
   Clips and resamples the mosaic to a 10 ft grid, breaches depressions (road embankments otherwise act as dams), and computes D8 flow direction, flow accumulation (catchment area in sq ft) and the breached-minus-original DEM change. Needs ~8 GB free RAM at 10 ft; use `resolution_ft: 20` if that is too much.
6. Compute terrain factors (settings under `terrain`):
   ```bash
   python scripts/03_terrain.py
   ```
   Outputs slope, a stream network (cells draining ≥ 100 acres), HAND (height above nearest drainage), distance to streams, depression depth, and points where breaching cut ≥ 3 ft (likely culverts / road crossings).
7. Download the KYTC roads and NHDPlus HR (see [docs/data_sources.md](docs/data_sources.md)), then build road segments (settings under `roads` and `nhdplus`):
   ```bash
   python scripts/04_roads.py
   ```
   Splits roads into ~100 m segments and attaches road grade, HAND, slope, stream distance, depression depth, local drainage area, NHDPlus stream crossings and drainage areas, and nearby likely culverts. Outputs `data/processed/<county>_road_segments.gpkg` and `<county>_nhd_flowlines.gpkg`.

8. Score each road segment (weights and breakpoints under `score`):
   ```bash
   python scripts/05_score.py
   ```
   Scales six factors to 0 (no concern) .. 1 (high concern) and combines them as a weighted sum, 0-100:

   | Factor | Weight | Based on |
   |---|---|---|
   | Low-lying | 0.35 | HAND: 0 ft → 1, ≥ 30 ft → 0 |
   | Stream size | 0.20 | Drainage area of the stream crossed or within 1,000 ft (log scale, 0.1–1,000 sq mi) |
   | Stream proximity | 0.15 | Distance to nearest NHDPlus stream: 0 ft → 1, ≥ 1,000 ft → 0 |
   | Crossing | 0.15 | Road crosses an NHDPlus stream or a likely culvert |
   | Depression | 0.10 | Closed low spot 0–3 ft deep |
   | Flatness | 0.05 | Terrain slope: ≤ 2% → 1, ≥ 15% → 0 |

   Outputs `data/processed/<county>_road_scores.gpkg` with the factor values, `score`, `score_class` (Very low … Very high), `score_pctile` and `top_factor`. First Breathitt run: ~93 of 680 road miles High or Very high; county roads are about twice as likely as state routes to score High.

Each processing script skips outputs that already exist; pass `--overwrite` to recompute.

## Coordinate Reference System

All layers are reprojected to **EPSG:3089** (NAD83 / Kentucky Single Zone, US survey feet), the native CRS of KyFromAbove data. Elevations and distances are therefore in **feet**.

## Limitations (running list)

- LiDAR bare-earth DEMs do not represent culverts or bridges, so road embankments behave like dams in flow routing. The DEM must be breached or have streams burned in before flow accumulation is computed.
- For the same reason, road segments on bridges sample the stream bed: their HAND is ~0 and their grade spikes. These segments are flagged (`crosses_stream`) rather than corrected; bridge data would fix this.
- DEM flow accumulation only counts area inside the county grid, so it understates drainage area for rivers that enter from upstream (the North Fork Kentucky River). NHDPlus HR drainage areas are used for those streams.
- The HAND stream network is currently derived from the DEM (≥ 100 acres) rather than burned in from NHDPlus HR.
- The susceptibility score is a relative, terrain-based index (which roads flood first), not a flood probability or depth. Weights are expert judgement until calibrated against FEMA zones and July 2022 high-water marks. Rainfall is not yet a factor.
- Reclaimed surface-mined land on the east/southeast side of the county drains differently from natural slopes.
- NOAA Atlas 14 values vary gradually in space, so within a single county, terrain drives most of the difference in susceptibility between road segments.
- NOAA Atlas 14 assumes a stationary climate. NOAA Atlas 15, which accounts for climate trends, is in development and is a planned future improvement.
