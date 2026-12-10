# Resilient-transportation-flood-risk-map-KY
A geospatial analysis pipeline that integrates LiDAR-derived terrain data with precipitation-frequency estimates to assess flood susceptibility across Kentucky road networks.

**Status:** In development

## Data Sources
- **Elevation:** KyFromAbove LiDAR-derived elevation models
- **Rainfall:** NOAA Atlas 14 precipitation-frequency estimates
- **Roads:** Kentucky Transportation Cabinet (KYTC) road centerlines
- **Validation:** FEMA flood hazard maps and past flood events

## Project Steps
1. Select a pilot county and define the study area.
2. Collect elevation, road, stream and rainfall data.
3. Clean the data and align coordinate systems and units.
4. Calculate road grade, terrain slope, low points and flow accumulation.
5. Build a flood susceptibility score for each road segment.
6. Compare results against FEMA maps and past flooding.
7. Identify likely impacts, such as road closures and cut-off routes.
8. Visualize the results on an interactive map.
9. Document findings, limitations and future improvements.

## Tools
Python (GeoPandas, Rasterio) and QGIS

## Limitations
This is a screening tool, not a hydraulic flood model or real-time
warning system. Culverts, drainage systems and soil conditions may not
be fully represented.
