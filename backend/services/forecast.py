"""Station forecasts for the website's forecast view, from pipeline/forecast_xgb.py.

Reads data/processed/forecast_stations.parquet (again when it changes). Each station gets
its PM2.5 forecast, the CPCB category of that value as a PM2.5 sub-index (the hexagon
colours) and the wind at the valid hour: speed, the direction it comes from, and
wind_to, the direction it blows towards (the arrow on the map).
"""

import threading
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.models.schemas import ForecastSet, StationForecast
from pipeline.aqi import category, sub_index

FORECAST_FILE = "forecast_stations.parquet"
HOUR = timedelta(hours=1)
MODEL = "XGBoost on the past 24 h of PM2.5 and weather (docs/forecast.md)"


class ForecastUnavailable(RuntimeError):
    pass


def wind_to(direction: float | None) -> float | None:
    """Meteorological 'from' direction -> the direction the air moves to."""
    return None if direction is None else (direction + 180) % 360


def pm25_category(pm25: pd.Series) -> pd.Series:
    return category(
        pd.Series(np.floor(sub_index(pm25, "pm25") + 0.5), index=pm25.index)
    )


class ForecastRepository:
    def __init__(self, data_dir: Path):
        self._path = data_dir / FORECAST_FILE
        self._lock = threading.Lock()
        self._stamp = None
        self._df: pd.DataFrame | None = None

    def _load(self) -> pd.DataFrame:
        if not self._path.exists():
            raise ForecastUnavailable("no forecast yet: run pipeline.forecast_xgb")
        stamp = self._path.stat().st_mtime_ns
        if stamp != self._stamp:
            with self._lock:
                self._df = pd.read_parquet(self._path)
                self._stamp = stamp
        return self._df

    def at(self, horizon: int) -> ForecastSet:
        df = self._load()
        rows = df[df["horizon_h"] == horizon].sort_values("station_id")
        if rows.empty:
            raise ForecastUnavailable(f"no {horizon} h forecast")
        cats = pm25_category(rows["pm25_forecast"])
        opt = lambda v: None if pd.isna(v) else float(v)
        issued = rows["issued_utc"].iat[0].to_pydatetime()
        valid = rows["valid_utc"].iat[0].to_pydatetime()
        return ForecastSet(
            horizon_h=horizon,
            issued_utc=issued,
            data_until_utc=issued + HOUR,
            valid_utc=valid,
            valid_until_utc=valid + HOUR,
            model=MODEL,
            weather_source=str(rows["weather_source"].iat[0]),
            stations=[
                StationForecast(
                    station_id=int(r.station_id),
                    pm25_forecast=float(r.pm25_forecast),
                    pm25_now=opt(r.pm25_now),
                    category=c,
                    wind_speed=opt(r.wind_speed),
                    wind_direction=opt(r.wind_direction),
                    wind_to=wind_to(opt(r.wind_direction)),
                )
                for r, c in zip(rows.itertuples(), cats)
            ],
        )
