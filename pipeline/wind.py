"""Wind field over AP for the map (wind vectors) and later the particle view.

Inputs, all from Open-Meteo, as points with the 10-m wind on our hour labels (ERA5's value at
hh:00 UTC belongs to the IST hour labelled hh:00 - 30 min, see ml/forecast_features.py):
1. ERA5 at the 20 stations (data/processed/weather/stations_hourly_*.parquet, ~5 days behind);
2. ERA5 on the 0.25° grid around AP (grid_hourly_*.parquet; being fetched until ~21 Oct
   2026, so only some grid points exist yet: the field gets finer as they arrive);
3. the forecast model's wind written by pipeline/forecast_xgb.py at each forecast
   (forecast_wind.parquet: stations + a 0.5° AP grid, 2 days before to 2 days after the
   issue hour). Used for forecast hours, and for recent hours that ERA5 does not have yet.

field(): inverse-distance weighting (power 2, NEIGHBOURS nearest points) of the u/v
components onto a 0.05° grid, kept where the grid point's H3 cell is an AP cell. Speeds come
from the interpolated vector (where nearby winds disagree, the mean wind is weaker).
Directions follow the meteorological convention: the direction the wind comes FROM.
"""

from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from pipeline import heatmap as hm

ROOT = Path(__file__).resolve().parent.parent
WEATHER_DIR = ROOT / "data" / "processed" / "weather"
FORECAST_WIND = ROOT / "data" / "processed" / "forecast_wind.parquet"
STEP = 0.05
NEIGHBOURS = 8
POWER = 2
ERA5_SHIFT = pd.Timedelta(minutes=30)


def to_uv(speed, direction_from):
    rad = np.radians(direction_from)
    return -np.asarray(speed) * np.sin(rad), -np.asarray(speed) * np.cos(rad)


def from_uv(u, v):
    u, v = np.asarray(u, dtype=float), np.asarray(v, dtype=float)
    return np.hypot(u, v), (np.degrees(np.arctan2(-u, -v)) + 360) % 360


COLUMNS = ["kind", "id", "lat", "lon", "time_utc", "u", "v", "source"]


def era5_points(
    start: pd.Timestamp, end: pd.Timestamp, weather_dir: Path = WEATHER_DIR
) -> pd.DataFrame:
    """ERA5 wind at the stations and grid points for hour labels start..end (inclusive)."""
    parts = []
    for kind in ("stations", "grid"):
        years = range(start.year, end.year + 2)
        files = [
            str(f)
            for y in years
            if (f := weather_dir / f"{kind}_hourly_{y}.parquet").exists()
        ]
        locs = weather_dir / f"{kind}_locations.parquet"
        if not files or not locs.exists():
            continue
        w = duckdb.execute(
            f"""SELECT id, time_utc, wind_speed_10m AS s, wind_direction_10m AS d
                FROM read_parquet({files}) WHERE time_utc BETWEEN ? AND ?
                AND wind_speed_10m IS NOT NULL AND wind_direction_10m IS NOT NULL""",
            [start + ERA5_SHIFT, end + ERA5_SHIFT],
        ).df()
        if w.empty:
            continue
        loc = pd.read_parquet(locs)
        lat, lon = ("lat", "lon") if kind == "stations" else ("era5_lat", "era5_lon")
        w = w.merge(
            loc[["id", lat, lon]].rename(columns={lat: "lat", lon: "lon"}), on="id"
        )
        w["time_utc"] = pd.to_datetime(w["time_utc"], utc=True) - ERA5_SHIFT
        w["u"], w["v"] = to_uv(w["s"], w["d"])
        w["kind"] = "station" if kind == "stations" else "grid"
        w["source"] = "ERA5 (Open-Meteo)"
        parts.append(w[COLUMNS])
    return (
        pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=COLUMNS)
    )


def forecast_points(start, end, path: Path = FORECAST_WIND) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=COLUMNS)
    f = pd.read_parquet(path)
    f = f[f["time_utc"].between(start, end)].dropna(
        subset=["wind_speed", "wind_direction"]
    )
    f = f.assign(source="Open-Meteo forecast (best match)")
    f["u"], f["v"] = to_uv(f["wind_speed"], f["wind_direction"])
    return f[COLUMNS].reset_index(drop=True)


def points(
    start, end, weather_dir: Path = WEATHER_DIR, forecast_path: Path = FORECAST_WIND
) -> pd.DataFrame:
    """Wind points for each hour label in start..end: ERA5 where it has the hour, else the
    forecast model's wind (for hours ERA5 does not cover yet, or the future)."""
    era5 = era5_points(start, end, weather_dir)
    fc = forecast_points(start, end, forecast_path)
    fc = fc[~fc["time_utc"].isin(set(era5["time_utc"]))]
    return pd.concat([era5, fc], ignore_index=True) if len(fc) else era5


def mean_wind(p: pd.DataFrame) -> pd.DataFrame:
    """Vector mean per point over the hours given (e.g. one IST day)."""
    if p.empty:
        return p
    g = p.groupby(["kind", "id"], as_index=False).agg(
        lat=("lat", "first"), lon=("lon", "first"), u=("u", "mean"), v=("v", "mean"),
        source=("source", "first"), hours=("time_utc", "nunique"),
    )  # fmt: skip
    return g


@dataclass
class Field:
    lat: np.ndarray
    lon: np.ndarray
    speed: np.ndarray
    direction: np.ndarray  # degrees the wind comes from


def target_points(
    cells: pd.DataFrame, step: float = STEP
) -> tuple[np.ndarray, np.ndarray]:
    r = hm.raster_for(cells, step)
    lon, lat = hm.pixel_centres(r)
    return np.round(lat, 4), np.round(lon, 4)


def field(src: pd.DataFrame, lat: np.ndarray, lon: np.ndarray) -> Field:
    """IDW of u and v from the source points (one value per point) onto lat/lon."""
    if src.empty:
        nan = np.full(len(lat), np.nan)
        return Field(lat, lon, nan, nan)
    sx = src["lon"].to_numpy(float) * hm.KX
    sy = src["lat"].to_numpy(float) * hm.KY
    d = np.hypot(lon[:, None] * hm.KX - sx[None], lat[:, None] * hm.KY - sy[None])
    k = min(NEIGHBOURS, len(src))
    idx = np.argpartition(d, k - 1, axis=1)[:, :k]
    dk = np.take_along_axis(d, idx, axis=1)
    w = 1 / np.maximum(dk, 0.5) ** POWER
    w /= w.sum(axis=1, keepdims=True)
    u = (w * src["u"].to_numpy(float)[idx]).sum(axis=1)
    v = (w * src["v"].to_numpy(float)[idx]).sum(axis=1)
    speed, direction = from_uv(u, v)
    return Field(lat, lon, speed, direction)
