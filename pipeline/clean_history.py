"""Clean the station history from both sources into the main hourly table.

Sources: the OpenAQ archive (data/raw/openaq/history/) and the CPCB portal files, already
turned into raw readings by pipeline.cpcb_manual (data/processed/cpcb/readings.parquet).

Merge rules, at the 15-min reading level (decided 10 Oct 2026; evidence and numbers in
docs/cpcb_downloads.md):
1. OpenAQ readings in its two "15 min late" periods are moved back 15 min (OPENAQ_LATE).
2. One reading per station, parameter and stamp. CPCB wins, except from 1 Jan to 15 May
   2026 (OPENAQ_WINS), when CPCB's export cut every value to a whole number.
3. A source's known problem (a SuspectPeriod with that source in clean_openaq) drops its
   readings from hours the other source also covers. Hours left with only those readings
   are flagged suspect_period: OpenAQ's first month (2018) and the truncation-damaged CPCB
   parameters (CO, wind speed, rain, BTX...) in 2026.
4. CPCB site 5666 is Vaikuntapuram from its start (Nov 2022), not the old Tirumala station
   (checked 10 Oct, merged 11 Oct 2026). HELD_BACK can leave a site's early data out.
Then the usual cleaning (clean_openaq: unit rules per source, range check, IST-hour means,
flags, weather faults). Every reading and hour carries `source`: cpcb, openaq, or mixed
(hours only).

Output in data/processed/: readings.parquet (merged 15-min readings), hourly.parquet,
stations.parquet, clean_report.csv, merge_report.csv (what each rule did, per station),
weather_fault_days.csv (station-days of rain or radiation marked invalid, with the rule).

Run from the project root (after pipeline.cpcb_manual):
    .venv/bin/python -m pipeline.clean_history
"""

import logging
import sys
from pathlib import Path

import duckdb
import pandas as pd

from pipeline.clean_openaq import (
    HISTORY_GLOB,
    PROCESSED_DIR,
    STATIONS_CSV,
    SUSPECT_PERIODS,
    add_flags,
    build_stations,
    clean_report,
    hourly_means,
    load_readings,
    log_summary,
    prepare_readings,
    weather_fault_days,
)

CPCB_READINGS = PROCESSED_DIR / "cpcb" / "readings.parquet"
LOG_FILE = PROCESSED_DIR.parent / "logs" / "clean_history.log"

# IST stamps [start, end) where OpenAQ is one 15-min slot late against CPCB.
OPENAQ_LATE = [
    ("2022-02-07 00:00", "2022-11-01 00:00"),  # all OpenAQ data 25 Mar - 31 Oct 2022
    ("2026-06-23 16:45", "2026-08-27 08:15"),
]
# IST [start, end) where OpenAQ wins over CPCB (CPCB values cut to whole numbers). Same
# window as the source="cpcb" suspect period in clean_openaq.
OPENAQ_WINS = ("2026-01-01 00:00", "2026-05-16 00:00")
# (CPCB site, IST end): that site's readings before `end` are left out. Empty since 11 Oct
# 2026, when site 5666's 2022-24 data was merged into Vaikuntapuram (docs/cpcb_downloads.md).
HELD_BACK: list[tuple[int, str]] = []

log = logging.getLogger("clean_history")


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for name in ("clean_history", "clean_openaq"):
        lg = logging.getLogger(name)
        for handler in (
            logging.FileHandler(LOG_FILE),
            logging.StreamHandler(sys.stdout),
        ):
            handler.setFormatter(fmt)
            lg.addHandler(handler)
        lg.setLevel(logging.INFO)


def utc(ist: str) -> str:
    """SQL expression: an IST wall-clock time as a naive UTC timestamp."""
    return f"(TIMESTAMP '{ist}' - INTERVAL 330 MINUTE)"


def load_sources(pattern: str, cpcb_readings: Path) -> duckdb.DuckDBPyConnection:
    """Connection with tables r_openaq and r_cpcb (prepared readings, units fixed)."""
    con = load_readings(pattern)
    con.execute("ALTER TABLE readings RENAME TO r_openaq; DROP TABLE raw")
    held = " OR ".join(
        f"(cpcb_site_id = {site} AND reading_utc < {utc(end)})"
        for site, end in HELD_BACK
    )
    con.execute(f"""
        CREATE TABLE raw AS
        SELECT location_id, sensor_id, parameter, raw_unit, raw_value, reading_utc
        FROM read_parquet('{cpcb_readings}') WHERE NOT ({held or "false"})
    """)
    n_held = con.sql(
        f"SELECT count(*) FROM read_parquet('{cpcb_readings}') WHERE {held or 'false'}"
    ).fetchone()[0]
    log.info("CPCB: %d readings held back (%s)", n_held, HELD_BACK)
    prepare_readings(con, source="cpcb")
    con.execute("ALTER TABLE readings RENAME TO r_cpcb; DROP TABLE raw")
    return con


def merge(con: duckdb.DuckDBPyConnection) -> None:
    """r_openaq + r_cpcb -> table `readings` (merged) and `decisions` (for the report)."""
    late = " OR ".join(
        f"(reading_utc >= {utc(a)} AND reading_utc < {utc(b)})" for a, b in OPENAQ_LATE
    )
    # 1. OpenAQ late periods: back 15 min. A moved reading landing on a stamp OpenAQ already
    #    has (only at a period's first slot) gives way to the one that wasn't moved.
    con.execute(f"""
        CREATE OR REPLACE TABLE o AS
        WITH s AS (
            SELECT * EXCLUDE (reading_utc),
                   ({late}) AS shifted,
                   CASE WHEN {late} THEN reading_utc - INTERVAL 15 MINUTE
                        ELSE reading_utc END AS reading_utc
            FROM r_openaq
        )
        SELECT * FROM s
        QUALIFY row_number() OVER (
            PARTITION BY station_id, parameter, reading_utc ORDER BY shifted
        ) = 1
    """)
    # 2. One reading per station, parameter and stamp.
    a, b = OPENAQ_WINS
    con.execute(f"""
        CREATE OR REPLACE TABLE picked AS
        WITH u AS (
            SELECT * FROM o
            UNION ALL BY NAME
            SELECT *, false AS shifted FROM r_cpcb
        )
        SELECT *, count(*) OVER k AS n_sources FROM u
        WINDOW k AS (PARTITION BY station_id, parameter, reading_utc)
        QUALIFY row_number() OVER (
            PARTITION BY station_id, parameter, reading_utc
            ORDER BY source = CASE WHEN reading_utc >= {utc(a)} AND reading_utc < {utc(b)}
                                   THEN 'openaq' ELSE 'cpcb' END DESC
        ) = 1
    """)
    # 3. Source problems: drop the problem readings where the other source covers the hour.
    periods = pd.DataFrame(
        [
            (
                p.source,
                pd.Timestamp(p.start_utc),
                pd.Timestamp(p.end_utc),
                p.station_id,
                x,
            )
            for p in SUSPECT_PERIODS
            if p.source is not None
            for x in p.parameters
        ],
        columns=["source", "start_utc", "end_utc", "station_id", "parameter"],
    )
    con.register("periods_df", periods)
    con.execute("""
        CREATE OR REPLACE TABLE decisions AS
        WITH m AS (
            SELECT *, date_trunc('hour', reading_utc + INTERVAL 330 MINUTE)
                          - INTERVAL 330 MINUTE AS hour_utc
            FROM picked
        ), f AS (
            SELECT m.*, EXISTS (
                SELECT 1 FROM periods_df q
                WHERE q.source = m.source AND q.parameter = m.parameter
                  AND m.hour_utc >= q.start_utc AND m.hour_utc < q.end_utc
                  AND (q.station_id IS NULL OR q.station_id = m.station_id)
            ) AS problem
            FROM m
        )
        SELECT *, problem AND bool_or(NOT problem) OVER (
            PARTITION BY station_id, parameter, hour_utc) AS dropped
        FROM f
    """)
    con.execute("""
        CREATE OR REPLACE TABLE readings AS
        SELECT * EXCLUDE (hour_utc, problem, dropped, n_sources) FROM decisions
        WHERE NOT dropped
    """)


def merge_report(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Per station: readings by source and by what the rules did."""
    a, b = OPENAQ_WINS
    return con.sql(f"""
        SELECT station_id,
               count(*) FILTER (WHERE NOT dropped) AS readings,
               count(*) FILTER (WHERE source = 'cpcb' AND n_sources = 1) AS cpcb_only,
               count(*) FILTER (WHERE source = 'openaq' AND n_sources = 1) AS openaq_only,
               count(*) FILTER (WHERE n_sources = 2 AND source = 'cpcb') AS both_cpcb_kept,
               count(*) FILTER (WHERE n_sources = 2 AND source = 'openaq') AS both_openaq_kept,
               count(*) FILTER (WHERE shifted AND source = 'openaq') AS openaq_moved_back,
               count(*) FILTER (WHERE dropped) AS problem_dropped,
               count(*) FILTER (WHERE problem AND NOT dropped) AS problem_kept_flagged,
               count(*) FILTER (WHERE source = 'cpcb' AND n_sources = 1
                   AND reading_utc >= {utc(a)} AND reading_utc < {utc(b)}) AS cpcb_only_in_2026_window
        FROM decisions GROUP BY station_id ORDER BY station_id
    """).df()


def main(
    pattern: Path = HISTORY_GLOB,
    cpcb_readings: Path = CPCB_READINGS,
    stations_csv: Path = STATIONS_CSV,
    out_dir: Path = PROCESSED_DIR,
) -> pd.DataFrame:
    con = load_sources(str(pattern), cpcb_readings)
    merge(con)
    report = merge_report(con)
    faults = weather_fault_days(con)
    hourly = add_flags(hourly_means(con), faults)
    stations = build_stations(hourly, con, stations_csv)

    out_dir.mkdir(parents=True, exist_ok=True)
    hourly.to_parquet(out_dir / "hourly.parquet", index=False)
    stations.to_parquet(out_dir / "stations.parquet", index=False)
    clean_report(hourly).to_csv(out_dir / "clean_report.csv", index=False)
    report.to_csv(out_dir / "merge_report.csv", index=False)
    faults.to_csv(out_dir / "weather_fault_days.csv", index=False)
    con.execute(f"""
        COPY (SELECT * FROM readings ORDER BY station_id, parameter, reading_utc)
        TO '{out_dir / "readings.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)

    log.info("merge, per station:\n%s", report.to_string())
    log.info("merge totals:\n%s", report.drop(columns="station_id").sum().to_string())
    log.info(
        "weather fault days per station and rule:\n%s",
        faults.groupby(["station_id", "rule"]).size().unstack(fill_value=0).to_string(),
    )
    log.info(
        "hourly.parquet: %d rows, %d stations, %s to %s; hours by source: %s",
        len(hourly),
        hourly["station_id"].nunique(),
        hourly["time_utc"].min(),
        hourly["time_utc"].max(),
        hourly["source"].value_counts().to_dict(),
    )
    log_summary(hourly, stations)
    return hourly


if __name__ == "__main__":
    setup_logging()
    main()
