"""Station forecasts of PM2.5 6, 12 and 24 hours ahead, with wind (website forecast view).

1. Models: XGBoost on the features of ml/forecast_features.py (the past 24 h of
   PM2.5 and weather, the target hour, station context), one per horizon. Trained on every
   forecast from 2022 on whose target is known; the tree count comes from early stopping on
   the newest four months, then the model is refit on everything. Saved in
   data/models/forecast_xgb_<h>h.json. Trained when missing or with --train.
2. Weather: Open-Meteo's forecast API (best-match model, no key) at the 20 station
   locations, hourly, from 2 days before the issue hour to 2 days after: the past 24 hours
   feed the model, the hour forecast gives the wind on the map. The raw answer is saved
   under data/raw/openmeteo/forecast/; calls count in the same budget ledger as
   pipeline.openmeteo_weather. (The models were trained on ERA5; the forecast model's own
   view of the past day is close, not identical.)
3. Forecast: issued at the newest hour with PM2.5 data at any station (t0). Stations with a
   valid PM2.5 at t0 get a forecast for t0 + 6, 12 and 24 h; the others none. While the live
   feed is down, t0 is the last hour received, so the forecasts are for hours already past;
   a run with no newer data does nothing (--force forecasts again).

Output: data/processed/forecast_stations.parquet: station_id, horizon_h, issued_utc (t0,
the hour label), valid_utc (t0 + h), pm25_forecast, pm25_now, wind_speed (m/s) and
wind_direction (° it comes from) at the valid hour, weather_source.
Also data/processed/forecast_wind.parquet: the forecast model's hourly 10-m wind from 2 days
before to 2 days after t0, at the stations and on a 0.5° grid over AP (one more small call,
2 variables), for the map's wind vectors (pipeline/wind.py): kind (station/grid), id, lat,
lon, time_utc, wind_speed, wind_direction, issued_utc.

Run from the project root (after the live tables; the hourly loop runs it):
    .venv/bin/python -m pipeline.forecast_xgb [--train]
"""

import argparse
import gzip
import json
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import xgboost as xgb

from ml import features as ft
from ml import forecast_features as fb
from pipeline.openmeteo_weather import Budget, weight

ROOT = Path(__file__).resolve().parent.parent
MODELS = ROOT / "data" / "models"
RAW = ROOT / "data" / "raw" / "openmeteo" / "forecast"
OUT = ROOT / "data" / "processed" / "forecast_stations.parquet"
WIND_OUT = ROOT / "data" / "processed" / "forecast_wind.parquet"
WIND_GRID_STEP = 0.5
WIND_VARIABLES = ["wind_speed_10m", "wind_direction_10m"]
URL = "https://api.open-meteo.com/v1/forecast"
HORIZONS = [6, 12, 24]
VALID_MONTHS = 4
VARIABLES = [*fb.WEATHER, "wind_direction_10m"]

log = logging.getLogger("forecast_xgb")


def setup_logging() -> None:
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(fmt)
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def model_path(h: int) -> Path:
    return MODELS / f"forecast_xgb_{h}h.json"


# ---------------------------------------------------------------------------- training


def train(samples: pd.DataFrame) -> None:
    for h in HORIZONS:
        rows = samples[samples["lag_0"].notna() & samples[f"y_{h}"].notna()]
        cut = rows["time_utc"].max() - pd.DateOffset(months=VALID_MONTHS)
        fit_part, valid = rows[rows["time_utc"] < cut], rows[rows["time_utc"] >= cut]
        m = xgb.XGBRegressor(**fb.PARAMS)
        m.fit(fb.xgb_features(fit_part, h), fit_part[f"y_{h}"],
              eval_set=[(fb.xgb_features(valid, h), valid[f"y_{h}"])], verbose=False)  # fmt: skip
        n_trees = m.best_iteration + 1
        final = xgb.XGBRegressor(
            **(fb.PARAMS | {"n_estimators": n_trees, "early_stopping_rounds": None})
        )
        final.fit(fb.xgb_features(rows, h), rows[f"y_{h}"])
        MODELS.mkdir(parents=True, exist_ok=True)
        final.save_model(model_path(h))
        log.info("h=%d: %d training rows to %s, %d trees", h, len(rows),
                 rows["time_utc"].max().strftime("%Y-%m-%d"), n_trees)  # fmt: skip


def load_models() -> dict[int, xgb.XGBRegressor]:
    models = {}
    for h in HORIZONS:
        m = xgb.XGBRegressor()
        m.load_model(model_path(h))
        models[h] = m
    return models


# ---------------------------------------------------------------------------- weather


def fetch_weather(
    stations: pd.DataFrame, start, end, variables=VARIABLES, what="forecast"
) -> pd.DataFrame:
    """Hourly forecast-model weather at the locations, on our hour labels (see ERA5 note in
    ml/forecast_features.station_weather: hh:00 UTC belongs to the label hh:00 - 30 min)."""
    params = {
        "latitude": ",".join(f"{x:.4f}" for x in stations["lat"]),
        "longitude": ",".join(f"{x:.4f}" for x in stations["lon"]),
        "hourly": ",".join(variables),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "wind_speed_unit": "ms",
        "timezone": "GMT",
    }
    budget = Budget()
    w = weight(len(stations), start, end)
    wait = budget.wait_for(w)
    if wait > 0:
        raise RuntimeError(
            f"Open-Meteo budget: next forecast request possible in {wait / 60:.0f} min"
        )
    budget.record(w, what)
    resp = httpx.get(URL, params=params, timeout=120)
    resp.raise_for_status()
    body = resp.json()
    body = body if isinstance(body, list) else [body]
    RAW.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    with gzip.open(RAW / f"{what}_{stamp}.json.gz", "wt") as f:
        json.dump(
            {"fetched_at_utc": stamp, "url": URL, "params": params, "response": body}, f
        )
    parts = []
    for sid, b in zip(stations["id"], body):
        h = b["hourly"]
        d = pd.DataFrame({v: np.asarray(h[v], dtype=float) for v in variables})
        d["time_utc"] = pd.to_datetime(h["time"]).tz_localize("UTC") - pd.Timedelta(
            minutes=30
        )
        d["station_id"] = sid
        parts.append(d)
    w = pd.concat(parts, ignore_index=True)
    rad = np.radians(w["wind_direction_10m"])
    w["u"] = -w["wind_speed_10m"] * np.sin(rad)
    w["v"] = -w["wind_speed_10m"] * np.cos(rad)
    return w


def wind_grid_points() -> pd.DataFrame:
    """A 0.5° lattice over AP (points whose H3 cell is an AP cell): ~70 points."""
    from pipeline import heatmap as hm

    cells = pd.read_parquet(ROOT / "data" / "processed" / "grid_cells.parquet")
    lon, lat = hm.pixel_centres(hm.raster_for(cells, WIND_GRID_STEP))
    return pd.DataFrame(
        {"id": range(len(lat)), "lat": np.round(lat, 3), "lon": np.round(lon, 3)}
    )


def wind_rows(
    weather: pd.DataFrame, locations: pd.DataFrame, kind: str, t0
) -> pd.DataFrame:
    w = weather.merge(
        locations[["id", "lat", "lon"]], left_on="station_id", right_on="id"
    )
    return pd.DataFrame({
        "kind": kind, "id": w["id"].astype("int64"), "lat": w["lat"], "lon": w["lon"],
        "time_utc": w["time_utc"], "wind_speed": w["wind_speed_10m"].round(2),
        "wind_direction": w["wind_direction_10m"].round(0), "issued_utc": t0,
    })  # fmt: skip


# ---------------------------------------------------------------------------- forecast


def forecast(pm: pd.DataFrame, weather: pd.DataFrame, models, t0) -> pd.DataFrame:
    """One row per station with PM2.5 at t0 and horizon."""
    geo = pd.read_parquet(ft.FEATURES / "station_geography.parquet").set_index("id")
    rows = []
    for sid, g in pm.groupby("station_id"):
        d = fb.station_samples(g, weather[weather["station_id"] == sid])
        now = d[d["time_utc"] == t0]
        if now.empty or pd.isna(now["lag_0"].iat[0]):
            continue
        now = now.copy()
        for col in fb.STATIC:
            now[col] = geo.loc[sid, col] if sid in geo.index else np.nan
        w = weather[weather["station_id"] == sid].set_index("time_utc")
        for h in HORIZONS:
            valid = t0 + pd.Timedelta(hours=h)
            pred = float(models[h].predict(fb.xgb_features(now, h))[0])
            rows.append({
                "station_id": int(sid), "horizon_h": h, "issued_utc": t0, "valid_utc": valid,
                "pm25_forecast": round(max(pred, 0.0), 1), "pm25_now": round(float(now["lag_0"].iat[0]), 1),
                "wind_speed": round(float(w["wind_speed_10m"].get(valid, np.nan)), 2),
                "wind_direction": round(float(w["wind_direction_10m"].get(valid, np.nan)), 0),
                "weather_source": "Open-Meteo forecast API (best match)",
            })  # fmt: skip
    return pd.DataFrame(rows)


def main(argv: list[str] | None = None) -> pd.DataFrame:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--train", action="store_true", help="retrain the models first")
    ap.add_argument("--force", action="store_true", help="forecast even if up to date")
    args = ap.parse_args(argv)
    if args.train or not all(model_path(h).exists() for h in HORIZONS):
        train(fb.build_samples())
    models = load_models()

    pm = fb.hourly_pm25()
    t0 = pm["time_utc"].max()
    if OUT.exists() and not (args.force or args.train):
        old = pd.read_parquet(OUT, columns=["issued_utc"])
        if len(old) and old["issued_utc"].max() == t0:
            log.info(
                "forecast already issued at %s (no newer PM2.5 data): nothing to do", t0
            )
            return pd.read_parquet(OUT)
    pm = pm[pm["time_utc"] > t0 - pd.Timedelta(hours=fb.LAGS + 6)]
    stations = ft.stations()
    stations = stations[stations["id"].isin(pm["station_id"].unique())]
    start = (t0 - timedelta(days=2)).date()
    end = (t0 + timedelta(days=2)).date()
    weather = fetch_weather(stations, start, end)
    out = forecast(pm, weather, models, t0)
    out.to_parquet(OUT, index=False)
    winds = [wind_rows(weather, stations, "station", t0)]
    try:
        grid = wind_grid_points()
        gw = fetch_weather(grid, start, end, WIND_VARIABLES, "forecast_wind_grid")
        winds.append(wind_rows(gw, grid, "grid", t0))
    except (RuntimeError, httpx.HTTPError) as exc:
        log.warning("no grid wind forecast this time: %s", exc)
    pd.concat(winds, ignore_index=True).to_parquet(WIND_OUT, index=False)
    log.info("issued at %s (IST %s): %d stations x %s h", t0,
             t0.tz_convert("Asia/Kolkata").strftime("%d %b %H:%M"),
             out["station_id"].nunique(), HORIZONS)  # fmt: skip
    return out


if __name__ == "__main__":
    setup_logging()
    main()
