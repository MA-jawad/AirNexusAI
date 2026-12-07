"""Cross-check the CPCB portal files against the OpenAQ archive, and what CPCB adds.

Needs the outputs of pipeline.clean_openaq (OpenAQ only, data/processed/openaq/) and
pipeline.cpcb_manual. Reads only. Results in data/reports/ (explained in
docs/cpcb_downloads.md):
- cpcb_vs_openaq.csv: per station, parameter and OpenAQ unit label, the readings in both
  sources and how they agree (same value, OpenAQ one slot late, CPCB truncated, other),
  plus the median ratio OpenAQ / CPCB (the unit factor).
- cpcb_vs_openaq_periods.csv: runs of days with the same kind of agreement, all stations.
- cpcb_coverage.csv: per station and year, hours with valid PM2.5 in OpenAQ, in CPCB, and
  the hours CPCB adds.
- cpcb_site5666_check.csv: fingerprints (weather by month, pollutant levels, daily cycles)
  of Tirumala and of CPCB site 5666 before/after 2025.

Run from the project root:
    .venv/bin/python -m pipeline.cpcb_compare
"""

import logging
import sys

import duckdb
import pandas as pd

from pipeline.clean_openaq import HISTORY_GLOB, OPENAQ_DIR, PROCESSED_DIR, load_readings

ROOT = PROCESSED_DIR.parent.parent
CPCB_DIR = PROCESSED_DIR / "cpcb"
RESULTS_DIR = ROOT / "data" / "reports"  # check reports (not committed)
IST = "Asia/Kolkata"

COMPARED = [
    "pm25", "pm10", "no", "no2", "nox", "so2", "co", "o3",
    "temperature", "relativehumidity", "wind_speed", "wind_direction",
]  # fmt: skip
# Gases and temperature change every 15 min, so they show timestamp shifts; BAM PM values
# stay the same for an hour, so they would look "equal" either way.
SHIFT_PARAMETERS = ["no2", "so2", "o3", "temperature"]
# µg/m³ per ppb at 25 °C, 1 atm (molar mass / 24.45), for the NOx check.
UG_PER_PPB = {"no": 30.006 / 24.45, "no2": 46.006 / 24.45}

log = logging.getLogger("cpcb_compare")


def setup_logging() -> None:
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(fmt)
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def pair_readings(con: duckdb.DuckDBPyConnection, cpcb_readings) -> None:
    """Tables `c` (CPCB readings) and `pair` (readings in both sources, same timestamp).

    `con` holds the OpenAQ table `readings` (clean_openaq.load_readings). In `pair`:
    o_raw / o_value = OpenAQ as delivered / after our unit rules; c_value = CPCB (its header
    units are already ours); c_prev = CPCB's reading 15 min earlier.
    """
    params = ", ".join(f"'{p}'" for p in COMPARED)
    con.execute(f"""
        CREATE OR REPLACE TABLE c AS
        SELECT location_id AS station_id, parameter, reading_utc, raw_value AS value
        FROM read_parquet('{cpcb_readings}') WHERE parameter IN ({params})
    """)
    con.execute(f"""
        CREATE OR REPLACE TABLE pair AS
        SELECT o.station_id, o.parameter, o.reading_utc, o.raw_unit AS o_unit,
               o.raw_value AS o_raw, o.value AS o_value, c.value AS c_value,
               CAST(o.reading_utc + INTERVAL 330 MINUTE AS DATE) AS ist_date,
               abs(o.value - c.value) <= 0.011 + 0.001 * abs(c.value) AS same,
               coalesce(abs(o.value - cp.value) <= 0.011 + 0.001 * abs(cp.value), false)
                   AS same_as_prev,
               c.value = floor(o.value + 1e-9) AND o.value <> floor(o.value) AS truncated
        FROM readings o
        JOIN c ON o.station_id = c.station_id AND o.parameter = c.parameter
              AND o.reading_utc = c.reading_utc
        LEFT JOIN c cp ON cp.station_id = o.station_id AND cp.parameter = o.parameter
              AND cp.reading_utc = o.reading_utc - INTERVAL 15 MINUTE
        WHERE o.parameter IN ({params})
    """)


def per_station(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Agreement per station, parameter and OpenAQ unit label, plus one-source counts.

    The kinds are exclusive: same value; else OpenAQ equals CPCB's previous reading (OpenAQ
    one slot late); else CPCB is OpenAQ cut to a whole number; else other.
    """
    agree = con.sql("""
        SELECT station_id, parameter, o_unit AS openaq_unit_label,
               min(ist_date) AS first_date, max(ist_date) AS last_date,
               count(*) AS n_both,
               round(100 * avg(same::INT), 2) AS pct_same,
               round(100 * avg((NOT same AND same_as_prev)::INT), 2) AS pct_openaq_15min_late,
               round(100 * avg((NOT same AND NOT same_as_prev AND truncated)::INT), 2)
                   AS pct_cpcb_truncated,
               round(100 * avg((NOT same AND NOT same_as_prev AND NOT truncated)::INT), 2)
                   AS pct_other,
               round(median(o_raw / nullif(c_value, 0)), 4) AS ratio_openaq_raw_to_cpcb,
               round(median(o_value / nullif(c_value, 0)) FILTER (WHERE same), 4)
                   AS ratio_after_unit_rules
        FROM pair GROUP BY station_id, parameter, o_unit
    """).df()
    only = con.sql("""
        WITH span AS (
            SELECT station_id, parameter, min(reading_utc) AS a, max(reading_utc) AS b
            FROM readings GROUP BY ALL
        ), only_c AS (
            SELECT c.station_id, c.parameter, count(*) AS cpcb_only_in_openaq_span
            FROM c JOIN span s ON c.station_id = s.station_id AND c.parameter = s.parameter
                              AND c.reading_utc BETWEEN s.a AND s.b
            ANTI JOIN readings o ON o.station_id = c.station_id
                AND o.parameter = c.parameter AND o.reading_utc = c.reading_utc
            GROUP BY ALL
        ), only_o AS (
            SELECT o.station_id, o.parameter, count(*) AS openaq_only
            FROM readings o
            ANTI JOIN c ON o.station_id = c.station_id AND o.parameter = c.parameter
                       AND o.reading_utc = c.reading_utc
            WHERE o.parameter IN (SELECT DISTINCT parameter FROM c)
            GROUP BY ALL
        )
        SELECT * FROM only_c FULL JOIN only_o USING (station_id, parameter)
    """).df()
    out = only.merge(agree, on=["station_id", "parameter"], how="outer")
    return out.sort_values(["parameter", "station_id", "first_date"]).reset_index(
        drop=True
    )


def periods(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Runs of IST days (all stations together) with the same kind of agreement.

    Uses SHIFT_PARAMETERS only. A day is "same" if >= 90 % of its readings are equal;
    otherwise "openaq_15min_late" or "cpcb_truncated" if >= 90 % of the readings that differ
    are of that kind (some readings stay equal by chance, e.g. a constant value), else "mixed".
    """
    params = ", ".join(f"'{p}'" for p in SHIFT_PARAMETERS)
    d = con.sql(f"""
        SELECT ist_date, count(*) AS n, avg(same::INT) AS same,
               avg((NOT same AND same_as_prev)::INT) AS late,
               avg((NOT same AND truncated)::INT) AS truncated
        FROM pair WHERE parameter IN ({params}) GROUP BY ist_date ORDER BY ist_date
    """).df()
    differ = 1 - d["same"]
    d["kind"] = "mixed"
    d.loc[d["late"] >= 0.9 * differ, "kind"] = "openaq_15min_late"
    d.loc[d["truncated"] >= 0.9 * differ, "kind"] = "cpcb_truncated"
    d.loc[d["same"] >= 0.9, "kind"] = "same"
    run = (d["kind"] != d["kind"].shift()).cumsum()
    return (
        d.groupby(run)
        .agg(
            kind=("kind", "first"),
            first_date=("ist_date", "min"),
            last_date=("ist_date", "max"),
            days=("ist_date", "size"),
            n_readings=("n", "sum"),
            pct_same=("same", "mean"),
        )
        .assign(pct_same=lambda x: (100 * x["pct_same"]).round(1))
        .reset_index(drop=True)
    )


def nox_check(cpcb_readings) -> pd.DataFrame:
    """CPCB NOx (ppb) against NO + NO2 converted to ppb, per station (medians)."""
    no, no2 = UG_PER_PPB["no"], UG_PER_PPB["no2"]
    return duckdb.sql(f"""
        WITH w AS (
            PIVOT (SELECT location_id, reading_utc, parameter, raw_value
                   FROM read_parquet('{cpcb_readings}')
                   WHERE parameter IN ('no', 'no2', 'nox'))
            ON parameter USING any_value(raw_value)
        )
        SELECT location_id AS station_id, count(*) AS n,
               round(median(nox / nullif(no / {no} + no2 / {no2}, 0)), 3) AS ratio_nox_to_no_plus_no2_ppb,
               round(median(nox), 1) AS median_nox_ppb
        FROM w WHERE nox IS NOT NULL AND no IS NOT NULL AND no2 IS NOT NULL
        GROUP BY ALL ORDER BY 1
    """).df()  # fmt: skip


def coverage(openaq_hourly: pd.DataFrame, cpcb_hourly: pd.DataFrame) -> pd.DataFrame:
    """Hours with valid PM2.5 per station and IST year: OpenAQ, CPCB, both, CPCB only."""

    def valid_pm25(h: pd.DataFrame) -> pd.DataFrame:
        h = h[(h["parameter"] == "pm25") & h["valid"]]
        return h[["station_id", "time_utc"]].drop_duplicates()

    o = valid_pm25(openaq_hourly).assign(openaq=True)
    c = valid_pm25(cpcb_hourly).assign(cpcb=True)
    m = o.merge(c, on=["station_id", "time_utc"], how="outer")
    m[["openaq", "cpcb"]] = m[["openaq", "cpcb"]].fillna(False).astype(bool)
    m["year"] = m["time_utc"].dt.tz_convert(IST).dt.year
    out = m.groupby(["station_id", "year"]).agg(
        openaq_hours=("openaq", "sum"),
        cpcb_hours=("cpcb", "sum"),
        both_hours=("openaq", lambda s: int((s & m.loc[s.index, "cpcb"]).sum())),
        combined_hours=("openaq", "size"),
    )
    out["cpcb_adds_hours"] = out["combined_hours"] - out["openaq_hours"]
    out["openaq_only_hours"] = out["combined_hours"] - out["cpcb_hours"]
    return out.reset_index()


def site_5666_check(cpcb_readings, openaq_hourly) -> pd.DataFrame:
    """Is CPCB site 5666 before 2025 the old Tirumala station? Fingerprints per group.

    Groups: Tirumala in OpenAQ (5649, 2018-22), Tirumala's CPCB site 258 (2016, 2025-26),
    site 5666 before 2025, site 5666 from 2025 (= OpenAQ Vaikuntapuram). Long table: group,
    parameter, kind (month = median by calendar month; season = winter/monsoon median;
    hour = mean by IST hour / daily mean), key, value. Pressure above 850 (hPa values
    labelled mmHg) is left out.
    """
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute(f"""
        CREATE TABLE c AS
        SELECT cpcb_site_id AS site, parameter,
               date_trunc('hour', reading_utc + INTERVAL 330 MINUTE) AS ist, avg(raw_value) AS v
        FROM read_parquet('{cpcb_readings}')
        WHERE cpcb_site_id IN (258, 5666) AND NOT (parameter = 'pressure' AND raw_value > 850)
        GROUP BY ALL
    """)
    con.execute(f"""
        CREATE TABLE g AS
        SELECT 'Tirumala, OpenAQ 2018-22' AS grp, parameter,
               CAST(timezone('{IST}', time_utc) AS TIMESTAMP) AS ist, value AS v
        FROM read_parquet('{openaq_hourly}')
        WHERE station_id = 5649 AND valid AND time_utc < '2023-01-01'
        UNION ALL SELECT 'Tirumala, CPCB site 258', parameter, ist, v FROM c WHERE site = 258
        UNION ALL SELECT 'Site 5666, Nov 2022-2024', parameter, ist, v
            FROM c WHERE site = 5666 AND ist < '2025-01-01'
        UNION ALL SELECT 'Site 5666, 2025-26 (Vaikuntapuram)', parameter, ist, v
            FROM c WHERE site = 5666 AND ist >= '2025-01-01'
    """)
    return con.sql("""
        SELECT grp, parameter, 'month' AS kind, CAST(month(ist) AS VARCHAR) AS key,
               median(v) AS value
        FROM g WHERE parameter IN ('pressure', 'temperature', 'relativehumidity', 'wind_speed')
        GROUP BY ALL
        UNION ALL
        SELECT grp, parameter, 'season',
               CASE WHEN month(ist) IN (12, 1, 2) THEN 'winter' ELSE 'monsoon' END, median(v)
        FROM g WHERE parameter IN ('pm25', 'pm10', 'no', 'no2', 'so2', 'co', 'o3')
                 AND month(ist) IN (12, 1, 2, 7, 8, 9)
        GROUP BY ALL
        UNION ALL
        SELECT grp, parameter, 'hour', CAST(h AS VARCHAR), mean / avg(mean) OVER (PARTITION BY grp, parameter)
        FROM (SELECT grp, parameter, hour(ist) AS h, avg(v) AS mean FROM g
              WHERE parameter IN ('pm25', 'no2', 'o3') GROUP BY ALL)
        ORDER BY 1, 2, 3, 4
    """).df()


def main() -> None:
    con = load_readings(str(HISTORY_GLOB))
    cpcb_readings = CPCB_DIR / "readings.parquet"
    pair_readings(con, cpcb_readings)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)

    table = per_station(con)
    table.to_csv(RESULTS_DIR / "cpcb_vs_openaq.csv", index=False)
    runs = periods(con)
    runs.to_csv(RESULTS_DIR / "cpcb_vs_openaq_periods.csv", index=False)
    cov = coverage(
        pd.read_parquet(
            OPENAQ_DIR / "hourly.parquet", filters=[("parameter", "==", "pm25")]
        ),
        pd.read_parquet(
            CPCB_DIR / "hourly.parquet", filters=[("parameter", "==", "pm25")]
        ),
    )
    cov.to_csv(RESULTS_DIR / "cpcb_coverage.csv", index=False)
    site_5666_check(cpcb_readings, OPENAQ_DIR / "hourly.parquet").round(3).to_csv(
        RESULTS_DIR / "cpcb_site5666_check.csv", index=False
    )

    units = (
        table.groupby(["parameter", "openaq_unit_label"])
        .agg(n_both=("n_both", "sum"), ratio=("ratio_openaq_raw_to_cpcb", "median"))
        .reset_index()
    )
    log.info(
        "OpenAQ raw / CPCB, by unit label (1 = same numbers):\n%s", units.to_string()
    )
    log.info("agreement periods (all stations, gases):\n%s", runs.to_string())
    log.info(
        "NOx check (CPCB NOx / (NO + NO2) in ppb):\n%s",
        nox_check(cpcb_readings).to_string(),
    )
    totals = cov.groupby("year")[
        [
            "openaq_hours",
            "cpcb_hours",
            "both_hours",
            "cpcb_adds_hours",
            "openaq_only_hours",
        ]
    ].sum()
    log.info("valid PM2.5 hours per year, all stations:\n%s", totals.to_string())


if __name__ == "__main__":
    setup_logging()
    main()
