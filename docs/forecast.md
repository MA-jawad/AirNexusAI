# Station PM2.5 forecast

The website forecasts PM2.5 at each station **6, 12 and 24 hours** after the newest hour of
data. The forecast feeds the Forecast page, the map's forecast view (with forecast wind) and
the "best time to leave" advice of the trip planner.

## Model (`ml/forecast_features.py`, `pipeline/forecast_xgb.py`)

One XGBoost regression model per horizon, shared by all stations. For an hour t it uses only
what is known at the end of that hour:

| Input | Details |
|---|---|
| PM2.5 history | the past 24 hourly values (lags 0–23), their mean, max and 6-hour mean, and how many are present |
| Weather | past 24-hour means of temperature, humidity, wind speed and direction (u, v), boundary layer height, pressure and rain sum; hour t's wind and boundary layer height |
| Time of the target hour | hour of day (IST), day of year (sin, cos), day of week, monsoon / winter flags |
| Station context | elevation, distance to the coast, urban land share (`ml/features.py`); not the station id, so the model also runs at new stations |

## Training

    .venv/bin/python -m ml.features                  # station geography (OSM + elevation tiles), once
    .venv/bin/python -m pipeline.openmeteo_weather   # ERA5 weather at the stations (history)
    .venv/bin/python -m pipeline.forecast_xgb --train

- Training rows: every hour from 2022 on whose target hour is known (needs the station
  history, see `docs/cpcb_downloads.md`, and the ERA5 weather).
- The number of trees comes from early stopping on the newest four months; the model is
  then refit on all rows. Models are saved as `data/models/forecast_xgb_<h>h.json`.
- `pipeline.forecast_xgb` trains automatically when the model files are missing.

## Serving (every hour, `scripts/live_loop.sh`)

1. The issue hour t0 is the newest hour with PM2.5 at any station. If a forecast was
   already issued for t0, nothing happens.
2. Weather for the past day and the next two days comes from Open-Meteo's forecast API at
   the stations (raw answers stored in `data/raw/openmeteo/forecast/`), plus 10-m wind on a
   0.5° grid for the map's wind arrows.
3. Every station with a valid PM2.5 at t0 gets a forecast for t0 + 6, 12 and 24 h.
4. Output: `data/processed/forecast_stations.parquet` and `forecast_wind.parquet`, served
   by `GET /api/v1/forecast?horizon=6|12|24`, `GET /api/v1/stations/wind` and `GET /api/v1/grid/wind`.

## Limits

- The models were trained with ERA5 weather; live forecasts use the forecast model's
  weather, which is close but not identical.
- Sudden spikes (a fire, a festival night) are hard to see coming from the past day alone.
- While the station feed is paused, t0 stays at the last hour received, so the "forecast"
  is for hours already past; the page says so.
