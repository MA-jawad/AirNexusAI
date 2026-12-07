"""Smooth PM2.5 surface for the map (pipeline/heatmap.py): one day of the grid estimate
kriged onto a 0.025° raster, computed on request (~0.4 s) and kept for the newest
CACHE_DAYS days asked for.

The raster goes out as two base64 byte arrays, row-major from the north-west corner:
pm25 (0 = outside AP, else 1 + PM2.5 in µg/m³ clipped at 250) and far (1 = more than 50 km
from the nearest reporting station). Compact (~30 KB gzipped) and easy to colour in the
browser.
"""

import base64
import threading
from collections import OrderedDict
from datetime import date
from pathlib import Path

import duckdb
import h3
import numpy as np
import pandas as pd

from backend.models.schemas import Heatmap
from backend.services.grid import GridRepository
from pipeline import heatmap as hm

CACHE_DAYS = 32
FORECAST_METHOD = (
    "Forecast preview: the newest day's estimate scaled by each station's XGBoost forecast "
    "(forecast / the station's mean that day), spread by inverse distance, then kriged. "
    "Not a forecast model of its own."
)
METHOD = (
    "Ordinary kriging (spherical variogram, no nugget, 16 nearest cells) of the daily estimate on "
    "H3 cells, onto a 0.025° grid. Same numbers as the cells, drawn smooth."
)


def b64(a: np.ndarray) -> str:
    return base64.b64encode(a.astype(np.uint8).tobytes()).decode()


class HeatmapService:
    def __init__(self, grid: GridRepository, data_dir: Path | None = None):
        self._grid = grid
        self._data_dir = data_dir
        self._lock = threading.Lock()
        self._cache: OrderedDict = OrderedDict()
        self._raster: tuple | None = None  # (cells stamp, cells table, Raster)

    def _cells(self):
        cells_model = self._grid.cells()  # raises GridUnavailable; refreshes on change
        if self._raster is None or self._raster[0] is not cells_model:
            cells = pd.DataFrame({"h3": cells_model.h3}).assign(cell=lambda d: d.index)
            lat_lon = [h3.cell_to_latlng(c) for c in cells["h3"]]
            cells["lat"] = [p[0] for p in lat_lon]
            cells["lon"] = [p[1] for p in lat_lon]
            self._raster = (cells_model, cells, hm.raster_for(cells))
        return self._raster[1], self._raster[2]

    def day(self, day: date | None) -> Heatmap | None:
        cells, r = self._cells()
        first, last = self._grid.date_range()
        day = day or last
        key = (day, self._grid.method(), id(self._raster[0]), last)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        daily = self._grid.days(day, day)
        if daily.empty:
            return None
        pm25, near = hm.day_grid(daily, len(cells))
        out = self._encode(
            cells, r, pm25, near, day, int(daily["n_stations"].iat[0]), first, last
        )
        with self._lock:
            self._cache[key] = out
            while len(self._cache) > CACHE_DAYS:
                self._cache.popitem(last=False)
        return out

    def _encode(
        self, cells, r, pm25, near, day, n_stations, first, last, **extra
    ) -> Heatmap:
        values = hm.krige(cells, pm25, r)
        img = np.zeros(r.width * r.height, dtype=np.uint8)
        img[r.inside] = 1 + np.clip(np.round(values), 0, 250).astype(np.uint8)
        far = np.zeros(r.width * r.height, dtype=np.uint8)
        far[r.inside] = near[r.cell] > hm.FAR_KM
        return Heatmap(
            date=day,
            method=extra.pop("method", METHOD),
            estimate=self._grid.method(),
            satellite_day=self._grid.satellite_day(day),
            weather_forecast=self._grid.weather_forecast(day),
            n_stations=n_stations,
            west=r.west,
            south=r.south,
            east=r.east,
            north=r.north,
            width=r.width,
            height=r.height,
            pm25_min=round(float(values.min()), 1),
            pm25_max=round(float(values.max()), 1),
            pm25=b64(img),
            far=b64(far),
            first_date=first,
            last_date=last,
            **extra,
        )

    def forecast(self, horizon: int) -> Heatmap | None:
        """Forecast preview (pipeline/heatmap.forecast_cells): the newest day's estimate
        scaled by the station forecasts `horizon` h after the newest data. None without
        station forecasts."""
        path = self._data_dir / "forecast_stations.parquet" if self._data_dir else None
        if path is None or not path.exists():
            return None
        fc = pd.read_parquet(path)
        fc = fc[fc["horizon_h"] == horizon]
        if fc.empty:
            return None
        cells, r = self._cells()
        first, last = self._grid.date_range()
        issued = fc["issued_utc"].max()
        base = min(issued.tz_convert("Asia/Kolkata").date(), last)
        key = (
            "forecast",
            horizon,
            issued,
            base,
            self._grid.method(),
            id(self._raster[0]),
        )
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        daily = self._grid.days(base, base)
        if daily.empty:
            base = last
            daily = self._grid.days(base, base)
        means = self.station_day_means(base)
        st = pd.read_parquet(self._data_dir / "stations.parquet").set_index(
            "station_id"
        )
        fc = fc.join(means, on="station_id", how="inner")
        fc = fc[fc["mean"] > 0]
        if fc.empty:
            return None
        sites = pd.DataFrame({
            "lat": st.loc[fc["station_id"], "latitude"].to_numpy(),
            "lon": st.loc[fc["station_id"], "longitude"].to_numpy(),
            "ratio": (fc["pm25_forecast"] / fc["mean"]).to_numpy(),
        })  # fmt: skip
        pm25, near = hm.day_grid(daily, len(cells))
        pm25 = hm.forecast_cells(pm25, cells, sites)
        out = self._encode(
            cells, r, pm25, near, base, len(sites), first, last, kind="forecast",
            horizon_h=horizon, valid_utc=fc["valid_utc"].iat[0].to_pydatetime(),
            method=FORECAST_METHOD,
        )  # fmt: skip
        with self._lock:
            self._cache[key] = out
        return out

    def station_day_means(self, day: date) -> pd.Series:
        """Each station's mean valid PM2.5 over the IST day (at least 8 hours), from the
        history and the live table (live wins for an hour in both)."""
        start = pd.Timestamp(day).tz_localize("Asia/Kolkata").tz_convert("UTC")
        sources = [
            self._data_dir / "hourly.parquet",
            self._data_dir / "live_hourly.parquet",
        ]
        union = " UNION ALL ".join(
            f"""SELECT station_id, time_utc, value, {i} AS prio FROM read_parquet('{f}')
                WHERE parameter = 'pm25' AND valid AND time_utc >= $start AND time_utc < $end"""
            for i, f in enumerate(sources)
            if f.exists()
        )
        # Own connection per call: the module-level default connection is shared between
        # threads, and parallel requests (the 6/12/24 h frames) made `.df()` return None.
        with duckdb.connect() as con:
            df = con.execute(
                f"""SELECT station_id, avg(value) AS mean FROM (
                    SELECT * FROM ({union})
                    QUALIFY row_number() OVER (PARTITION BY station_id, time_utc ORDER BY prio DESC) = 1)
                GROUP BY station_id HAVING count(*) >= 8""",
                {
                    "start": start.to_pydatetime(),
                    "end": (start + pd.Timedelta(days=1)).to_pydatetime(),
                },
            ).df()
        return df.set_index("station_id")["mean"]
