"""Clean the raw OpenAQ archive into one hourly table, and the cleaning shared by all sources.

The main history (OpenAQ + CPCB portal files) is built by pipeline/clean_history.py with the
functions here. Run on its own, this module cleans OpenAQ only, for comparisons.

Flow: data/raw/openaq/history/**/*.csv.gz (15-min readings, IST, unit labels as delivered)
-> map old/duplicate location IDs to one station_id (see ALIASES)
-> fix units per sensor (UNIT_RULES; evidence in docs/data_pipeline.md)
-> drop readings outside a plausible range (counted per hour as n_rejected)
-> hourly mean per station, parameter and IST clock hour (n_readings = readings used)
-> flags: out_of_range, unit_unknown, suspect_period, weather_fault, stuck, spike,
   pm25_gt_pm10 (rows are flagged, never deleted; see FLAGS and docs/data_pipeline.md)
-> data/processed/openaq/: hourly.parquet + stations.parquet, unit_rules.csv (one row per
   sensor), units_evidence.csv, clean_report.csv.

Hour convention: hours are IST clock hours (hh:00-hh+1:00 IST), like CPCB, stored in UTC:
time_utc is the START of the hour (hh:30 UTC). A reading's timestamp marks the START of its
15 minutes, so the hour holds the readings stamped hh:00, hh:15, hh:30 and hh:45 IST: this
reproduces CPCB's own 1-hour values exactly (checked on a full year, 10 Oct 2026). OpenAQ
copies CPCB's stamps (its API calls them datetimeTo). See docs/data_pipeline.md.

Run from the project root:
    .venv/bin/python -m pipeline.clean_openaq
"""

import logging
import sys
from pathlib import Path
from typing import NamedTuple

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
HISTORY_GLOB = ROOT / "data/raw/openaq/history/locationid=*/year=*/month=*/*.csv.gz"
STATIONS_CSV = ROOT / "data" / "processed" / "ap_stations.csv"
PROCESSED_DIR = ROOT / "data" / "processed"
OPENAQ_DIR = PROCESSED_DIR / "openaq"
LOG_FILE = ROOT / "data" / "logs" / "clean_openaq.log"

# Old or duplicate OpenAQ location IDs -> the station they belong to.
ALIASES = {
    5596: 5408,  # Secretariat, Amaravati: old ID (2018 - Oct 2022), continues as 5408 (Feb 2025 -)
    358461: 358456,  # Gulzarpet, Anantapur: second ID, same coordinates (Sep - Oct 2022)
}

# Live hours built only from OpenAQ's /latest values (one reading per run, used when the
# station's /measurements requests fail; docs/live_fallback.md). Hourly rows made of them get this
# `source`. They serve the app's live view only: the daily map, model training and the typical
# daily cycle drop them with NOT_LATEST_ONLY (SQL) or not_latest_only() (pandas).
LATEST_ONLY_SOURCE = "openaq_latest"
NOT_LATEST_ONLY = f"source IS DISTINCT FROM '{LATEST_ONLY_SOURCE}'"


def not_latest_only(df: pd.DataFrame) -> pd.DataFrame:
    """Rows not built from /latest values alone (all rows if there is no source column)."""
    if "source" not in df.columns:
        return df
    return df[df["source"].ne(LATEST_ONLY_SOURCE) | df["source"].isna()]


# (parameter, unit label in the archive) -> (unit we store, factor, note).
# The 2025+ sensors label NO, NO2, SO2 and CO as ppb, but their values match the old µg/m³
# sensors at the same stations, i.e. they are in CPCB's own units. See docs/data_pipeline.md.
LABEL_WRONG = "label wrong: values are in CPCB units"

UNIT_RULES = {
    ("pm25", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("pm10", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("o3", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("no2", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("so2", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("co", "µg/m³"): ("mg/m³", 0.001, "converted µg/m³ -> mg/m³"),
    ("no", "ppb"): ("µg/m³", 1.0, LABEL_WRONG),
    ("no2", "ppb"): ("µg/m³", 1.0, LABEL_WRONG),
    ("so2", "ppb"): ("µg/m³", 1.0, LABEL_WRONG),
    ("co", "ppb"): ("mg/m³", 1.0, LABEL_WRONG),
    # OpenAQ's NOx is CPCB's ppb / 1000 (ppm labelled ppb), checked reading by reading.
    ("nox", "ppb"): ("ppb", 1000.0, "label wrong: values are ppm, x1000 -> ppb"),
    ("relativehumidity", "%"): ("%", 1.0, "as labelled"),
    ("temperature", "c"): ("°C", 1.0, "as labelled"),
    ("wind_speed", "m/s"): ("m/s", 1.0, "as labelled"),
    ("wind_direction", "deg"): ("deg", 1.0, "as labelled"),
    # CPCB portal files (pipeline/cpcb_manual.py): units as in their column headers.
    ("no", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("co", "mg/m³"): ("mg/m³", 1.0, "as labelled"),
    ("nh3", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("benzene", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("toluene", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("xylene", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("o_xylene", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("ethylbenzene", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("mp_xylene", "µg/m³"): ("µg/m³", 1.0, "as labelled"),
    ("temperature", "°C"): ("°C", 1.0, "as labelled"),
    ("rainfall", "mm"): ("mm", 1.0, "as labelled (per 15 min)"),
    ("solar_radiation", "W/mt2"): ("W/m²", 1.0, "as labelled"),
    ("pressure", "mmHg"): ("mmHg", 1.0, "as labelled"),
    ("vertical_wind_speed", "m/s"): ("m/s", 1.0, "as labelled"),
}
# Rules that differ by source (same label, different meaning).
SOURCE_UNIT_RULES = {
    "cpcb": {("nox", "ppb"): ("ppb", 1.0, "as labelled (= NO + NO2 in ppb)")},
}


def unit_rules(source: str) -> dict:
    return UNIT_RULES | SOURCE_UNIT_RULES.get(source, {})


# Plausible range of one reading after unit fixing. Readings outside it are left out of the
# hourly mean. Wide on purpose: it only catches clear junk (99999, 1e27, negatives).
VALID_RANGE = {
    "pm25": (0, 1000),
    "pm10": (0, 2000),
    "no": (0, 1000),
    "no2": (0, 1000),
    "so2": (0, 2000),
    "o3": (0, 1000),
    "co": (0, 50),  # mg/m³
    "nox": (0, 1000),  # ppb
    "relativehumidity": (0, 100),
    "temperature": (0, 50),  # °C; AP record highs are just under 50
    "wind_speed": (0, 60),
    "wind_direction": (0, 360),
    "nh3": (0, 2000),
    "benzene": (0, 1000),
    "toluene": (0, 1000),
    "xylene": (0, 1000),
    "o_xylene": (0, 1000),
    "ethylbenzene": (0, 1000),
    "mp_xylene": (0, 1000),
    "rainfall": (0, 100),  # mm per 15 min
    "solar_radiation": (0, 1500),  # W/m²
    "pressure": (500, 800),  # mmHg; Tirumala (~900 m) reads about 680
    "vertical_wind_speed": (-10, 10),
}
assert {p for p, _ in UNIT_RULES} == set(VALID_RANGE), "every parameter needs a range"
ALL_PARAMETERS = tuple(VALID_RANGE)

# Stations whose pressure is in hPa under the "mmHg" label: their values above 850 are
# converted to mmHg. Only where it is clear (decision 11 Oct 2026): Srikakulam's values
# (966-1010) give 748-753 mmHg, like its coastal neighbours. Elsewhere the hPa-like values
# are scattered junk and stay out of range (docs/weather_qa.md).
PRESSURE_HPA_STATIONS = [6458518]
HPA_TO_MMHG = 0.750062

# Weather faults found from the 15-min readings (weather_fault_days; docs/weather_qa.md):
RAIN_COUNTER_READINGS = 12  # a non-zero rain value held 3 h = an accumulating counter
RAIN_COUNTER_STATION_SHARE = (
    0.25  # of a station's wet days -> all its rain is a counter
)
NIGHT_RADIATION_MAX = 20  # W/m²; a day whose night readings (21:00-04:00 IST) have a
# higher median has a radiation offset or clock fault

# Parameters that get the stuck and spike checks (weather and BTX get the range check only).
POLLUTANTS = ["pm25", "pm10", "no", "no2", "nox", "so2", "co", "o3", "nh3"]

STUCK_HOURS = 6  # same hourly value this many hours in a row -> stuck

# Spike = Hampel filter: |value - rolling median| > max(K * 1.4826 * rolling MAD, floor),
# over a centred 25-hour window with at least 12 hours present.
SPIKE_WINDOW = "25h"
SPIKE_MIN_HOURS = 12
SPIKE_K = 6
SPIKE_FLOOR = {  # minimum deviation (stored units), so quiet periods don't flag small bumps
    "pm25": 50,
    "pm10": 100,
    "no": 50,
    "no2": 50,
    "so2": 50,
    "o3": 50,
    "co": 1.0,
    "nox": 50,  # ppb
    "nh3": 50,
}


# Periods whose pollutant values can't be trusted, found by inspection (UTC, end exclusive).
# Details in docs/data_pipeline.md.
class SuspectPeriod(NamedTuple):
    start_utc: (
        str  # hour labels (time_utc) from start_utc up to, not including, end_utc
    )
    end_utc: str
    reason: str
    station_id: int | None = None  # None = all stations
    parameters: tuple[str, ...] = tuple(POLLUTANTS)
    # None = a station fault (all sources); "openaq" / "cpcb" = a problem of that source's
    # data. A source problem flags only hours made of that source's readings: the history
    # merge drops them from hours the other source also covers (pipeline/clean_history.py).
    source: str | None = None


# Parameters that CPCB's whole-number export (1 Jan - 15 May 2026) biases low by >= 30 %
# (others <= 5 %): see docs/cpcb_downloads.md.
TRUNCATION_DAMAGED = (
    "co", "wind_speed", "vertical_wind_speed", "rainfall",
    "benzene", "toluene", "xylene", "o_xylene", "ethylbenzene", "mp_xylene",
)  # fmt: skip


SUSPECT_PERIODS = [
    # First OpenAQ month: hourly-only feed; CO ~50x too high at all 5 stations at once and
    # NO2 halves when the 15-min feed starts after the 10-15 Apr 2018 gap.
    # The CPCB portal files show normal CO (~0.6 mg/m³) for the same month, so this is
    # OpenAQ's problem, not the stations'.
    SuspectPeriod(
        "2018-03-01", "2018-04-13", "first OpenAQ month, CO unit wrong", source="openaq"
    ),
    # Visakhapatnam GVM, IST hours 12 Sep 23:00 - 16 Sep 01:00: PM10 jumps erratically hour to hour
    # (35 -> 666 -> 161 µg/m³) while PM2.5, CO and NO2 stay normal; daily PM10/PM2.5 ratio
    # ~7 against ~2.5 on all other days. Probable instrument fault.
    SuspectPeriod(
        "2025-09-12 17:30", "2025-09-15 19:30", "PM10 erratic", 5628, ("pm10",)
    ),
    # Tirupati Vaikuntapuram, IST hours 1 Jan 18:00 - 2 Jan 08:00: PM2.5 and PM10 rise 8x to
    # ~900-1100 µg/m³ while CO and NO2 stay flat, Tirumala 10 km away stays ~90 and RH is
    # 74-88 % (no fog). Probable instrument artefact.
    SuspectPeriod(
        "2026-01-01 12:30",
        "2026-01-02 02:00",
        "PM without CO/NO2",
        3409373,
        ("pm25", "pm10"),
    ),
    # Vijayawada Kanuru, IST 20 Jan - 9 Feb 2023 (its first three weeks, CPCB files only):
    # PM10 jumps 0 -> 486 -> 748 within hours, PM2.5 to 955 at a fixed 0.6 x PM10, NO2 frozen
    # at 9.0-9.5, while Amaravati 20 km away reads PM2.5 50-80. Commissioning.
    SuspectPeriod("2023-01-19 18:30", "2023-02-09 18:30", "station start-up", 3409392),
    # Vijayawada HB Colony, IST 17-23 Sep 2024, after an outage: PM2.5 jumps between 22 and
    # 988 (daily maxima 300-988) and keeps returning to one value pair (38.2/22.1), CO frozen
    # at 0.5, while Rajiv Gandhi Park 5 km away stays below 84. Probable PM instrument fault.
    SuspectPeriod(
        "2024-09-16 18:30", "2024-09-23 18:30", "PM erratic", 3409492, ("pm25", "pm10")
    ),
    # Vijayawada Rajiv Nagar, IST 3 Sep 14:00 - 24 Dec 17:00 2025: every channel holds a
    # neighbouring channel's values (PM10 column = PM2.5, O3 = PM10, PM2.5 = 0, temperature =
    # RH, wind speed = temperature, RH = solar radiation, ...), in both sources. Marked
    # invalid, not rotated back (decision 11 Oct 2026).
    SuspectPeriod(
        "2025-09-03 08:30",
        "2025-12-24 11:30",
        "channels shifted",
        3409518,
        ALL_PARAMETERS,
    ),
    # Kadapa, IST 1 Jun 2023 - 14 Feb 2024 17:00: wind speed drifts up from about 1 to 41 m/s
    # (monthly median, Dec 2023) while Anantapur and Chittoor stay at 0.3-3.6 m/s, then
    # drops back to 0.3. Sensor fault.
    SuspectPeriod(
        "2023-05-31 18:30",
        "2024-02-14 11:30",
        "wind sensor drift",
        3409400,
        ("wind_speed",),
    ),
    # CPCB portal export, IST 1 Jan - 15 May 2026: every value cut to a whole number.
    SuspectPeriod(
        "2025-12-31 18:30",
        "2026-05-15 18:30",
        "CPCB values cut to whole numbers",
        None,
        TRUNCATION_DAMAGED,
        source="cpcb",
    ),
]

FLAGS = [
    "ok",
    "out_of_range",
    "unit_unknown",
    "suspect_period",
    "weather_fault",
    "stuck",
    "spike",
    "pm25_gt_pm10",
]
# Flags that make a row invalid (valid = False): not used for the AQI.
INVALID_FLAGS = {
    "out_of_range",
    "unit_unknown",
    "suspect_period",
    "weather_fault",
    "stuck",
}

RAW_COLUMNS = {
    "location_id": "BIGINT",
    "sensors_id": "BIGINT",
    "location": "VARCHAR",
    "datetime": "VARCHAR",
    "lat": "DOUBLE",
    "lon": "DOUBLE",
    "parameter": "VARCHAR",
    "units": "VARCHAR",
    "value": "DOUBLE",
}

log = logging.getLogger("clean_openaq")


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for handler in (logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def load_readings(pattern: str) -> duckdb.DuckDBPyConnection:
    """DuckDB connection with table `readings`: one row per 15-min reading, units fixed.

    The CSV format is fixed explicitly: old files quote only some fields and new files quote
    all of them, and auto-detection would guess from whichever file comes first.
    """
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    columns = "{" + ", ".join(f"'{k}': '{v}'" for k, v in RAW_COLUMNS.items()) + "}"
    con.execute(f"""
        CREATE TABLE raw AS
        SELECT location_id, sensors_id AS sensor_id, parameter, units AS raw_unit,
               value AS raw_value,
               timezone('UTC', CAST(datetime AS TIMESTAMPTZ)) AS reading_utc
        FROM read_csv('{pattern}', delim = ',', quote = '"', escape = '"', header = true,
                      auto_detect = false, columns = {columns})
    """)
    prepare_readings(con)
    return con


def readings_connection(raw: pd.DataFrame) -> duckdb.DuckDBPyConnection:
    """Like load_readings, for readings already in a DataFrame (the live API data).

    `raw` columns: location_id, sensor_id, parameter, raw_unit, raw_value and reading_utc
    (UTC without time zone: the reading's stamp, the START of its 15 minutes, as in the
    archive). Optional `kind`: "latest" marks a /latest value; its reading gets
    source = LATEST_ONLY_SOURCE (others stay "openaq").
    """
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.register("raw_df", raw)
    con.execute("""
        CREATE TABLE raw AS
        SELECT CAST(location_id AS BIGINT) AS location_id, CAST(sensor_id AS BIGINT) AS sensor_id,
               parameter, raw_unit, CAST(raw_value AS DOUBLE) AS raw_value,
               CAST(reading_utc AS TIMESTAMP) AS reading_utc
        FROM raw_df
    """)
    prepare_readings(con)
    if "kind" in raw.columns and (raw["kind"] == "latest").any():
        latest = raw.loc[raw["kind"] == "latest", ["sensor_id", "reading_utc"]]
        con.register("latest_df", latest)
        con.execute(f"""
            UPDATE readings SET source = '{LATEST_ONLY_SOURCE}'
            FROM latest_df l
            WHERE readings.sensor_id = CAST(l.sensor_id AS BIGINT)
              AND readings.reading_utc = CAST(l.reading_utc AS TIMESTAMP)
        """)
    return con


def prepare_readings(con: duckdb.DuckDBPyConnection, source: str = "openaq") -> None:
    """Table `raw` -> table `readings`: station IDs, unit rules, range check, no duplicates.

    `source` ("openaq" or "cpcb") picks the unit rules and fills the `source` column.
    """
    if source not in ("openaq", "cpcb"):
        raise ValueError(f"unknown source {source!r}")
    rules = pd.DataFrame(
        [(p, label, *rule) for (p, label), rule in unit_rules(source).items()],
        columns=["parameter", "raw_unit", "unit", "factor", "note"],
    )
    ranges = pd.DataFrame(
        [(p, lo, hi) for p, (lo, hi) in VALID_RANGE.items()],
        columns=["parameter", "lo", "hi"],
    )
    aliases = pd.DataFrame(list(ALIASES.items()), columns=["location_id", "station_id"])
    con.register("rules_df", rules)
    con.register("ranges_df", ranges)
    con.register("aliases_df", aliases)

    unknown = con.sql("""
        SELECT DISTINCT parameter, raw_unit FROM raw
        ANTI JOIN rules_df USING (parameter, raw_unit)
    """).fetchall()
    if unknown:
        raise ValueError(f"no unit rule for {unknown}; add them to UNIT_RULES")

    # One reading per station, parameter and timestamp; if two IDs overlap, the station's
    # own ID wins.
    con.execute(f"""
        CREATE TABLE readings AS
        WITH r AS (
            SELECT coalesce(a.station_id, raw.location_id) AS station_id, raw.location_id,
                   raw.sensor_id, raw.parameter, raw.raw_unit, raw.raw_value, u.unit,
                   raw.raw_value * u.factor AS value, raw.reading_utc,
                   coalesce(raw.raw_value * u.factor BETWEEN g.lo AND g.hi, false) AS in_range,
                   '{source}' AS source
            FROM raw
            JOIN rules_df u USING (parameter, raw_unit)
            JOIN ranges_df g USING (parameter)
            LEFT JOIN aliases_df a USING (location_id)
        )
        SELECT * FROM r
        QUALIFY row_number() OVER (
            PARTITION BY station_id, parameter, reading_utc
            ORDER BY (location_id = station_id) DESC, sensor_id DESC
        ) = 1
    """)
    lo, hi = VALID_RANGE["pressure"]
    con.execute(f"""
        UPDATE readings
        SET value = raw_value * {HPA_TO_MMHG},
            in_range = raw_value * {HPA_TO_MMHG} BETWEEN {lo} AND {hi}
        WHERE parameter = 'pressure' AND raw_value > 850
          AND station_id IN ({", ".join(map(str, PRESSURE_HPA_STATIONS)) or "NULL"})
    """)
    n_raw, n_kept = con.sql(
        "SELECT (SELECT count(*) FROM raw), (SELECT count(*) FROM readings)"
    ).fetchone()
    log.info(
        "readings: %d raw, %d after removing %d duplicates",
        n_raw,
        n_kept,
        n_raw - n_kept,
    )


def hourly_means(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Mean of in-range readings per station, parameter and IST clock hour (start label).

    A reading stamped 00:45 IST (00:45-01:00) belongs to 00:00-01:00 IST: shift to IST,
    truncate to the hour, shift back to UTC.
    """
    df = con.sql("""
        SELECT station_id, parameter,
               date_trunc('hour', reading_utc + INTERVAL 330 MINUTE)
                   - INTERVAL 330 MINUTE AS time_utc,
               any_value(unit) AS unit,
               avg(value) FILTER (WHERE in_range) AS value,
               count(*) FILTER (WHERE in_range) AS n_readings,
               count(*) FILTER (WHERE NOT in_range) AS n_rejected,
               mode(location_id) AS source_location_id,
               mode(sensor_id) AS sensor_id,
               CASE WHEN min(source) = max(source) THEN min(source) ELSE 'mixed' END
                   AS source
        FROM readings
        GROUP BY ALL
        ORDER BY station_id, parameter, time_utc
    """).df()
    df["time_utc"] = pd.to_datetime(df["time_utc"]).dt.tz_localize("UTC")
    return df.astype(
        {
            "station_id": "int32",
            "n_readings": "int8",
            "n_rejected": "int8",
            "source_location_id": "int32",
            "sensor_id": "int64",
        }
    )


def stuck_mask(df: pd.DataFrame, check: pd.Series) -> pd.Series:
    """Hours inside a run of >= STUCK_HOURS consecutive hours with exactly the same value."""
    d = df[check]
    same_as_prev = (
        (d["station_id"] == d["station_id"].shift())
        & (d["parameter"] == d["parameter"].shift())
        & (d["time_utc"].diff() == pd.Timedelta(hours=1))
        & (d["value"].round(4) == d["value"].round(4).shift())
    )
    run_id = (~same_as_prev).cumsum()
    run_len = run_id.groupby(run_id).transform("size")
    return (run_len >= STUCK_HOURS).reindex(df.index, fill_value=False)


def spike_mask(df: pd.DataFrame, check: pd.Series) -> pd.Series:
    """Hampel filter per station and parameter (see SPIKE_* constants)."""
    out = pd.Series(False, index=df.index)
    for (_, parameter), g in df[check].groupby(["station_id", "parameter"]):
        s = pd.Series(g["value"].to_numpy(), index=g["time_utc"])
        window = {
            "window": SPIKE_WINDOW,
            "center": True,
            "min_periods": SPIKE_MIN_HOURS,
        }
        median = s.rolling(**window).median()
        dev = (s - median).abs()
        mad = dev.rolling(**window).median()
        limit = np.maximum(SPIKE_K * 1.4826 * mad, SPIKE_FLOOR[parameter])
        out[g.index] = (dev > limit).to_numpy()
    return out


def pm_mask(df: pd.DataFrame, usable: pd.Series) -> pd.Series:
    """PM2.5 and PM10 rows of station-hours where PM2.5 > PM10 (both usable)."""
    is_pm = df["parameter"].isin(["pm25", "pm10"])
    wide = (
        df[usable & is_pm]
        .pivot(index=["station_id", "time_utc"], columns="parameter", values="value")
        .reindex(columns=["pm25", "pm10"])
    )
    bad = wide.index[wide["pm25"] > wide["pm10"]]
    keys = pd.MultiIndex.from_frame(df[["station_id", "time_utc"]])
    return is_pm & keys.isin(bad)


def weather_fault_days(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Station-days whose rain or solar radiation is unusable, from table `readings`.

    Rules (constants above; evidence in docs/weather_qa.md):
    - rain_counter: a non-zero rain value is held for RAIN_COUNTER_READINGS readings in a
      row, so the channel holds an accumulating total, not the rain of 15 minutes. Where
      that happens on >= RAIN_COUNTER_STATION_SHARE of a station's wet days, all its rain
      days are marked (rain_counter_station).
    - radiation_at_night: the median of the night readings (21:00-04:00 IST) is above
      NIGHT_RADIATION_MAX: an offset or clock fault, so the whole day is marked.
    Columns: station_id, parameter, ist_date (datetime64, IST midnight), rule.
    """
    df = con.sql(f"""
        WITH r AS (
            SELECT station_id, reading_utc + INTERVAL 330 MINUTE AS ist, value AS v
            FROM readings WHERE parameter = 'rainfall' AND in_range
        ), s AS (
            SELECT *, v IS DISTINCT FROM lag(v) OVER w
                      OR ist - lag(ist) OVER w > INTERVAL 15 MINUTE AS brk
            FROM r WINDOW w AS (PARTITION BY station_id ORDER BY ist)
        ), runs AS (
            SELECT *, sum(brk::INT) OVER (PARTITION BY station_id ORDER BY ist) AS run
            FROM s
        ), lens AS (
            SELECT *, count(*) OVER (PARTITION BY station_id, run) AS run_len FROM runs
        ), days AS (
            SELECT station_id, CAST(ist AS DATE) AS ist_date, bool_or(v > 0) AS wet,
                   bool_or(v > 0 AND run_len >= {RAIN_COUNTER_READINGS}) AS counter
            FROM lens GROUP BY ALL
        ), stations AS (
            SELECT station_id,
                   count(*) FILTER (WHERE counter)
                       >= {RAIN_COUNTER_STATION_SHARE} * count(*) FILTER (WHERE wet)
                   AND count(*) FILTER (WHERE counter) > 0 AS counter_station
            FROM days GROUP BY ALL
        )
        SELECT station_id, 'rainfall' AS parameter, ist_date,
               CASE WHEN counter_station THEN 'rain_counter_station'
                    ELSE 'rain_counter' END AS rule
        FROM days JOIN stations USING (station_id)
        WHERE counter OR counter_station
        UNION ALL
        SELECT station_id, 'solar_radiation', CAST(ist AS DATE), 'radiation_at_night'
        FROM (
            SELECT station_id, reading_utc + INTERVAL 330 MINUTE AS ist, value
            FROM readings WHERE parameter = 'solar_radiation' AND in_range
        )
        GROUP BY ALL
        HAVING median(value) FILTER (WHERE hour(ist) >= 21 OR hour(ist) < 4)
               > {NIGHT_RADIATION_MAX}
    """).df()
    df["ist_date"] = pd.to_datetime(df["ist_date"])
    return df.sort_values(["station_id", "parameter", "ist_date"]).reset_index(
        drop=True
    )


def add_flags(
    hourly: pd.DataFrame, fault_days: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Add `flag` (one per row, first match in FLAGS order wins) and `valid`.

    A suspect period with a source applies only to hours whose `source` is that source.
    weather_fault: RH hours with any out-of-range reading (mostly > 100 %), and the
    station-days in `fault_days` (from weather_fault_days).
    """
    df = hourly.sort_values(["station_id", "parameter", "time_utc"]).reset_index(
        drop=True
    )
    flag = pd.Series("ok", index=df.index, dtype="str")
    flag[df["n_readings"] == 0] = "out_of_range"
    flag[(flag == "ok") & (df["unit"] == "unknown")] = "unit_unknown"
    is_pollutant = df["parameter"].isin(POLLUTANTS)
    for period in SUSPECT_PERIODS:
        in_period = df["parameter"].isin(period.parameters) & df["time_utc"].between(
            pd.Timestamp(period.start_utc, tz="UTC"),
            pd.Timestamp(period.end_utc, tz="UTC"),
            inclusive="left",
        )
        if period.station_id is not None:
            in_period &= df["station_id"] == period.station_id
        if period.source is not None:
            in_period &= df["source"] == period.source
        flag[(flag == "ok") & in_period] = "suspect_period"

    weather = (df["parameter"] == "relativehumidity") & (df["n_rejected"] > 0)
    if fault_days is not None and len(fault_days):
        keys = ["station_id", "parameter", "ist_date"]
        cand = df["parameter"].isin(fault_days["parameter"].unique())
        rows = df.loc[cand, ["station_id", "parameter"]].assign(
            ist_date=df.loc[cand, "time_utc"]
            .dt.tz_convert("Asia/Kolkata")
            .dt.tz_localize(None)
            .dt.normalize()
        )
        hit = rows.reset_index().merge(fault_days[keys].drop_duplicates(), on=keys)
        weather |= df.index.isin(hit["index"])
    flag[(flag == "ok") & weather] = "weather_fault"

    check = (flag == "ok") & is_pollutant
    flag[check & stuck_mask(df, check)] = "stuck"
    check &= flag == "ok"
    flag[check & spike_mask(df, check)] = "spike"
    usable = ~flag.isin(INVALID_FLAGS)
    flag[(flag == "ok") & pm_mask(df, usable)] = "pm25_gt_pm10"

    df["flag"] = flag
    df["valid"] = ~flag.isin(INVALID_FLAGS)
    df.loc[df["n_readings"] == 0, "value"] = np.nan
    return df[
        [
            "station_id",
            "time_utc",
            "parameter",
            "value",
            "unit",
            "n_readings",
            "n_rejected",
            "flag",
            "valid",
            "source_location_id",
            "sensor_id",
            "source",
        ]
    ]


def build_stations(
    hourly: pd.DataFrame, con: duckdb.DuckDBPyConnection, stations_csv: Path
) -> pd.DataFrame:
    """Station list with aliases merged, plus data coverage from the hourly table."""
    st = pd.read_csv(
        stations_csv,
        usecols=["location_id", "name", "station", "city", "latitude", "longitude"],
    )
    st = st[~st["location_id"].isin(ALIASES)].rename(
        columns={"location_id": "station_id"}
    )
    st["source_location_ids"] = st["station_id"].map(
        lambda sid: ",".join(
            str(i) for i in sorted([sid, *(a for a, s in ALIASES.items() if s == sid)])
        )
    )
    valid = hourly[hourly["valid"]]
    coverage = valid.groupby("station_id").agg(
        first_hour_utc=("time_utc", "min"), last_hour_utc=("time_utc", "max")
    )
    coverage["n_hours_pm25"] = (
        valid[valid["parameter"] == "pm25"].groupby("station_id").size()
    )
    coverage["parameters"] = valid.groupby("station_id")["parameter"].agg(
        lambda p: ",".join(sorted(set(p)))
    )
    last = con.sql("""
        SELECT station_id, max(reading_utc) AS last_reading_utc
        FROM readings WHERE in_range GROUP BY station_id
    """).df()
    last["last_reading_utc"] = pd.to_datetime(last["last_reading_utc"]).dt.tz_localize(
        "UTC"
    )
    coverage = coverage.join(last.set_index("station_id"))

    missing = set(hourly["station_id"]) - set(st["station_id"])
    if missing:
        log.warning("stations with data but not in %s: %s", stations_csv.name, missing)
    st = st.join(coverage, on="station_id")
    st["n_hours_pm25"] = st["n_hours_pm25"].fillna(0).astype("int32")
    return st[
        [
            "station_id",
            "name",
            "station",
            "city",
            "latitude",
            "longitude",
            "source_location_ids",
            "first_hour_utc",
            "last_hour_utc",
            "last_reading_utc",
            "n_hours_pm25",
            "parameters",
        ]
    ].astype({"station_id": "int32"})


def unit_rules_table(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """One row per sensor: which unit rule was applied and when the sensor reported."""
    return con.sql("""
        SELECT r.station_id, r.location_id, r.sensor_id, r.parameter, r.raw_unit, r.unit,
               u.factor, u.note,
               min(r.reading_utc) AS first_reading_utc, max(r.reading_utc) AS last_reading_utc,
               count(*) AS n_readings
        FROM readings r JOIN rules_df u USING (parameter, raw_unit, unit)
        GROUP BY ALL
        ORDER BY r.station_id, r.parameter, first_reading_utc
    """).df()


# µg/m³ per ppb at 25 °C and 1 atm (molar mass / 24.45).
UGM3_PER_PPB = {"no2": 46.0055 / 24.45, "so2": 64.066 / 24.45, "co": 28.010 / 24.45}


def units_evidence(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Old (µg/m³-labelled) vs new (ppb-labelled) sensors at the same station.

    Medians over the calendar months both sensor generations cover, so seasons match.
    `ratio_*` = new median in µg/m³ / old median: about 1 under the right reading.
    """
    not_suspect = " AND ".join(
        f"NOT (reading_utc >= '{p.start_utc}' AND reading_utc < '{p.end_utc}'"
        f" AND parameter IN ({', '.join(repr(x) for x in p.parameters)})"
        + (f" AND station_id = {p.station_id})" if p.station_id is not None else ")")
        for p in SUSPECT_PERIODS
        if p.source in (None, "openaq")
    )
    df = con.sql(f"""
        WITH m AS (
            SELECT station_id, parameter, raw_unit, month(reading_utc) AS mon, raw_value
            FROM readings
            WHERE parameter IN ('no2', 'so2', 'co') AND in_range AND {not_suspect}
        ), both_eras AS (
            SELECT station_id, parameter, mon FROM m
            GROUP BY ALL HAVING count(DISTINCT raw_unit) = 2
        )
        SELECT station_id, parameter, count(DISTINCT mon) AS months_compared,
               median(raw_value) FILTER (WHERE raw_unit = 'µg/m³') AS old_median_ugm3,
               median(raw_value) FILTER (WHERE raw_unit = 'ppb') AS new_median_as_delivered
        FROM m SEMI JOIN both_eras USING (station_id, parameter, mon)
        GROUP BY ALL
        ORDER BY parameter, station_id
    """).df()
    cpcb_factor = df["parameter"].map(
        {"no2": 1.0, "so2": 1.0, "co": 1000.0}
    )  # -> µg/m³
    df["ratio_if_cpcb_units"] = (
        df["new_median_as_delivered"] * cpcb_factor / df["old_median_ugm3"]
    )
    df["ratio_if_label_ppb"] = (
        df["new_median_as_delivered"]
        * df["parameter"].map(UGM3_PER_PPB)
        / df["old_median_ugm3"]
    )
    return df.round(3)


def clean_report(hourly: pd.DataFrame) -> pd.DataFrame:
    """Per station and parameter: coverage and % of hours per flag."""
    keys = ["station_id", "parameter"]
    base = hourly.groupby(keys).agg(
        unit=("unit", "first"),
        first_hour_utc=("time_utc", "min"),
        last_hour_utc=("time_utc", "max"),
        n_hours=("time_utc", "size"),
        median_valid=("value", lambda v: v[hourly.loc[v.index, "valid"]].median()),
    )
    pct = (
        pd.crosstab([hourly["station_id"], hourly["parameter"]], hourly["flag"])
        .reindex(columns=FLAGS, fill_value=0)
        .div(base["n_hours"], axis=0)
        .mul(100)
        .round(2)
        .add_prefix("pct_")
    )
    return base.join(pct).reset_index()


def log_summary(hourly: pd.DataFrame, stations: pd.DataFrame) -> None:
    ist = "Asia/Kolkata"
    pol = hourly[hourly["parameter"].isin(POLLUTANTS)]
    flags = (
        pd.crosstab(pol["station_id"], pol["flag"], normalize="index")
        .mul(100)
        .reindex(columns=FLAGS[1:], fill_value=0)
        .drop(columns="unit_unknown")
        .round(1)
        .add_prefix("%")
    )
    summary = (
        stations.set_index("station_id")
        .assign(
            first=lambda s: s["first_hour_utc"].dt.tz_convert(ist).dt.date,
            last_reading_ist=lambda s: (
                s["last_reading_utc"].dt.tz_convert(ist).dt.strftime("%Y-%m-%d %H:%M")
            ),
        )[["city", "station", "first", "last_reading_ist", "n_hours_pm25"]]
        .join(flags)
    )
    log.info("per station (flag %% over pollutant hours):\n%s", summary.to_string())

    by_param = (
        pd.crosstab(hourly["parameter"], hourly["flag"], normalize="index")
        .mul(100)
        .reindex(columns=FLAGS, fill_value=0)
        .round(2)
        .add_prefix("%")
    )
    by_param.insert(0, "hours", hourly.groupby("parameter").size())
    log.info("per parameter:\n%s", by_param.to_string())


def main(
    pattern: Path = HISTORY_GLOB,
    stations_csv: Path = STATIONS_CSV,
    out_dir: Path = OPENAQ_DIR,
) -> pd.DataFrame:
    con = load_readings(str(pattern))
    hourly = add_flags(hourly_means(con), weather_fault_days(con))
    stations = build_stations(hourly, con, stations_csv)

    out_dir.mkdir(parents=True, exist_ok=True)
    hourly.to_parquet(out_dir / "hourly.parquet", index=False)
    stations.to_parquet(out_dir / "stations.parquet", index=False)
    unit_rules_table(con).to_csv(out_dir / "unit_rules.csv", index=False)
    evidence = units_evidence(con)
    evidence.to_csv(out_dir / "units_evidence.csv", index=False)
    clean_report(hourly).to_csv(out_dir / "clean_report.csv", index=False)

    log.info(
        "hourly.parquet: %d rows, %d stations, %s to %s",
        len(hourly),
        hourly["station_id"].nunique(),
        hourly["time_utc"].min(),
        hourly["time_utc"].max(),
    )
    log.info("units evidence (ratio ~1 = right reading):\n%s", evidence.to_string())
    log_summary(hourly, stations)
    return hourly


if __name__ == "__main__":
    setup_logging()
    main()
