# Weather history from Open-Meteo (ERA5)

Hourly weather for the models (features such as wind, mixing height, humidity, rain),
replacing the station weather, which has too many faults (`docs/weather_qa.md`).

- **Script:** `pipeline/openmeteo_weather.py`.
- **Tests:** `tests/test_openmeteo_weather.py`.
- **Log:** `data/logs/openmeteo_weather.log`.

## Source

- **Open-Meteo Historical Weather API:** `https://archive-api.open-meteo.com/v1/archive`.
  Checked 11 Oct 2026.
- **Model: ERA5** (`models=era5`), the ECMWF reanalysis from the Copernicus Climate Change
  Service. It is global, 0.25° (about 27 km here), hourly, from 1940, and arrives with
  about 5 days' delay.
- **Why ERA5 and not Open-Meteo's default "best match":** the default switches from ERA5 to
  ECMWF IFS (9 km) in 2017. ERA5 keeps one consistent model for 2016–2026, and it has the
  boundary layer height. ERA5-Land (0.1°) has no boundary layer height and could be added
  later for the stations.

## What is fetched

**Period:** 1 Jun 2016 to 7 days before the run (the first run: up to 3 Oct 2026).

**Times:** UTC (`timezone=GMT`).

**Variables** (10, the most one call weight covers):

| Variable | Unit | Notes |
|---|---|---|
| `temperature_2m` | °C | at the hour |
| `relative_humidity_2m` | % | at the hour |
| `precipitation` | mm | sum over the hour **before** the time stamp |
| `pressure_msl` | hPa | reduced to sea level |
| `surface_pressure` | hPa | at the cell's elevation |
| `wind_speed_10m` | m/s | `wind_speed_unit=ms` |
| `wind_direction_10m` | ° | where the wind comes from |
| `boundary_layer_height` | m | mixing height: low at night and in winter, so pollution stays near the ground |
| `shortwave_radiation` | W/m² | mean over the hour before |
| `cloud_cover` | % | at the hour |

**Locations:**
- **The 20 stations.**
  - Open-Meteo picks the ERA5 land cell nearest in elevation (`cell_selection=land`), so
    coastal stations don't get a sea cell.
  - Tirumala gets the 924 m cell, Visakhapatnam a 36 m cell.
  - The cell used is stored with each station.
- **A 0.25° grid over AP: 277 points.**
  - These are ERA5's own grid points (`cell_selection=nearest`) inside AP or within about
    13 km of it (two H3 rings of resolution 6).
  - 0.25° is ERA5's native resolution: a finer grid would only repeat values.

**Joining with our hourly station data:** ERA5's value at hh:00 UTC is the middle of the IST
clock hour (hh+5):00–(hh+6):00. In our tables that hour is labelled `time_utc` = hh:00 UTC
− 30 min. Precipitation and radiation cover the hour before the stamp, so they straddle two
of our hours.

## Limits and how the script keeps to them

**Open-Meteo's free tier** (terms and pricing pages, 11 Oct 2026):
- **Non-commercial use only:**
  - allowed: non-profit sites without ads or subscriptions, research at public
    institutions, educational use;
  - this open-source student project fits (a commercial deployment needs Open-Meteo's paid API).
- **Limits:** fewer than 10,000 calls a day, 5,000 an hour, 600 a minute and 300,000 a
  month.
- **Weighting:** one location with up to 10 variables and up to 14 days is one call; longer
  spans count proportionally. One location-year therefore costs about 26 calls.
- **The whole history costs about 80,000 calls:**
  - stations: 20 locations × 10.4 years = 5,400 calls;
  - grid: 277 points = 75,000 calls.

**The script:**
- **Stays below its own budgets** of 8,000 calls a day (leaving room for other uses), 4,000
  an hour and 500 a minute. These are rolling windows over a ledger of every request
  (`data/raw/openmeteo/ledger.csv`), so a restart doesn't reset the count.
- **Leaves room for the live loop** (since 29 Oct 2026): the backfill stops 1,000 a day,
  200 an hour and 50 a minute short of these budgets. The live loop's own requests (station
  forecast weather, wind grid, the newest days below, CAMS) need under 1,000 a day. Before
  this, the station forecast was skipped for 2 days (28–29 Oct) while the grid backfill used
  the whole budget.
- **One request** = 10 locations × one calendar year (weight about 260).
- **On HTTP 429** it waits 10 minutes; on network or server errors it retries with growing
  pauses.
- **Timeline:** the stations take about 2 hours. The grid then takes about 9–10 days at
  8,000 calls a day (started 11 Oct 2026; a PC restart stopped it from 14 to 16 Oct, so
  done around 22 Oct).

## Storage

- **Raw:** `data/raw/openmeteo/<set>/<set>_b<batch>_<year>.json.gz`, the untouched API
  response with the fetch time, URL and parameters (about 1.2 MB per 10 location-years;
  about 360 MB in all).
- **Resumable:** a chunk whose file exists is skipped. `--update` fetches the current year
  again where newer days are available.
- **Clean Parquet** in `data/processed/weather/`, written when a set is complete (or with
  `--clean`):
  - `<set>_locations.parquet`: `id` (station_id, or grid point number), the requested
    `lat`/`lon`, and the ERA5 cell used (`era5_lat`, `era5_lon`, `elevation_m`);
  - `<set>_hourly_<year>.parquet`: `id`, `time_utc`, the 10 variables (float32), one row per
    location and hour.

## Running, stopping, resuming

It runs in the tmux window `weather` of the session `airq`:

```bash
tmux new-window -d -t airq: -n weather -c "$PWD" \
  ".venv/bin/python -m pipeline.openmeteo_weather"     # start or resume (stations, then grid)
tmux kill-window -t airq:weather                        # stop; the next start resumes
.venv/bin/python -m pipeline.openmeteo_weather --clean  # Parquet from whatever is fetched
```

## Attribution (required, CC BY 4.0)

- Wherever this data or anything derived from it is shown (website, slides, paper), add
  **"Weather data by Open-Meteo.com"** with a link to <https://open-meteo.com/>.
- Credit the underlying data: **"Contains modified Copernicus Climate Change Service
  information (ERA5), 2016–2026"**.
- Mention the changes: converted from JSON to Parquet, times in UTC. Nothing else is
  changed.
- Licence: Creative Commons Attribution 4.0 International (CC BY 4.0).

## Limits of the data (for the models)

1. **ERA5 is a model at about 27 km**, not a measurement. It smooths city heat islands,
   sea breezes and hills: Tirumala and Tirupati are only partly separated.
2. **It is reliable for the large-scale weather** (wind direction, the monsoon, boundary
   layer depth through the day and the seasons), which is what matters most for pollution
   transport and dilution.
3. **Five days' delay:** for the live forecast, the recent days come from Open-Meteo's
   forecast API instead (`pipeline/forecast_xgb.py`).
