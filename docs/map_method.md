# How the map estimates PM2.5 between stations

Andhra Pradesh has about 20 government monitoring stations. The map shows them as pins
(coloured by CPCB AQI) and, between them, an **estimate** of PM2.5. This note explains how the
estimate is made and where it is weak.

## 1. Daily estimate on hexagons (`pipeline/grid_pm25.py`)

- The state is covered by H3 resolution-6 hexagons (about 6 km across, 4,309 cells) inside the
  OpenStreetMap boundary of AP (`ml/idw.py`).
- For every IST day, each station's **daily mean PM2.5** is taken from its valid hourly values
  (at least 16 hours, as CPCB requires for a 24-hour value). Hours that only come from OpenAQ's
  `/latest` fallback are left out (`docs/live_fallback.md`).
- A day gets a surface only when at least **6 stations** have a daily mean.
- Each cell's value is the **inverse distance weighted (IDW)** mean of the stations, with
  weights 1 / distance (power 1, great-circle distance).
- Each cell also stores the distance to its nearest reporting station. Cells more than 50 km
  from any station are drawn faint: there the estimate is least certain.
- Output: `data/processed/grid_pm25_daily.parquet` (day, cell, PM2.5, category, nearest_km).

## 2. Smooth surface for display (`pipeline/heatmap.py`, `backend/services/heatmap.py`)

The hexagon values are drawn as a smooth picture by ordinary kriging (PyKrige, spherical
variogram, nugget 0) onto a 0.025° grid. It adds no information: it is the same numbers
drawn smoothly.

## 3. PM2.5 at a given hour (routes and "best time to leave", `backend/services/pm25_time.py`)

Routes need PM2.5 at the time you pass a place:

    PM2.5(cell, t) = daily estimate(cell) x hour factor(cell, t)

- where the **station forecast** covers t (`docs/forecast.md`), the hour factor comes from
  the forecasts, spread to the cells by inverse distance;
- elsewhere it comes from the **typical daily cycle** of each station and month
  (`pipeline/pm25_cycle.py`).

## 4. Street-scale surface for Vijayawada (`pipeline/city_surface.py`)

Where at least 3 stations lie close together (today only Vijayawada), a finer surface
(~330 m) corrects the state estimate towards each station's own value near that station.
It is used for walking and cycling routes in the city (`docs/routing_city.md`).

## 5. When the station feed is late: CAMS model estimate (`pipeline/cams.py`)

If the newest station data is more than 3 hours old, the website shows the CAMS global
air-quality forecast (Copernicus, via Open-Meteo) at the stations, corrected per station by
a linear fit to past measurements (`python -m pipeline.cams --fit-bias`). It is always
labelled **"Model estimate (CAMS), not a measurement"** and is never written into the
measurement tables.

## Limits

- Between stations the value is an estimate, not a measurement; far from stations (and in
  the hills and agency areas, which have no stations) it can be well off.
- The daily estimate is smooth: it does not show local hot spots such as a busy junction or
  a single factory.
- Live station readings are not validated by CPCB; they go through our cleaning checks
  first (`pipeline/clean_openaq.py`, `docs/data_pipeline.md`).
