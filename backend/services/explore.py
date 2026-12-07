"""Data explorer (website "Data Explorer" page): PM2.5 trends, data completeness and the
results of the cleaning checks, all from the merged hourly table (hourly.parquet).

- Daily means: per station and IST day, the mean of the valid hourly PM2.5, kept when at
  least MIN_HOURS hours are valid (as for the daily grid). Built once and again when the
  file changes (~2 s).
- Trends: daily, weekly or monthly means of those, for all AP (mean of the stations
  reporting that day), per city (mean of its stations) or per station.
- Completeness: share of the 24 hours of each IST day with a valid PM2.5, per station.
- Outliers: how many hours of a pollutant each cleaning check flagged, per station
  (pipeline/clean_openaq.py; flagged rows are kept, see docs/data_pipeline.md).
"""

import threading
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from backend.models.schemas import (
    Completeness,
    CompletenessStation,
    Outliers,
    OutlierStation,
    Trend,
    TrendSeries,
)
from pipeline.clean_openaq import FLAGS, INVALID_FLAGS, STUCK_HOURS

MIN_HOURS = 16
MAX_COMPLETENESS_DAYS = 400
FREQ = {"day": None, "week": "W-SUN", "month": "MS"}
FLAG_TEXT = {
    "ok": "Passed every check",
    "out_of_range": "Outside the physically possible range for the pollutant",
    "unit_unknown": "Unit could not be determined",
    "suspect_period": "In a known faulty period of the instrument",
    "weather_fault": "Weather sensor fault (weather only)",
    "stuck": f"Same value {STUCK_HOURS} or more hours in a row (instrument stuck)",
    "spike": "Far from the values around it (Hampel filter); kept, as it may be real",
    "pm25_gt_pm10": "PM2.5 above PM10 in the same hour; kept",
}


class ExploreUnavailable(RuntimeError):
    pass


class ExploreService:
    def __init__(self, data_dir: Path):
        self._hourly = data_dir / "hourly.parquet"
        self._stations = data_dir / "stations.parquet"
        self._lock = threading.Lock()
        self._stamp = None
        self._daily: pd.DataFrame | None = None  # station_id, day, pm25, hours
        self._meta: pd.DataFrame | None = None

    def _load(self) -> tuple[pd.DataFrame, pd.DataFrame]:
        if not (self._hourly.exists() and self._stations.exists()):
            raise ExploreUnavailable("no hourly data yet")
        stamp = (self._hourly.stat().st_mtime_ns, self._stations.stat().st_mtime_ns)
        with self._lock:
            if stamp != self._stamp:
                pm = duckdb.execute(
                    f"""SELECT station_id, time_utc, value FROM read_parquet('{self._hourly}')
                        WHERE parameter = 'pm25' AND valid"""
                ).df()
                pm["day"] = (
                    pm["time_utc"]
                    .dt.tz_convert("Asia/Kolkata")
                    .dt.tz_localize(None)
                    .dt.normalize()
                )
                self._daily = (
                    pm.groupby(["station_id", "day"])["value"]
                    .agg(pm25="mean", hours="size")
                    .reset_index()
                )
                meta = pd.read_parquet(self._stations)
                meta["first_day"] = (
                    pd.to_datetime(meta["first_hour_utc"], utc=True)
                    .dt.tz_convert("Asia/Kolkata")
                    .dt.tz_localize(None)
                    .dt.normalize()
                )
                self._meta = meta.set_index("station_id")
                self._stamp = stamp
            return self._daily, self._meta

    def trend(self, by: str, freq: str) -> Trend:
        daily, meta = self._load()
        d = daily[daily["hours"] >= MIN_HOURS]
        if by == "all":
            n = d.groupby("day")["station_id"].nunique()
            wide = d.groupby("day")["pm25"].mean().where(n >= 3).to_frame("all")
            names = {"all": "All AP stations"}
        else:
            d = d.assign(
                key=d["station_id"].map(meta["city"])
                if by == "city"
                else d["station_id"]
            )
            wide = d.groupby(["day", "key"])["pm25"].mean().unstack("key")
            if by == "city":
                names = {k: k for k in wide.columns}
            else:
                names = {
                    k: f"{meta.loc[k, 'city']} · {meta.loc[k, 'station']}"
                    for k in wide.columns
                }
        wide = wide.asfreq("D")
        if FREQ[freq]:
            wide = wide.resample(FREQ[freq]).mean()
        # Trim the empty ends only: inside, empty periods stay as gaps in the lines.
        filled = wide.notna().any(axis=1)
        if filled.any():
            wide = wide.loc[filled.idxmax() : filled[::-1].idxmax()]
        return Trend(
            by=by,
            freq=freq,
            min_hours=MIN_HOURS,
            labels=[t.date() for t in wide.index],
            series=[
                TrendSeries(
                    key=str(k),
                    name=names[k],
                    values=[
                        None if np.isnan(v) else round(float(v), 1) for v in wide[k]
                    ],
                )
                for k in sorted(wide.columns, key=lambda k: names[k])
            ],
        )

    def completeness(self, start: date | None, end: date | None) -> Completeness:
        daily, meta = self._load()
        last = daily["day"].max()
        end_ts = pd.Timestamp(end) if end else last
        start_ts = pd.Timestamp(start) if start else end_ts - pd.Timedelta(days=364)
        if (end_ts - start_ts).days + 1 > MAX_COMPLETENESS_DAYS or end_ts < start_ts:
            raise ValueError(f"at most {MAX_COMPLETENESS_DAYS} days, start before end")
        days = pd.date_range(start_ts, end_ts, freq="D")
        hours = (
            daily[daily["day"].between(start_ts, end_ts)]
            .pivot(index="day", columns="station_id", values="hours")
            .reindex(days)
        )
        stations = []
        for sid, m in meta.sort_values(["city", "station"]).iterrows():
            col = hours[sid] if sid in hours.columns else pd.Series(np.nan, index=days)
            installed = days >= m["first_day"]
            pct = (100 * col.fillna(0) / 24).round(0).where(installed)
            since_first = int(installed.sum())
            total = daily.loc[daily["station_id"] == sid, "hours"]
            all_days = (
                max((last - m["first_day"]).days + 1, 1)
                if pd.notna(m["first_day"])
                else 1
            )
            stations.append(
                CompletenessStation(
                    id=int(sid),
                    city=m["city"],
                    station=m["station"],
                    first_day=m["first_day"].date()
                    if pd.notna(m["first_day"])
                    else None,
                    pct_period=round(float(pct.mean()), 1) if since_first else None,
                    pct_since_start=round(
                        float(100 * total.sum() / (24 * all_days)), 1
                    ),
                    daily=[None if np.isnan(v) else int(v) for v in pct],
                )
            )
        return Completeness(
            start=start_ts.date(), end=end_ts.date(), days=len(days), stations=stations
        )

    def outliers(self, parameter: str) -> Outliers:
        _, meta = self._load()
        counts = duckdb.execute(
            f"""SELECT station_id, flag, count(*) AS n FROM read_parquet('{self._hourly}')
                WHERE parameter = ? GROUP BY ALL""",
            [parameter],
        ).df()
        if counts.empty:
            raise LookupError(f"no hours of {parameter}")
        wide = counts.pivot(index="station_id", columns="flag", values="n").fillna(0)
        flags = [f for f in FLAGS if f in wide.columns]
        return Outliers(
            parameter=parameter,
            flags=flags,
            invalid=[f for f in flags if f in INVALID_FLAGS],
            descriptions={f: FLAG_TEXT.get(f, f) for f in flags},
            stations=[
                OutlierStation(
                    id=int(sid),
                    city=meta.loc[sid, "city"],
                    station=meta.loc[sid, "station"],
                    hours=int(row.sum()),
                    counts={f: int(row[f]) for f in flags},
                )
                for sid, row in wide.iterrows()
                if sid in meta.index
            ],
        )
