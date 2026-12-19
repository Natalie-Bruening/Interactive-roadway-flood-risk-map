# Interactive roadway flood risk map KY

A geospatial analysis pipeline that combines LiDAR-derived terrain with stream data to score flood susceptibility for every road segment in a Kentucky county, checks the scores against FEMA flood maps and the July 2022 flood, and publishes the results as an interactive web map.

**Status:** Complete for the Breathitt County pilot. The pipeline runs from data download to map, the scores are validated, a cut-off road analysis is done, and the findings are written up in the [pilot report](https://claude.ai/artifact/VhdPpkM8bcmCHeW8c2V9te). Optional bridge handling is built in but has not yet been applied to the published results (see Limitations).

![Breathitt County roads colored by flood susceptibility, with the FEMA floodplain, July 2022 flood reports and cut-off roads](outputs/figures/breathitt_flood_map_overview.png)

*Breathitt County road flood susceptibility. Drawn from the project data; the interactive map shows the same layers.*

## Key Results (Breathitt County, 680 road miles)

- Of 680 road miles, 235 are rated High or Very high, led by KY-30, KY-1098, KY-542 and KY-15.
- The score separates FEMA floodplain roads from the rest with an AUC of 0.82, and 70% of floodplain road miles are rated High or Very high.
- Roads below the Jackson high-water marks (1939, 1957, July 2022) rank above roads higher up, with an AUC of 0.89 to 0.91.
- Closing the top 5% of segments cuts off 94 road miles if bridges and culverts stay open, and 418 miles if they can close. Crossing scores are the least reliable part of the model.

## Interactive Map

The map is in [`outputs/maps/breathitt_flood_map.html`](outputs/maps/breathitt_flood_map.html). You don't need Python or any GIS software to use it.

**Open it**

1. On GitHub, open the file and click **Download raw file** (GitHub doesn't display it as a map). If you cloned the repository, you already have it.
2. Double-click the downloaded file to open it in a web browser. You need an internet connection.

**Use it**

- **Zoom and pan** with the mouse wheel and by dragging.
- **Hover over a road** to see its name, score (0-100), class and biggest factor.
- **Click a black dot** to read the July 2022 flood reports at that location. Dot locations are approximate.
- **Use the checkboxes** (top right) to show or hide each score class, the flood reports and the FEMA 100-year floodplain. To see only the most susceptible roads, leave just High and Very high checked.
- **Tick "Cut off if top 5% close"** to highlight roads that would lose access in that what-if scenario (see step 11).
- **Switch the background** between the topographic map and aerial imagery.

Darker, wider lines mean a higher score. The score is a relative ranking of which roads are likely to flood first. It is not a forecast, a probability or a road closure list, so don't use it to decide whether a road is safe to drive.

## Data Sources

| Layer | Source | How it's acquired |
|---|---|---|
| Elevation | KyFromAbove LiDAR-derived DEMs | Scripted (`scripts/01_download_dem.py`, via [`abovepy`](https://pypi.org/project/abovepy/)) |
| Rainfall | NOAA Atlas 14 precipitation-frequency estimates | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Roads | Kentucky Transportation Cabinet (KYTC) "All Roads" centerlines | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Streams | NHDPlus HR / USGS hydrography (HU-4 0510) | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Bridges | National Bridge Inventory (manual) and OpenStreetMap (scripted) | `scripts/04a_get_bridges.py`, see [docs/data_sources.md](docs/data_sources.md) |
| Validation | FEMA flood hazard maps (NFHL) and FEMA gage high-water marks | Manual download, see [docs/data_sources.md](docs/data_sources.md) |
| Validation | July 2022 flood reports from the [NWS Jackson storm summary](https://www.weather.gov/jkl/July2022Flooding) | Included: `data/raw/events/breathitt_july2022_flood_reports.csv` |

## Project Steps

- [x] 1. Select a pilot county and define the study area (Breathitt County, ~495 sq mi)
- [x] 2. Collect elevation, road, stream and rainfall data (done: 651 KyFromAbove 5-ft DEM tiles, KYTC roads, NHDPlus HR, NOAA Atlas 14 24-hour rainfall)
- [x] 3. Clean the data and align coordinate systems and units
- [x] 4. Calculate road grade, terrain slope, low points and flow accumulation (10-ft grid; HAND, stream distance, likely culverts; ~11,200 road segments of ~100 m)
- [x] 5. Build a flood susceptibility score for each road segment (terrain-based 0-100 index; weights tuned in validation)
- [x] 6. Compare results against FEMA maps and past flooding (FEMA zones: AUC 0.82; FEMA gage high-water marks and July 2022 flood reports)
- [x] 7. Identify likely impacts, such as road closures and cut-off routes (road miles; population not yet counted)
- [x] 8. Visualize the results on an interactive map
- [x] 9. Document findings, limitations and future improvements (see the [pilot report](https://claude.ai/artifact/VhdPpkM8bcmCHeW8c2V9te))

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
│   ├── 04a_get_bridges.py     # OpenStreetMap bridge lines (NBI is a manual download)
│   ├── 05_score.py            # flood susceptibility score per segment
│   ├── 06_validate.py         # compare scores with FEMA zones, high-water marks and flood reports
│   ├── 07_map.py              # interactive web map
│   └── 08_cutoff.py           # roads cut off when flood-prone roads close
├── src/floodrisk/         # Reusable functions shared by the scripts
├── notebooks/             # Exploration and figures
├── data/
│   ├── raw/               # Untouched downloads (not tracked by git)
│   └── processed/         # Reprojected, clipped, derived layers (not tracked)
├── outputs/
│   ├── maps/              # Interactive maps
│   ├── validation/        # Validation report (Markdown)
│   ├── analysis/          # Cut-off road report (Markdown)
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

   Bridges (optional but recommended): the elevation data has no bridge decks, so bridge segments sample the stream bed. Download the NBI (see [docs/data_sources.md](docs/data_sources.md), section 8) and run `python scripts/04a_get_bridges.py` for OpenStreetMap bridges. Scoring (step 8, below) then matches them to the road segments.

8. Score each road segment (weights and breakpoints under `score`):
   ```bash
   python scripts/05_score.py
   ```
   Scales six factors to 0 (no concern) .. 1 (high concern) and combines them as a weighted sum, 0-100:

   | Factor | Weight | Based on |
   |---|---|---|
   | Low-lying | 0.30 | HAND: 0 ft → 1, ≥ 30 ft → 0 |
   | Stream size | 0.30 | Drainage area of the stream crossed or within 1,000 ft (log scale, 0.1–1,000 sq mi) |
   | Stream proximity | 0.15 | Distance to nearest NHDPlus stream: 0 ft → 1, ≥ 1,000 ft → 0 |
   | Crossing | 0.10 | Road crosses an NHDPlus stream or a likely culvert |
   | Depression | 0.10 | Closed low spot 0–3 ft deep |
   | Flatness | 0.05 | Terrain slope: ≤ 2% → 1, ≥ 15% → 0 |

   Bridge segments (from `bridges.sources`) use the HAND of the road approaches instead of the stream bed under the deck, and a `crossing` factor of 0.5 instead of 1 (`score.bridges`; not fitted, a judgement call). With no bridge files the scores are the same as before. After adding bridge files, rerun with `--overwrite` and compare the new validation report with the old one.

   Outputs `data/processed/<county>_road_scores.gpkg` with the factor values, `score`, `score_class` (Very low … Very high), `score_pctile` and `top_factor`. Classes: Very low < 20 ≤ Low < 40 ≤ Moderate < 50 ≤ High < 80 ≤ Very high. Weights and the High break were tuned once against FEMA (see the next step); Breathitt: 235 of 680 road miles High or Very high, led by KY-30, KY-1098, KY-542 and KY-15.
9. Validate against FEMA and past floods (settings under `validation`):
   ```bash
   python scripts/06_validate.py
   ```
   Measures how much of each road segment lies in the FEMA 1% floodplain (Zones A/AE) and the 0.2% zone, then reports the AUC (how well the score ranks floodplain roads above the rest), floodplain road miles by score class, each factor's AUC, and weights fitted to FEMA by logistic regression (tested on a west/east spatial split). It also compares road elevations with FEMA's gage high-water marks (converted from NGVD29 to NAVD88), including the July 2022 flood at Jackson. Writes `outputs/validation/<county>_validation.md` and `data/processed/<county>_road_validation.gpkg`.

   Breathitt results after tuning:

   | Check | Result |
   |---|---|
   | AUC vs FEMA floodplain | 0.82 (first weights: 0.75) |
   | Floodplain road miles rated High/Very high | 70% (first weights: 28%) |
   | Roads below the Jackson high-water marks (1939, 1957, July 2022) vs roads above, AUC | 0.89–0.91 |

   It also matches the roads named in the July 2022 flood reports to road segments (within 1 mile of each report point) and compares their scores with other roads. These reports were not used to tune the score.

   | Roads | Miles rated High/Very high | Median score |
   |---|---|---|
   | Named in a flood report | 46% | 49.3 |
   | All roads near the same reports | 40% | 47.3 |
   | Whole county | 34% | 44.8 |

   This is modest support for the score: much of the difference from the county comes from where the reports are. The full results are in [the validation report](outputs/validation/breathitt_validation.md).

10. Build the interactive map:
    ```bash
    python scripts/07_map.py --overwrite
    ```
    Writes `outputs/maps/<county>_flood_map.html` from the scores, county boundary, FEMA floodplain and flood reports. Run it again after changing the scores.

11. Find cut-off roads (settings under `cutoff`), then rebuild the map to show them:
    ```bash
    python scripts/08_cutoff.py --overwrite
    python scripts/07_map.py --overwrite
    ```
    Closes the highest-scoring segments and checks which remaining roads can still reach Jackson or leave the county on a state route. With bridge data there is a third scenario, "bridges follow approaches": culverts close by their own score, and a bridge closes only if the road beside it closes. Writes [the cut-off report](outputs/analysis/breathitt_cutoff.md).

    Miles of road cut off in Breathitt:

    | Closed (highest scores) | Bridges and culverts stay open | Bridges and culverts can close |
    |---|---|---|
    | Top 1% | 13 | 33 |
    | Top 2% | 31 | 161 |
    | Top 5% | 94 | 418 |
    | Top 10% | 143 | 514 |

    The result depends heavily on whether crossings close, and crossing scores are the least reliable because the elevation data has no bridge decks. Treat these as what-if scenarios, not predictions.

Each processing script skips outputs that already exist; pass `--overwrite` to recompute.

## Coordinate Reference System

All layers are reprojected to **EPSG:3089** (NAD83 / Kentucky Single Zone, US survey feet), the native CRS of KyFromAbove data. Elevations and distances are therefore in **feet**.

## Limitations

- The score is a relative, terrain-based index of which roads flood first, not a flood probability, depth or closure list. High and Very high cover about a third of road miles, so use `score_pctile` to rank the worst roads. Rainfall is not a factor.
- Weights were tuned against FEMA flood zones, which map only larger streams, so the 0.82 AUC is not an independent result and small-hollow flash flooding is underweighted. The July 2022 flood reports are an independent but rough check: locations are approximate, roads without a report are not known to be dry, and the sample is small. The USGS July 2022 high-water marks reviewed are all outside Breathitt.
- LiDAR bare-earth DEMs do not represent culverts or bridges, so road embankments act like dams in flow routing (the DEM is breached before flow accumulation) and bridge segments sample the stream bed. Bridge handling (`is_bridge`, `approach_hand_ft`) is implemented and tested on synthetic data, but the published scores, validation and cut-off numbers were produced without bridge data. To apply it, add the bridge files, rerun steps 8 to 11 with `--overwrite` and compare the new reports with the old ones. The NBI lists only structures over 20 ft, and OpenStreetMap is only as complete as local mapping.
- DEM flow accumulation counts only area inside the county grid, so it understates drainage area for rivers entering from upstream (the North Fork Kentucky River). NHDPlus HR drainage areas are used for those streams, but the HAND stream network is derived from the DEM (100 acres or more) rather than burned in from NHDPlus.
- FEMA's two most recent Jackson gage high-water marks (1957, July 2022) are digitized about 24 mi from the gage; `06_validate.py` moves them back to the gage location.
- Reclaimed surface-mined land on the east and southeast side of the county drains differently from natural slopes.
- NOAA Atlas 14 varies little within a county, so terrain drives the differences between segments. It assumes a stationary climate; Atlas 15 is in development.
- The cut-off analysis counts road miles, not people or homes.

## Future Work

1. Test on Perry County with the weights frozen, using USGS July 2022 high-water marks there.
2. Apply the bridge data and re-validate.
3. Count people and homes cut off.
4. Add rainfall scenarios from Atlas 14, and Atlas 15 when released.
5. Burn NHDPlus streams into the HAND calculation.
