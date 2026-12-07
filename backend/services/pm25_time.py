"""Estimated PM2.5 on the grid cells at any time: routing at the time you pass.

PM2.5(cell, t) = daily estimate(cell) x hour factor(cell, t):
- daily estimate: the newest day of the estimated-PM2.5 grid (pipeline/grid_pm25.py);
- hour factor, where the station forecast (pipeline/forecast_xgb.py) covers t: each
  station's forecast / its mean PM2.5 on that day, at the issue hour (the observed value)
  and 6, 12 and 24 h later, spread to the cells by inverse distance like the map's forecast
  preview (pipeline/heatmap.forecast_cells), and interpolated linearly in time between
  them (each value stands for the middle of its hour);
- hour factor elsewhere: the typical daily cycle (pipeline/pm25_cycle.py), the stations'
  usual ratio of that IST hour to the day's mean in that month, spread the same way; flat
  (1) if that file is missing.
Outside the grid (outside AP) there is no estimate. A trip counts such stretches at the mean
of the AP cells at that time and marks them "no estimate".
"""

import threading
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import h3
import numpy as np
import pandas as pd

from pipeline import heatmap as hm

IST_SECONDS = 19800
TYPICAL, FORECAST, NONE = 0, 1, 2  # where a value comes from
IDW_POWER = 2


def idw_weights(cell_lat, cell_lon, site_lat, site_lon) -> np.ndarray:
    """(cells, sites) inverse-distance weights, as pipeline/heatmap.forecast_cells."""
    d = np.hypot(
        (np.asarray(cell_lon)[:, None] - np.asarray(site_lon)[None]) * hm.KX,
        (np.asarray(cell_lat)[:, None] - np.asarray(site_lat)[None]) * hm.KY,
    )
    w = 1 / np.maximum(d, 1.0) ** IDW_POWER
    return w / w.sum(axis=1, keepdims=True)


@dataclass
class PM25Field:
    """PM2.5 at any cell and time (see the module docstring)."""

    h3_index: dict[str, int]
    res: int
    base: np.ndarray  # (n,) daily estimate of base_day, NaN where none
    base_day: date
    cycle: np.ndarray  # (n, 12, 24) hour factors by month and IST hour
    cycle_mean: np.ndarray  # (12, 24) mean over the cells of base x cycle
    has_cycle: bool
    fc_t: np.ndarray  # (k,) epoch seconds of the forecast values (k = 0, or >= 2)
    fc_ratio: np.ndarray  # (k, n)
    fc_mean: np.ndarray  # (k,) mean over the cells of base x ratio
    issued: datetime | None

    @property
    def forecast_until(self) -> datetime | None:
        return (
            datetime.fromtimestamp(self.fc_t[-1] + 1800, UTC)
            if len(self.fc_t)
            else None
        )

    def forecast_covers(self, start: float, end: float) -> bool:
        """Does the station forecast cover all of [start, end] (epoch seconds)? Same half-hour
        margin as sample()."""
        return (
            len(self.fc_t) >= 2
            and start >= self.fc_t[0] - 1800
            and end <= self.fc_t[-1] + 1800
        )

    def cells_of(self, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
        """Grid row of each point, -1 outside the grid."""
        return np.fromiter(
            (
                self.h3_index.get(h3.latlng_to_cell(float(a), float(b), self.res), -1)
                for a, b in zip(lat, lon)
            ),
            dtype=np.int64,
            count=len(lat),
        )

    def sample(self, idx, t) -> tuple[np.ndarray, np.ndarray]:
        """PM2.5 (µg/m³) at grid rows `idx` (-1: outside) and times `t` (epoch seconds),
        and each value's source (TYPICAL, FORECAST or NONE = outside, the AP mean)."""
        idx = np.asarray(idx, dtype=np.int64)
        t = np.asarray(t, dtype=float)
        local = t + IST_SECONDS
        hour = ((local // 3600) % 24).astype(np.int64)
        month = (
            local.astype("datetime64[s]").astype("datetime64[M]").astype(np.int64) % 12
        )
        inside = idx >= 0
        safe = np.where(inside, idx, 0)
        base = self.base[safe]
        value = base * self.cycle[safe, month, hour]
        mean = self.cycle_mean[month, hour]
        source = np.full(len(t), TYPICAL)
        if len(self.fc_t) >= 2:
            fc = (t >= self.fc_t[0] - 1800) & (t <= self.fc_t[-1] + 1800)
            if fc.any():
                tc = np.clip(t[fc], self.fc_t[0], self.fc_t[-1])
                j = np.clip(
                    np.searchsorted(self.fc_t, tc, side="right") - 1,
                    0,
                    len(self.fc_t) - 2,
                )
                w = (tc - self.fc_t[j]) / (self.fc_t[j + 1] - self.fc_t[j])
                rows = safe[fc]
                ratio = (1 - w) * self.fc_ratio[j, rows] + w * self.fc_ratio[
                    j + 1, rows
                ]
                value[fc] = base[fc] * ratio
                mean[fc] = (1 - w) * self.fc_mean[j] + w * self.fc_mean[j + 1]
                source[fc] = FORECAST
        known = inside & np.isfinite(value)
        return np.where(known, value, mean), np.where(known, source, NONE)


class PM25TimeService:
    """Builds the PM25Field from the grid, the forecast and the cycle files; rebuilt when
    one of them changes."""

    def __init__(self, grid, heatmap, data_dir: Path):
        self.grid = grid
        self.heatmap = heatmap
        self.data_dir = Path(data_dir)
        self._lock = threading.Lock()
        self._key = None
        self._field: PM25Field | None = None

    def _stamp(self, name: str):
        f = self.data_dir / name
        return f.stat().st_mtime_ns if f.exists() else None

    def field(self) -> PM25Field:
        """GridUnavailable without the estimated-PM2.5 grid."""
        _, last = self.grid.date_range()
        key = (
            last,
            self.grid.method(),
            id(self.grid.cells()),
            self._stamp("forecast_stations.parquet"),
            self._stamp("pm25_cycle.parquet"),
        )
        with self._lock:
            if key != self._key:
                self._field = self._build(last)
                self._key = key
            return self._field

    def _stations(self) -> pd.DataFrame:
        f = self.data_dir / "stations.parquet"
        st = pd.read_parquet(f, columns=["station_id", "latitude", "longitude"])
        return st.set_index("station_id")

    def _build(self, day: date) -> PM25Field:
        cells = self.grid.cells()
        n = len(cells.h3)
        lat, lon = np.array([h3.cell_to_latlng(c) for c in cells.h3]).T
        base, _ = hm.day_grid(self.grid.days(day, day), n)
        stations = self._stations()
        cycle, has_cycle = self._cycle(lat, lon, stations, n)
        flat = (base[:, None] * cycle.reshape(n, -1)).reshape(n, 12, 24)
        cycle_mean = np.nanmean(flat, axis=0)
        fc_t, fc_ratio, issued = self._forecast(day, lat, lon, stations)
        fc_mean = (
            np.nanmean(base[None] * fc_ratio, axis=1) if len(fc_t) else np.empty(0)
        )
        return PM25Field(
            h3_index={c: i for i, c in enumerate(cells.h3)},
            res=cells.h3_resolution,
            base=base,
            base_day=day,
            cycle=cycle,
            cycle_mean=cycle_mean,
            has_cycle=has_cycle,
            fc_t=fc_t,
            fc_ratio=fc_ratio,
            fc_mean=fc_mean,
            issued=issued,
        )

    def _cycle(self, lat, lon, stations, n) -> tuple[np.ndarray, bool]:
        """(n, 12, 24) hour factors from the station profiles; all 1 without the file."""
        f = self.data_dir / "pm25_cycle.parquet"
        if not f.exists():
            return np.ones((n, 12, 24), dtype=np.float32), False
        prof = pd.read_parquet(f)
        prof = prof[prof["station_id"].isin(stations.index)]
        if prof.empty:
            return np.ones((n, 12, 24), dtype=np.float32), False
        table = prof.pivot_table(
            index="station_id", columns=["month", "hour_ist"], values="factor"
        ).reindex(columns=pd.MultiIndex.from_product([range(1, 13), range(24)]))
        table = table.dropna()
        st = stations.loc[table.index]
        w = idw_weights(lat, lon, st["latitude"], st["longitude"])
        cyc = (w @ table.to_numpy()).reshape(n, 12, 24)
        cyc /= cyc.mean(axis=2, keepdims=True)  # keep the daily level
        return cyc.astype(np.float32), True

    def _forecast(self, day, lat, lon, stations):
        """Forecast valid times (middle of each hour, epoch s) and ratio fields."""
        empty = (np.empty(0), np.empty((0, len(lat))), None)
        f = self.data_dir / "forecast_stations.parquet"
        if not f.exists():
            return empty
        fc = pd.read_parquet(f)
        if fc.empty:
            return empty
        issued = fc["issued_utc"].max()
        fc = fc[fc["issued_utc"] == issued]
        means = self.heatmap.station_day_means(day)
        now = fc.drop_duplicates("station_id").assign(
            horizon_h=0, valid_utc=issued, pm25_forecast=lambda d: d["pm25_now"]
        )
        rows = pd.concat([now, fc], ignore_index=True)
        rows = rows.join(means.rename("mean"), on="station_id", how="inner")
        rows = rows[
            (rows["mean"] > 0)
            & rows["pm25_forecast"].notna()
            & rows["station_id"].isin(stations.index)
        ]
        times, fields = [], []
        for h, g in rows.groupby("horizon_h"):
            if g.empty:
                continue
            st = stations.loc[g["station_id"]]
            ratio = np.clip((g["pm25_forecast"] / g["mean"]).to_numpy(), *hm.RATIO_CLIP)
            w = idw_weights(lat, lon, st["latitude"], st["longitude"])
            times.append(g["valid_utc"].iat[0].timestamp() + 1800)
            fields.append(w @ ratio)
        if len(times) < 2:
            return empty
        order = np.argsort(times)
        return (
            np.asarray(times)[order],
            np.asarray(fields)[order],
            issued.to_pydatetime(),
        )
