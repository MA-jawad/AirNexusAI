"""Typical daily cycle of PM2.5 per station and month (routing at the time of day you pass).

For every station-day with at least MIN_HOURS valid hourly PM2.5 values (IST clock hours,
history + live tables), each hour's value is divided by that day's mean; the ratios are
averaged per station, month and IST hour. The first level with enough data wins:
- station-month: at least MIN_DAYS such days in that month (all years together);
- station: at least MIN_DAYS_ALL days over all months;
- state: the mean of the station-month profiles of that month (station_id 0).
Each profile is smoothed over neighbouring hours (circular weights 1/4, 1/2, 1/4) and scaled
to a mean of 1, so it only moves PM2.5 within the day, never the daily level.

Measured cycles differ between stations (e.g. Visakhapatnam peaks around midday, most others
after midnight), hence per station. The amplitude is about ±15 % around the daily mean.

Output: data/processed/pm25_cycle.parquet: station_id (0 = statewide), month (1-12),
hour_ist (0-23), factor, days (station-days behind it), level (station-month/station/state).

Run from the project root (seconds; rerun now and then, it changes slowly):
    .venv/bin/python -m pipeline.pm25_cycle
"""

import logging
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from pipeline.clean_openaq import NOT_LATEST_ONLY

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "processed"
OUT = DATA / "pm25_cycle.parquet"
MIN_HOURS = 18  # valid hours for a day to count
MIN_DAYS = 20  # days for a station-month profile
MIN_DAYS_ALL = 60  # days for a station's all-year profile
SMOOTH = (0.25, 0.5, 0.25)

log = logging.getLogger("pm25_cycle")


def day_ratios(sources: list[Path]) -> pd.DataFrame:
    """Mean of hour / day-mean per station, month and IST hour, with the number of days."""
    union = " UNION ALL ".join(
        f"SELECT station_id, time_utc, value, {i} AS prio FROM read_parquet('{f}') "
        f"WHERE parameter = 'pm25' AND valid AND value > 0 AND {NOT_LATEST_ONLY}"
        for i, f in enumerate(sources)
    )
    return duckdb.sql(
        f"""
        WITH h AS (
            SELECT station_id, value, time_utc + INTERVAL 330 MINUTE AS ist
            FROM ({union})
            QUALIFY row_number() OVER (
                PARTITION BY station_id, time_utc ORDER BY prio DESC) = 1
        ), d AS (
            SELECT station_id, CAST(ist AS DATE) AS day, avg(value) AS mean
            FROM h GROUP BY 1, 2 HAVING count(*) >= {MIN_HOURS}
        )
        SELECT h.station_id, month(h.ist) AS month, hour(h.ist) AS hour_ist,
               avg(h.value / d.mean) AS ratio, count(DISTINCT d.day) AS days
        FROM h JOIN d ON h.station_id = d.station_id AND CAST(h.ist AS DATE) = d.day
        GROUP BY 1, 2, 3
        """
    ).df()


def smooth(profile: np.ndarray) -> np.ndarray:
    """Circular smoothing over the hours, then scaled to a mean of 1."""
    a, b, c = SMOOTH
    p = a * np.roll(profile, 1) + b * profile + c * np.roll(profile, -1)
    return p / p.mean()


def profiles(ratios: pd.DataFrame) -> pd.DataFrame:
    """One 24-hour profile per station and month (+ statewide), by the levels above."""
    full = ratios.pivot_table(
        index=["station_id", "month"], columns="hour_ist", values="ratio"
    ).reindex(columns=range(24))
    days = ratios.groupby(["station_id", "month"])["days"].max()
    rows = []
    month_ok = {
        k: smooth(v.to_numpy())
        for k, v in full.iterrows()
        if days[k] >= MIN_DAYS and v.notna().all()
    }
    state = {}
    for m in range(1, 13):
        ps = [p for (s, mm), p in month_ok.items() if mm == m]
        if ps:
            state[m] = smooth(np.mean(ps, axis=0))
    if not state:
        raise SystemExit("no station-month has enough days for a profile")
    for m in range(1, 13):  # a month with no profile at all: the mean of the others
        if m not in state:
            state[m] = smooth(np.mean(list(state.values()), axis=0))
        rows.append(
            (0, m, state[m], sum(days[k] for k in month_ok if k[1] == m), "state")
        )
    for s in sorted(ratios["station_id"].unique()):
        sub = ratios[ratios["station_id"] == s]
        total = sub.groupby("month")["days"].max().sum()
        all_year = None
        if total >= MIN_DAYS_ALL:
            w = sub.groupby("hour_ist").apply(
                lambda g: np.average(g["ratio"], weights=g["days"]),
                include_groups=False,
            )
            if len(w) == 24:
                all_year = smooth(w.sort_index().to_numpy())
        for m in range(1, 13):
            if (s, m) in month_ok:
                rows.append(
                    (s, m, month_ok[(s, m)], int(days[(s, m)]), "station-month")
                )
            elif all_year is not None:
                rows.append((s, m, all_year, int(total), "station"))
            else:
                rows.append((s, m, state[m], 0, "state"))
    return pd.DataFrame(
        [
            {
                "station_id": int(s),
                "month": m,
                "hour_ist": h,
                "factor": float(p[h]),
                "days": int(n),
                "level": level,
            }
            for s, m, p, n, level in rows
            for h in range(24)
        ]
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    sources = [
        f for f in (DATA / "hourly.parquet", DATA / "live_hourly.parquet") if f.exists()
    ]
    if not sources:
        raise SystemExit("no hourly data: run the data pipeline first (README)")
    out = profiles(day_ratios(sources))
    tmp = OUT.with_suffix(".tmp")
    out.to_parquet(tmp, index=False)
    tmp.replace(OUT)
    levels = out[out["station_id"] > 0].groupby("level")["station_id"].size() / 24
    span = out.groupby(["station_id", "month"])["factor"].agg(["min", "max"])
    log.info(
        "%d stations x 12 months; profiles by level: %s; factor range %.2f-%.2f -> %s",
        out["station_id"].nunique() - 1,
        levels.astype(int).to_dict(),
        span["min"].min(),
        span["max"].max(),
        OUT.relative_to(ROOT),
    )


if __name__ == "__main__":
    main()
