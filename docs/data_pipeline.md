# Data pipeline: ingestion, cleaning, storage, fallbacks

All station data comes from government monitors (CPCB / APPCB) through free sources. Nothing
is ever deleted: problem readings are flagged and kept. All times are stored in UTC and shown
in IST.

## 1. Sources and jobs

| Job | What it does | When |
|---|---|---|
| `pipeline.openaq_stations` | finds the AP stations in OpenAQ (`data/processed/ap_stations.csv`) | once |
| `pipeline.openaq_archive` | downloads the OpenAQ history archive (public S3 bucket, no key) | once |
| `pipeline.cpcb_manual` | reads CPCB portal files downloaded **by hand** (the portal forbids scripts; `docs/cpcb_downloads.md`) | once |
| `pipeline.clean_history` | merges OpenAQ + CPCB history into `hourly.parquet` and `aqi_hourly.parquet` | after the two above |
| `pipeline.openaq_latest` | **every hour**: newest readings of every AP sensor → live tables | live loop |
| `pipeline.openmeteo_weather` | ERA5 weather history at the stations and on a 0.25° grid (for forecast training) | backfill, resumable |
| `pipeline.cams` | CAMS model PM2.5/PM10 at the stations (labelled fallback, never a measurement) | live loop, every 3 h |
| `pipeline.firms` | NASA FIRMS active fires | live loop, every 6 h |
| `pipeline.gee --daily` | Sentinel-5P NO₂/SO₂/CO and MODIS AOD per grid cell (Google Earth Engine) | live loop, daily |
| `pipeline.news` | news headlines from RSS and GDELT (`docs/news.md`) | live loop |
| `pipeline.industries` | industrial sites from OpenStreetMap + WRI power plants (`docs/industries.md`) | once |

`scripts/live_loop.sh` runs the hourly chain: `openaq_latest` → `grid_pm25` (map) →
`city_surface` → `forecast_xgb`, then fires, CAMS, news and satellite. A failed step is
logged and the loop goes on; the next run catches up from the last reading we hold.

**Raw first:** every API response is stored untouched with its fetch time under
`data/raw/` before any cleaning (raw → clean → features).

## 2. Hours

Hours are IST clock hours (hh:00–hh+1:00 IST), like CPCB, stored as `time_utc` = the start of
the hour (hh:30 UTC). A 15-minute reading's stamp marks the **start** of its 15 minutes, so
an hour holds the readings stamped hh:00, hh:15, hh:30 and hh:45 IST. This reproduces
CPCB's own 1-hour values.

## 3. Cleaning (`pipeline/clean_openaq.py`, shared by history and live data)

1. Old or duplicate OpenAQ location ids are mapped to one station (e.g. Amaravati's old id).
2. Units are fixed per sensor (some sensors report µg/m³ under a ppb label, or the reverse;
   `pipeline/units_check.py`).
3. Readings outside a plausible range are dropped and counted per hour (`n_rejected`).
4. Hourly mean per station, pollutant and IST hour (`n_readings` = readings used).
5. Flags (the row is kept, `valid` says whether it may be used):
   - `out_of_range`, `unit_unknown`;
   - `suspect_period`, `weather_fault`: known faulty periods of an instrument;
   - `stuck`: the same value for many hours in a row;
   - `spike`: far from the values around it (Hampel filter; kept, as it may be real);
   - `pm25_gt_pm10`: PM2.5 above PM10 in the same hour.
6. The AQI (`pipeline/aqi.py`) follows CPCB's National AQI: 24-hour means for PM2.5, PM10,
   NO₂, SO₂; 8-hour for CO and O₃; at least 3 sub-indices including PM2.5 or PM10
   (`docs/aqi_method.md`).

The Data Explorer page shows the flags per station and month.

## 4. Storage

Parquet files under `data/processed/` (read with pandas and DuckDB; no database server is
needed):

| File | Content |
|---|---|
| `stations.parquet` | station id, name, city, coordinates, first/last hour |
| `hourly.parquet`, `live_hourly.parquet` | hourly concentration per station and pollutant, with flags (history / live) |
| `aqi_hourly.parquet`, `aqi_live.parquet` | hourly CPCB AQI with sub-indices |
| `grid_pm25_daily.parquet` | daily PM2.5 estimate per hexagon (`docs/map_method.md`) |
| `forecast_stations.parquet`, `forecast_wind.parquet` | station forecasts and forecast wind (`docs/forecast.md`) |
| `pm25_cycle.parquet`, `city_surface.parquet` | typical daily cycle; Vijayawada street-scale surface |
| `cams/`, `fires.parquet`, `satellite.parquet`, `industries.parquet`, `news.parquet` | the other layers |

The API reads history + live; for the same station, hour and pollutant, live wins.

## 5. Fallbacks

- **Live feed late or down:** the website says how old the newest data is. After 3 hours it
  also shows the CAMS model estimate at the stations, clearly labelled.
- **A station's `/measurements` fail at OpenAQ:** its `/latest` value fills only hours that
  have no measured reading (`source = "openaq_latest"`); measured readings replace it later.
  These hours are shown in the app but never used for the daily map, model training or the
  typical cycle (`docs/live_fallback.md`).
- **Stations that keep failing** are retried less often, and back to hourly after one good
  request.
- **The watchdog** (`scripts/watchdog.sh`, every 10 min) restarts a stopped piece once and
  sends a Telegram alert to the admin when something stays down or data gets old
  (`docs/operations.md`).
