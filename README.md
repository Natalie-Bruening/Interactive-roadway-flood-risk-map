# Resilient-transportation-flood-risk-map-KY

A geospatial analysis pipeline that integrates LiDAR-derived terrain data with precipitation-frequency estimates to assess flood susceptibility across Kentucky road networks.

**Status:** In development

## Data Sources

| Layer | Source | How it's acquired |
|---|---|---|
| Elevation | KyFromAbove LiDAR-derived DEMs | Scripted (`scripts/01_download_dem.py`, via [`abovepy`](https://pypi.org/project/abovepy/)) |
| Rainfall | NOAA Atlas 14 precipitation-frequency estimates | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Roads | Kentucky Transportation Cabinet (KYTC) road centerlines | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Streams | NHDPlus HR / USGS hydrography | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Validation | FEMA flood hazard maps (NFHL) and past flood events | Manual download, see [docs/data_sources.md](docs/data_sources.md) |

## Project Steps

- [x] 1. Select a pilot county and define the study area (Breathitt County, ~495 sq mi)
- [ ] 2. Collect elevation, road, stream and rainfall data (elevation done: 651 KyFromAbove 5-ft DEM tiles)
- [ ] 3. Clean the data and align coordinate systems and units
- [ ] 4. Calculate road grade, terrain slope, low points and flow accumulation
- [ ] 5. Build a flood susceptibility score for each road segment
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
│   └── 01_download_dem.py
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

## Coordinate Reference System

All layers are reprojected to **EPSG:3089** (NAD83 / Kentucky Single Zone, US survey feet), the native CRS of KyFromAbove data. Elevations and distances are therefore in **feet**.

## Limitations (running list)

- LiDAR bare-earth DEMs do not represent culverts or bridges, so road embankments behave like dams in flow routing. The DEM must be breached or have streams burned in before flow accumulation is computed.
- NOAA Atlas 14 values vary gradually in space, so within a single county, terrain drives most of the difference in susceptibility between road segments.
- NOAA Atlas 14 assumes a stationary climate. NOAA Atlas 15, which accounts for climate trends, is in development and is a planned future improvement.
