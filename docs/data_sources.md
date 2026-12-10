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

- **What:** Road centerline network with route attributes (route number, functional class, etc.).
- **Source:** Kentucky Transportation Cabinet GIS data, available through the KyGovMaps Open Data portal (search "KYTC road centerline").
- **Saved to:** `data/raw/roads/`
- **Tip:** Keep the route identifier and functional class fields. They're needed for step 7 (which closures matter most, and whether communities get cut off).

## 5. Streams: NHDPlus High Resolution *(manual)*

- **What:** Stream network, used to burn streams into the DEM and to compute Height Above Nearest Drainage (HAND).
- **Source:** USGS National Map Downloader: https://apps.nationalmap.gov/downloader/ → Hydrography → NHDPlus HR, downloaded by HU-4 watershed. Breathitt and Perry counties are in the Kentucky River basin (HU-4 0510, Kentucky–Licking).
- **Saved to:** `data/raw/streams/`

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

---

## Download log

| Dataset | Version / effective date | Downloaded | File(s) | Notes |
|---|---|---|---|---|
| KyFromAbove DEM | | | | |
| County boundary | | | | |
| NOAA Atlas 14 | Vol. 2 | | | |
| KYTC centerlines | | | | |
| NHDPlus HR | | | | |
| FEMA NFHL | | | | |
| Flood events | | | | |
