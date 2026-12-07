"""Estimated PM2.5 between stations (website preview): the daily IDW grid written by
pipeline/grid_pm25.py, read straight from its Parquet files.

The cells (H3 ids and outlines) are loaded once and again when the file changes; the
daily values are read per request for the few days asked for (DuckDB skips the rest).
Without the files the endpoints answer 503, and the rest of the API works as before.
"""

import json
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import h3
import pandas as pd

from backend.models.schemas import GridCells, GridDay, GridDays
from pipeline.aqi import CATEGORIES
from pipeline.grid_pm25 import CELLS_FILE, DAILY_FILE, META_FILE, MIN_STATIONS, POWER

IST = ZoneInfo("Asia/Kolkata")
FAR_KM = (
    50  # cells farther than this from the nearest reporting station are drawn faint
)
METHODS = {
    "idw": (
        f"Inverse distance weighting (power {POWER}) of the stations' daily mean PM2.5 "
        f"(IST days, >= 16 valid hours), on days with >= {MIN_STATIONS} stations; "
        "H3 resolution 6 cells. A preview: uncertain far from stations."
    ),
}


class GridUnavailable(RuntimeError):
    pass


class GridRepository:
    def __init__(self, data_dir: Path):
        self._cells_path = data_dir / CELLS_FILE
        self._daily_path = data_dir / DAILY_FILE
        self._lock = threading.Lock()
        self._stamp = None
        self._cells: GridCells | None = None
        self._range: tuple[date, date] | None = None

    def _refresh(self) -> None:
        if not (self._cells_path.exists() and self._daily_path.exists()):
            raise GridUnavailable("grid not computed: run pipeline.grid_pm25")
        stamp = (
            self._cells_path.stat().st_mtime_ns,
            self._daily_path.stat().st_mtime_ns,
        )
        if stamp == self._stamp:
            return
        with self._lock:
            cells = pd.read_parquet(self._cells_path).sort_values("cell")
            boundary = [
                [[round(lon, 4), round(lat, 4)] for lat, lon in h3.cell_to_boundary(c)]
                for c in cells["h3"]
            ]
            first, last = duckdb.sql(
                f"SELECT min(day), max(day) FROM read_parquet('{self._daily_path}')"
            ).fetchone()
            self._cells = GridCells(
                h3_resolution=h3.get_resolution(cells["h3"].iat[0]),
                h3=cells["h3"].tolist(),
                boundary=boundary,
            )
            self._range = (first.date(), last.date())
            self._stamp = stamp

    def _meta(self) -> dict:
        meta = self._daily_path.parent / META_FILE
        if not meta.exists():
            return {}
        stamp = meta.stat().st_mtime_ns
        if getattr(self, "_meta_stamp", None) != stamp:
            self._meta_cache, self._meta_stamp = json.loads(meta.read_text()), stamp
        return self._meta_cache

    def method(self) -> str:
        """Which method made the layer (grid_pm25_meta.json; IDW for older files)."""
        return METHODS.get(self._meta().get("method", "idw"), METHODS["idw"])

    def satellite_day(self, day: date) -> date | None:
        """When the estimate of `day` used satellite data: the newest satellite day it drew on."""
        used = self._meta().get("satellite_days", {}).get(str(day))
        return date.fromisoformat(used) if used else None

    def weather_forecast(self, day: date) -> bool:
        """True when the estimate of `day` used archived forecast weather (ERA5 not out yet)."""
        return str(day) in self._meta().get("forecast_weather_days", [])

    def cells(self) -> GridCells:
        self._refresh()
        return self._cells

    def date_range(self) -> tuple[date, date]:
        self._refresh()
        return self._range

    def days(self, first: date, last: date) -> pd.DataFrame:
        self._refresh()
        con = duckdb.connect()
        return con.execute(
            f"""
            SELECT day, cell, pm25, nearest_km, category, n_stations
            FROM read_parquet('{self._daily_path}')
            WHERE day BETWEEN ? AND ? ORDER BY day, cell
            """,
            [first, last],
        ).df()


def ist_date(t: datetime) -> date:
    t = t.replace(tzinfo=UTC) if t.tzinfo is None else t
    return t.astimezone(IST).date()


def grid_days(repo: GridRepository, end: datetime | None, days: int) -> GridDays:
    """The daily grids of the IST days overlapping the `days` x 24 hours up to `end`
    (default: the newest day with a grid)."""
    first_day, last_day = repo.date_range()
    if end is None:
        last = last_day
        first = last - timedelta(days=days - 1)
    else:
        last = ist_date(end)
        first = ist_date(end - timedelta(hours=days * 24 - 1))
    df = repo.days(first, last)
    out = []
    for day, g in df.groupby("day", sort=True):
        out.append(
            GridDay(
                date=day.date(),
                n_stations=int(g["n_stations"].iat[0]),
                pm25=g["pm25"].round(1).tolist(),
                category=g["category"].astype(int).tolist(),
                far=(g["nearest_km"] > FAR_KM).tolist(),
            )
        )
    return GridDays(
        method=repo.method(),
        far_km=FAR_KM,
        min_stations=MIN_STATIONS,
        categories=CATEGORIES,
        first_date=first_day,
        last_date=last_day,
        days=out,
    )
