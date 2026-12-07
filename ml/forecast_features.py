"""Features for the station PM2.5 forecast (pipeline/forecast_xgb.py: training and serving).

At the end of hour t (an IST clock hour, labelled by its start as in hourly.parquet) a
forecast for hour t + h uses only what is known then:
- PM2.5: the past 24 hours (lags 0-23; 0 = hour t), their mean, max and the 6-h mean;
- weather at the station: the past 24-h mean of temperature, RH, wind speed, wind u/v,
  boundary layer height, MSL pressure and rain, and hour t's wind and boundary layer height
  (training: ERA5 from pipeline/openmeteo_weather.py; live: Open-Meteo's forecast API);
- time of the target hour: hour of day (IST), day of year (sin, cos), day of week,
  monsoon / winter;
- station context: elevation, distance to coast, urban share (ml/features.py; not the
  station's id, so the model also runs at stations it has never seen).

One XGBoost model per horizon, for all stations (PARAMS below).
"""

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from ml import features as ft
from pipeline.clean_openaq import NOT_LATEST_ONLY

ROOT = Path(__file__).resolve().parent.parent
HORIZONS = [6, 12, 24, 48]
LAGS = 24
TRAIN_FROM = pd.Timestamp("2022-01-01", tz="UTC")
STATIC = ["elevation_m", "dist_coast_km", "urban_share", "urban_share_ring"]
WEATHER = {
    "temperature_2m": "temp",
    "relative_humidity_2m": "rh",
    "wind_speed_10m": "wind",
    "boundary_layer_height": "blh",
    "pressure_msl": "pressure",
    "precipitation": "rain",
}
PARAMS = {
    "objective": "reg:squarederror",
    "tree_method": "hist",
    "max_depth": 6,
    "learning_rate": 0.05,
    "subsample": 0.8,
    "colsample_bytree": 0.8,
    "min_child_weight": 20,
    "n_estimators": 2000,
    "early_stopping_rounds": 50,
    "n_jobs": 16,
    "random_state": 0,
}


# ---------------------------------------------------------------------------- data


def hourly_pm25(processed: Path = ft.PROCESSED) -> pd.DataFrame:
    """station_id, time_utc (IST-hour label), pm25: valid hours, history + live (live wins)."""
    live = processed / "live_hourly.parquet"
    union = f"""SELECT station_id, time_utc, value, 1 AS prio
                FROM read_parquet('{processed / "hourly.parquet"}')
                WHERE parameter = 'pm25' AND valid"""
    if live.exists():
        union += f""" UNION ALL SELECT station_id, time_utc, value, 2
                      FROM read_parquet('{live}') WHERE parameter = 'pm25' AND valid
                      AND {NOT_LATEST_ONLY}"""
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    df = con.sql(f"""
        SELECT station_id, time_utc, value AS pm25 FROM ({union})
        QUALIFY row_number() OVER (PARTITION BY station_id, time_utc ORDER BY prio DESC) = 1
    """).df()
    df["time_utc"] = pd.to_datetime(df["time_utc"], utc=True)
    return df


def station_weather() -> pd.DataFrame:
    """ERA5 at each station on our hour labels: ERA5 at hh:00 UTC is the middle of the IST
    hour labelled hh:00 UTC - 30 min."""
    files = sorted(ft.WEATHER_DIR.glob("stations_hourly_*.parquet"))
    w = duckdb.sql(f"SELECT * FROM read_parquet({[str(f) for f in files]})").df()
    w["time_utc"] = pd.to_datetime(w["time_utc"], utc=True) - pd.Timedelta(minutes=30)
    rad = np.radians(w["wind_direction_10m"])
    w["u"] = -w["wind_speed_10m"] * np.sin(rad)
    w["v"] = -w["wind_speed_10m"] * np.cos(rad)
    cols = list(WEATHER) + ["u", "v"]
    return w.rename(columns={"id": "station_id"})[["station_id", "time_utc", *cols]]


def station_samples(
    pm: pd.DataFrame, weather: pd.DataFrame | None = None
) -> pd.DataFrame:
    """One row per hour t of one station: lags, weather summaries and targets y_h."""
    s = pm.set_index("time_utc")["pm25"].sort_index().asfreq("h")
    out = pd.DataFrame(index=s.index)
    for k in range(LAGS):
        out[f"lag_{k}"] = s.shift(k)
    lags = out[[f"lag_{k}" for k in range(LAGS)]]
    out["mean_24h"] = lags.mean(axis=1)
    out["max_24h"] = lags.max(axis=1)
    out["mean_6h"] = lags.iloc[:, :6].mean(axis=1)
    out["n_24h"] = lags.notna().sum(axis=1)
    if weather is not None and len(weather):
        w = weather.set_index("time_utc").sort_index().reindex(s.index)
        for col, short in WEATHER.items():
            agg = "sum" if col == "precipitation" else "mean"
            out[f"w_{short}_24h"] = w[col].rolling(24, min_periods=18).agg(agg)
        out["w_u_24h"] = w["u"].rolling(24, min_periods=18).mean()
        out["w_v_24h"] = w["v"].rolling(24, min_periods=18).mean()
        out["w_blh_now"] = w["boundary_layer_height"]
        out["w_wind_now"] = w["wind_speed_10m"]
    for h in HORIZONS:
        out[f"y_{h}"] = s.shift(-h)
    return out.rename_axis("time_utc").reset_index()


def target_time_features(t: pd.Series, h: int) -> pd.DataFrame:
    target = (t + pd.Timedelta(hours=h)).dt.tz_convert("Asia/Kolkata")
    doy = target.dt.dayofyear
    return pd.DataFrame(
        {
            "t_hour": target.dt.hour,
            "t_doy_sin": np.sin(2 * np.pi * doy / 365.25),
            "t_doy_cos": np.cos(2 * np.pi * doy / 365.25),
            "t_dow": target.dt.dayofweek,
            "t_monsoon": target.dt.month.isin([7, 8, 9]).astype(int),
            "t_winter": target.dt.month.isin([12, 1, 2]).astype(int),
        },
        index=t.index,
    )


def build_samples() -> pd.DataFrame:
    pm = hourly_pm25()
    pm = pm[pm["time_utc"] >= TRAIN_FROM - pd.Timedelta(hours=LAGS)]
    weather = station_weather()
    geo = pd.read_parquet(ft.FEATURES / "station_geography.parquet").set_index("id")
    parts = []
    for sid, g in pm.groupby("station_id"):
        d = station_samples(g, weather[weather["station_id"] == sid])
        d.insert(0, "station_id", sid)
        for col in STATIC:
            d[col] = geo.loc[sid, col] if sid in geo.index else np.nan
        parts.append(d[d["time_utc"] >= TRAIN_FROM])
    return pd.concat(parts, ignore_index=True)


# ---------------------------------------------------------------------------- model inputs


def xgb_features(df: pd.DataFrame, h: int) -> pd.DataFrame:
    base = [c for c in df.columns if c.startswith(("lag_", "w_")) or c in STATIC]
    base += ["mean_24h", "max_24h", "mean_6h", "n_24h"]
    return pd.concat([df[base], target_time_features(df["time_utc"], h)], axis=1)
