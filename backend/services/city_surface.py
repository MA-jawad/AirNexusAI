"""Street-scale PM2.5 surfaces for cities with several stations (pipeline/city_surface.py).

For the map: a city's grid for a day. For routes: the factor city / state estimate at a
point (1 outside the city grids), applied on top of the state PM2.5 at the time you pass.
"""

import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

FILE = "city_surface.parquet"


@dataclass
class CityGrid:
    city: str
    day: date
    lat0: float
    lon0: float
    step: float
    nx: int
    ny: int
    values: np.ndarray  # (ny, nx), row 0 = south
    n_stations: int

    def index(self, lat, lon) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        i = np.floor((np.asarray(lat) - self.lat0) / self.step).astype(int)
        j = np.floor((np.asarray(lon) - self.lon0) / self.step).astype(int)
        inside = (i >= 0) & (i < self.ny) & (j >= 0) & (j < self.nx)
        return np.clip(i, 0, self.ny - 1), np.clip(j, 0, self.nx - 1), inside


class CitySurfaceRepository:
    def __init__(self, data_dir: Path):
        self._path = Path(data_dir) / FILE
        self._lock = threading.Lock()
        self._stamp = None
        self._df: pd.DataFrame | None = None

    def _load(self) -> pd.DataFrame:
        if not self._path.exists():
            return pd.DataFrame(columns=["city", "day"])
        stamp = self._path.stat().st_mtime_ns
        if stamp != self._stamp:
            with self._lock:
                df = pd.read_parquet(self._path)
                df["day"] = pd.to_datetime(df["day"]).dt.date
                self._df, self._stamp = df, stamp
        return self._df

    def grids(self, day: date | None = None) -> list[CityGrid]:
        """Each city's grid for `day` (default: its newest day); none if that day is missing."""
        out = []
        for city, g in self._load().groupby("city"):
            r = g[g["day"] == day] if day else g[g["day"] == g["day"].max()]
            if r.empty:
                continue
            r = r.iloc[0]
            vals = np.asarray(r["values"], dtype=np.float32).reshape(
                int(r["ny"]), int(r["nx"])
            )
            out.append(CityGrid(city, r["day"], float(r["lat0"]), float(r["lon0"]), float(r["step"]),
                                int(r["nx"]), int(r["ny"]), vals, int(r["n_stations"])))  # fmt: skip
        return out

    def factor(self, lat, lon, state_value_at, day: date | None = None) -> np.ndarray:
        """City estimate / state estimate at the points (1 outside every city grid).
        `state_value_at(lat, lon)` gives the state daily estimate there."""
        lat, lon = np.asarray(lat, dtype=float), np.asarray(lon, dtype=float)
        out = np.ones(len(lat))
        for g in self.grids(day):
            i, j, inside = g.index(lat, lon)
            if not inside.any():
                continue
            city = g.values[i[inside], j[inside]]
            state = state_value_at(lat[inside], lon[inside])
            ok = np.isfinite(city) & np.isfinite(state) & (state > 0)
            f = np.ones(int(inside.sum()))
            f[ok] = np.clip(city[ok] / state[ok], 0.5, 2.0)
            out[inside] = f
        return out
