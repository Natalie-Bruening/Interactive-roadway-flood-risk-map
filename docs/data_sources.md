# Data Sources

Where each dataset comes from, how to get it, and where to save it. The DEM is scripted; everything else is a manual download for now. Record the download date and version of each dataset in the table at the bottom so the results are reproducible.

---

## 1. Elevation: KyFromAbove LiDAR DEM *(scripted)*

- **What:** Bare-earth digital elevation models derived from statewide LiDAR. Phase 1 = 5 ft, Phases 2 and 3 = 2 ft.
- **How:** `python scripts/01_download_dem.py` (uses the `abovepy` package, which searches the KyFromAbove STAC catalog on AWS).
- **Native CRS:** EPSG:3089 (Kentucky Single Zone, US ft), organized in 5,000 × 5,000 ft tiles.
- **Saved to:** `data/raw/dem/`
- **More info:** https://kyfromabove.ky.gov, https://registry.opendata.aws/kyfromabove/

## 2. County boundary *(manual)*

Needed to clip every layer to the study area.

- **Source:** Kentucky county boundaries from the KyGovMaps Open Data portal, or US Census TIGER/Line county shapefile.
- **Saved to:** `data/raw/roads/` (or a new `data/raw/boundaries/` folder)

## 3. Rainfall: NOAA Atlas 14 *(manual)*

- **What:** Precipitation-frequency estimates (rainfall depth for a given duration and return period). Kentucky is covered by **Atlas 14 Volume 2** (Ohio River Basin and surrounding states).
- **Source:** NOAA Precipitation Frequency Data Server (PFDS): https://hdsc.nws.noaa.gov/pfds/, then the GIS data download page.
- **What to grab:** Gridded estimates for the region covering Kentucky, for a starter set of
  - durations: 1-hour, 6-hour, 24-hour
  - return periods: 2-, 10-, 25-, 100-year
- **Watch out:** Check the grid metadata for units and scaling. The grids are often stored as integers (e.g., thousandths of an inch) in a geographic CRS, so they need rescaling and reprojection to EPSG:3089.
- **Saved to:** `data/raw/rainfall/`
- **Note:** NOAA Atlas 15 (accounts for climate trends) is in development and will supersede Atlas 14. Swapping it in is a planned future improvement.

## 4. Roads: KYTC road centerlines *(manual)*

- **What:** Road centerline network with route attributes (route number, functional class, etc.). Public domain (CC0).
- **Source:** KYTC Division of Planning centerlines page: https://transportation.ky.gov/Planning/Pages/Centerlines.aspx
- **What to grab:** **All Roads** (`AllRds.zip`): state, county, city and private roads in one statewide file (`ROUTE_TYPE` / `GOV_LEVEL` tell them apart). Local roads are the ones up the hollows, where communities get cut off. Also grab the **Centerline Network Metadata** for field definitions.
- **CRS:** EPSG:6473 (NAD83(2011) / Kentucky Single Zone, US ft); `04_roads.py` reprojects to EPSG:3089.
- **Saved to:** `data/raw/roads/` (unzip into `data/raw/roads/AllRds/`; path set in `config.yaml` under `roads.path`)
- **Tip:** Keep the route identifier and functional class fields. They're needed for step 7 (which closures matter most, and whether communities get cut off).

## 5. Streams: NHDPlus High Resolution *(manual)*

- **What:** Stream network, used to burn streams into the DEM and to compute Height Above Nearest Drainage (HAND).
- **Source:** USGS National Map Downloader: https://apps.nationalmap.gov/downloader/ → Hydrography → NHDPlus HR, downloaded by HU-4 watershed. Breathitt and Perry counties are in the Kentucky River basin (HU-4 0510, Kentucky–Licking).
- **What to grab:** the **vector** download only (zipped file geodatabase, `.gdb` inside). Skip the raster `.7z` download.
- **Key layers:** `NHDFlowline` (stream lines) joined to `NHDPlusFlowlineVAA` on `NHDPlusID`; `TotDASqKm` is the total upstream drainage area, including area outside the county.
- **CRS:** EPSG:4269 (lon/lat) with Z and M values; `04_roads.py` flattens and reprojects it.
- **Saved to:** `data/raw/streams/` (unzip so the `.gdb` folder sits inside; path set in `config.yaml` under `nhdplus.gdb`)

## 6. Validation: FEMA National Flood Hazard Layer *(manual)*

- **What:** Mapped flood zones (100-year / 500-year floodplains).
- **Source:** FEMA Flood Map Service Center: https://msc.fema.gov → search the county → download the NFHL data.
- **Key layer:** `S_FLD_HAZ_AR` (flood hazard areas; the `FLD_ZONE` field holds zones like A, AE, X).
- **Watch out:** Rural counties sometimes have older or approximate (Zone A) mapping. Note the effective date.
- **Saved to:** `data/raw/fema/`

## 7. Validation: past flood events *(manual)*

The best evidence that the scores mean something. Collect whatever is available for the pilot county:

- **USGS high-water marks:** USGS STN Flood Event Viewer (https://stn.wim.usgs.gov/FEV/). Look for the July 2022 eastern Kentucky flood event.
- **NOAA Storm Events Database:** https://www.ncdc.noaa.gov/stormevents/ (flash flood / flood reports with locations and descriptions).
- **Road closures:** Ask at KTC or the KYTC district office covering the county whether historical closure records exist. Local news coverage of washed-out roads and bridges is a fallback.
- **Saved to:** `data/raw/events/` (store as CSV with lat/lon, date, source and description)

## 8. Bridges: National Bridge Inventory and OpenStreetMap *(NBI manual, OSM scripted)*

- **What:** Bridge locations. The elevation data has no bridge decks, so without them a road on a bridge looks like it sits in the stream bed.
- **NBI (manual):** FHWA National Bridge Inventory, Kentucky. Use the BTS/NTAD "National Bridge Inventory" feature layer (decimal-degree points) if you can; the FHWA ASCII files store coordinates in degrees-minutes-seconds and need decoding. Keep Breathitt (county FIPS 025) or the whole state, since the script clips to the county. Save as `data/raw/bridges/nbi_ky.gpkg` (or `.geojson`, `.shp`, or a `.csv` with `latitude` and `longitude` columns). A structure length column (`STRUCTURE_LEN_MT_049`, metres) is used if present. The NBI lists only structures over 20 ft long, so short spans and small culverts are missing.
- **OSM (scripted):** `python scripts/04a_get_bridges.py` saves `data/raw/bridges/osm_bridges.gpkg`. It includes short spans the NBI leaves out but is only as complete as local mapping.
- **Check:** after running `scripts/05_score.py --overwrite`, the log says how many bridges matched stream-crossing segments. Open both layers in QGIS over the road segments and spot-check a few bridges on aerial imagery.
- **Saved to:** `data/raw/bridges/` (paths set in `config.yaml` under `bridges.sources`)

---

## Download log

| Dataset | Version / effective date | Downloaded | File(s) | Notes |
|---|---|---|---|---|
| KyFromAbove DEM | | | | |
| County boundary | | | | |
| NOAA Atlas 14 | Vol. 2 (Ohio River Basin, `orb`), published 2006 | 2026-12-11 | `rainfall/orb{25,50,100}yr24ha.asc` (+ `...hal.asc`, `...hau.asc`) | 24-hour depth for 25/50/100-yr. `ha` = estimate, `hal`/`hau` = lower/upper 90% confidence limits (100-yr: 5.16 / 5.67 / 6.14 in). ESRI ASCII grid, EPSG:4322 (WGS72 lon/lat), ~30 arc-sec, values = inches × 1000, nodata -999. Breathitt means: 4.61 / 5.13 / 5.67 in |
| KYTC centerlines | All Roads (`AllRds`), KYTC extract 2026-11-28 | 2026-12-11 | `roads/AllRds.zip` → `roads/AllRds/AllRds.shp` | Statewide, state + county + city + private roads in one file (`GOV_LEVEL`/`ROUTE_TYPE`). CRS EPSG:6473 (NAD83(2011) KY Single Zone ftUS); reproject to 3089. Breathitt: ~680 mi |
| NHDPlus HR | HU-4 0510 vector GDB | 2026-12-11 | `streams/NHDPLUS_H_0510_HU4_GDB.zip` → `streams/NHDPLUS_H_0510_HU4_GDB.gdb` | CRS EPSG:4269 (lon/lat), Z+M geometry. Breathitt: 3,381 flowlines, all join to VAA. North Fork KY River TotDASqKm ≈ 3,197 |
| FEMA NFHL | Countywide FIRM database 21025C, effective 2024-08-13 (4 panels 2008-04-02) | 2026-12-11 | `fema/21025C_20240813.zip` → `fema/21025C_20240813/S_FLD_HAZ_AR.shp` | Shapefiles, EPSG:4269. Breathitt: Zone A 14.5 sq mi, AE 5.3, X 0.2% 1.5, X minimal 474. Also `S_HWM.shp` (5 FEMA high-water marks) |
| Flood events | | | | |
| Bridges (NBI) | | | `bridges/nbi_ky.gpkg` | |
| Bridges (OSM) | | | `bridges/osm_bridges.gpkg` | |
