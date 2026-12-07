"""Quality checks of the station weather, per station and year (no data is changed here).

The weather (temperature, RH, wind, pressure, rain, solar radiation) comes with the
pollutant readings. It is kept, but not for model use: docs/weather_qa.md.

Reads data/processed/readings.parquet and hourly.parquet (pipeline.clean_history).
The checks run twice:
- on the raw readings as delivered (`flags`): what the stations sent;
- after cleaning (`flags_after`): readings in range, unit-fixed (pressure in hPa converted)
  and in an hour that is still valid (not marked by the weather faults of clean_openaq).
Writes data/reports/:
- weather_qa.csv: per station, year and parameter: coverage, % kept after cleaning, raw
  median, 1st/99th percentile, the checks below, `flags` and `flags_after` (plain text,
  empty = nothing found).
- weather_faults.csv: runs of days whose raw daily median is impossible (FAULT_DAY).

Checks:
- out of range (clean_openaq.VALID_RANGE), stuck (>= 6 equal hours in a row; not for rain,
  radiation, vertical wind, which are often 0 for hours);
- temperature: median offset from the network median of the same hour, and the change of
  that offset from the year before (a sensor change or swap);
- pressure: share of values above 850 (hPa under the "mmHg" label);
- RH: share above 100 %; rain: yearly total and share above 20 mm per 15 min (a running
  total instead of 15-min rain); wind speed: share of exact zeros; radiation at night.

Run from the project root (after pipeline.clean_history):
    .venv/bin/python -m pipeline.weather_qa
"""

import logging
import sys

import duckdb
import pandas as pd

from pipeline.clean_openaq import PROCESSED_DIR, VALID_RANGE

ROOT = PROCESSED_DIR.parent.parent
RESULTS_DIR = ROOT / "data" / "reports"  # check reports (not committed)
WEATHER = [
    "temperature", "relativehumidity", "wind_speed", "wind_direction", "pressure",
    "rainfall", "solar_radiation", "vertical_wind_speed",
]  # fmt: skip
NO_STUCK_CHECK = {"rainfall", "solar_radiation", "vertical_wind_speed"}
# A day whose median is outside these limits is a fault day (for the fault list).
FAULT_DAY = {
    "temperature": (5, 45),
    "relativehumidity": (15, 100),
    "wind_speed": (0, 10),
}
STUCK_HOURS = 6

log = logging.getLogger("weather_qa")


def setup_logging() -> None:
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(fmt)
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def load(con: duckdb.DuckDBPyConnection, readings, hourly) -> None:
    """Tables raw_r (as delivered) and clean_r (kept after cleaning): 15-min readings with
    IST times, columns station_id, parameter, ist, v, in_range."""
    params = ", ".join(f"'{p}'" for p in WEATHER)
    raw_range = " ".join(
        f"WHEN '{p}' THEN r.raw_value BETWEEN {lo} AND {hi}"
        for p, (lo, hi) in VALID_RANGE.items()
        if p in WEATHER
    )
    con.execute("SET TimeZone = 'UTC'")
    con.execute(f"""
        CREATE TABLE r AS
        SELECT r.station_id, r.parameter, r.reading_utc + INTERVAL 330 MINUTE AS ist,
               r.raw_value, r.value, CASE r.parameter {raw_range} END AS raw_in_range,
               r.in_range AND coalesce(h.valid, false) AS kept
        FROM read_parquet('{readings}') r
        LEFT JOIN (
            SELECT station_id, parameter, timezone('UTC', time_utc) AS hour_utc, valid
            FROM read_parquet('{hourly}') WHERE parameter IN ({params})
        ) h ON h.station_id = r.station_id AND h.parameter = r.parameter
           AND h.hour_utc = date_trunc('hour', r.reading_utc + INTERVAL 330 MINUTE)
                            - INTERVAL 330 MINUTE
        WHERE r.parameter IN ({params})
    """)
    con.execute("""
        CREATE TABLE raw_r AS
        SELECT station_id, parameter, ist, raw_value AS v, raw_in_range AS in_range FROM r;
        CREATE TABLE clean_r AS
        SELECT station_id, parameter, ist, value AS v, true AS in_range FROM r WHERE kept;
    """)


def yearly(con: duckdb.DuckDBPyConnection, table: str) -> pd.DataFrame:
    """The checks per station, year and parameter on `table` (raw_r or clean_r)."""
    con.execute(f"""
        CREATE OR REPLACE TABLE h AS
        SELECT station_id, parameter, date_trunc('hour', ist) AS hr, avg(v) AS v
        FROM {table} WHERE in_range GROUP BY ALL
    """)
    base = con.sql(f"""
        SELECT station_id, year(ist) AS year, parameter, count(*) AS n_readings,
               100 * avg((NOT in_range)::INT) AS pct_out_of_range,
               median(v) FILTER (WHERE in_range) AS median,
               quantile_cont(v, 0.01) FILTER (WHERE in_range) AS p1,
               quantile_cont(v, 0.99) FILTER (WHERE in_range) AS p99,
               100 * avg((v > 850)::INT) FILTER (WHERE parameter = 'pressure') AS pct_hpa,
               100 * avg((v > 100)::INT) FILTER (WHERE parameter = 'relativehumidity')
                   AS pct_rh_over_100,
               sum(v) FILTER (WHERE parameter = 'rainfall' AND in_range) AS rain_total_mm,
               100 * avg((v > 20)::INT) FILTER (WHERE parameter = 'rainfall') AS pct_rain_over_20,
               100 * avg((v = 0)::INT) FILTER (WHERE parameter = 'wind_speed') AS pct_ws_zero,
               100 * avg((v > 20)::INT) FILTER (
                   WHERE parameter = 'solar_radiation'
                     AND (hour(ist) >= 21 OR hour(ist) < 4)) AS pct_sr_night
        FROM {table} GROUP BY ALL
    """).df()
    stuck = con.sql(f"""
        WITH s AS (
            SELECT *, v IS DISTINCT FROM lag(v) OVER w
                      OR hr - lag(hr) OVER w <> INTERVAL 1 HOUR AS brk
            FROM h WINDOW w AS (PARTITION BY station_id, parameter ORDER BY hr)
        ), runs AS (
            SELECT *, sum(brk::INT) OVER (PARTITION BY station_id, parameter ORDER BY hr) AS run
            FROM s
        ), lens AS (
            SELECT *, count(*) OVER (PARTITION BY station_id, parameter, run) AS run_len FROM runs
        )
        SELECT station_id, year(hr) AS year, parameter,
               100 * avg((run_len >= {STUCK_HOURS})::INT) AS pct_stuck
        FROM lens GROUP BY ALL
    """).df()
    offset = con.sql("""
        WITH net AS (
            SELECT hr, median(v) AS net FROM h WHERE parameter = 'temperature'
            GROUP BY hr HAVING count(*) >= 5
        )
        SELECT station_id, year(hr) AS year, 'temperature' AS parameter,
               median(v - net) AS temp_offset
        FROM h JOIN net USING (hr) WHERE parameter = 'temperature' GROUP BY ALL
    """).df()
    out = base.merge(stuck, on=["station_id", "year", "parameter"], how="left").merge(
        offset, on=["station_id", "year", "parameter"], how="left"
    )
    out = out.sort_values(["station_id", "parameter", "year"]).reset_index(drop=True)
    out.loc[out["parameter"].isin(NO_STUCK_CHECK), "pct_stuck"] = None
    prev = out.groupby(["station_id", "parameter"])["temp_offset"].shift()
    out["temp_offset_change"] = out["temp_offset"] - prev
    out["flags"] = out.apply(flags, axis=1)
    return out.round(2)


def flags(r: pd.Series) -> str:
    f = []
    if r.pct_out_of_range > 2:
        f.append(f"out of range {r.pct_out_of_range:.0f} %")
    if pd.notna(r.pct_stuck) and r.pct_stuck > 20:
        f.append(f"stuck {r.pct_stuck:.0f} %")
    if r.parameter == "pressure" and r.pct_hpa > 1:
        f.append(f"hPa values under mmHg label {r.pct_hpa:.0f} %")
    if r.parameter == "relativehumidity" and r.pct_rh_over_100 > 0.5:
        f.append(f"RH > 100 % in {r.pct_rh_over_100:.1f} %")
    if r.parameter == "rainfall" and (
        r.rain_total_mm > 3000 or r.pct_rain_over_20 > 0.5
    ):
        f.append(f"running total? {r.rain_total_mm:,.0f} mm/yr")
    if r.parameter == "wind_speed":
        if r.pct_ws_zero > 50:
            f.append(f"zero {r.pct_ws_zero:.0f} %")
        if r.p99 > 15:
            f.append(f"99th percentile {r.p99:.0f} m/s")
    if r.parameter == "solar_radiation" and r.pct_sr_night > 5:
        f.append(f"radiation at night {r.pct_sr_night:.0f} %")
    if r.parameter == "temperature":
        if pd.notna(r.temp_offset) and abs(r.temp_offset) > 3:
            f.append(f"offset {r.temp_offset:+.1f} °C vs network")
        if pd.notna(r.temp_offset_change) and abs(r.temp_offset_change) > 3:
            f.append(f"offset changed {r.temp_offset_change:+.1f} °C")
    return "; ".join(f)


def fault_days(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Runs of consecutive days whose daily median is impossible."""
    limits = pd.DataFrame(
        [(p, lo, hi) for p, (lo, hi) in FAULT_DAY.items()],
        columns=["parameter", "lo", "hi"],
    )
    con.register("limits_df", limits)
    d = con.sql("""
        SELECT station_id, parameter, CAST(ist AS DATE) AS day, median(v) AS med
        FROM raw_r JOIN limits_df USING (parameter) GROUP BY ALL
        HAVING median(v) NOT BETWEEN any_value(lo) AND any_value(hi)
        ORDER BY station_id, parameter, day
    """).df()
    if d.empty:
        return d
    gap = d.groupby(["station_id", "parameter"])["day"].diff() != pd.Timedelta(days=1)
    d["run"] = gap.cumsum()
    return (
        d.groupby(["station_id", "parameter", "run"])
        .agg(
            first_day=("day", "min"),
            last_day=("day", "max"),
            days=("day", "size"),
            median=("med", "median"),
        )
        .reset_index()
        .drop(columns="run")
        .assign(median=lambda x: x["median"].round(1))
    )


def main(
    readings=PROCESSED_DIR / "readings.parquet",
    hourly=PROCESSED_DIR / "hourly.parquet",
    out_dir=RESULTS_DIR,
) -> pd.DataFrame:
    con = duckdb.connect()
    load(con, readings, hourly)
    qa = yearly(con, "raw_r")
    after = yearly(con, "clean_r")
    kept = con.sql("""
        SELECT station_id, year(ist) AS year, parameter,
               round(100 * avg(kept::INT), 1) AS pct_kept
        FROM r GROUP BY ALL
    """).df()
    qa = qa.merge(kept, on=["station_id", "year", "parameter"], how="left").merge(
        after[["station_id", "year", "parameter", "flags"]].rename(
            columns={"flags": "flags_after"}
        ),
        on=["station_id", "year", "parameter"],
        how="left",
    )
    qa["flags_after"] = qa["flags_after"].fillna("nothing kept")
    faults = fault_days(con)
    out_dir.mkdir(parents=True, exist_ok=True)
    qa.to_csv(out_dir / "weather_qa.csv", index=False)
    faults.to_csv(out_dir / "weather_faults.csv", index=False)
    flagged = qa[(qa["flags"] != "") | (qa["flags_after"] != "")]
    log.info(
        "%d of %d station-year-parameter rows flagged raw, %d after cleaning:\n%s",
        (qa["flags"] != "").sum(),
        len(qa),
        (qa["flags_after"] != "").sum(),
        flagged[
            ["station_id", "year", "parameter", "pct_kept", "flags", "flags_after"]
        ].to_string(index=False),
    )
    log.info("fault-day runs (>= 3 days):\n%s", faults[faults["days"] >= 3].to_string())
    return qa


if __name__ == "__main__":
    setup_logging()
    main()
