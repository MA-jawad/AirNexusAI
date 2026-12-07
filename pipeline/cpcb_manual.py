"""CPCB CCR portal files (downloaded by hand) -> raw readings in the OpenAQ archive format.

The files in data/raw/cpcb_manual/ were downloaded manually from the CPCB CCR portal, whose
robots.txt forbids automated access. This module only reads them: it never modifies, moves
or deletes them.

File format (checked 10 Oct 2026; details in docs/cpcb_downloads.md):
- One file per station and year: Raw_Data_<year>_site_<CPCB site id>_<name>_<freq>.csv.
- Header "Timestamp" plus columns "Name (unit)"; the unit is taken from the header.
- Timestamp "YYYY-MM-DD HH:MM:SS" in IST, one row per 15 min. It marks the START of the
  15 minutes: CPCB's 1-hour value for hh:00 is the mean of the rows stamped hh:00..hh:45
  (checked on all of 2023 at Amaravati). The OpenAQ archive carries the same stamps.
- Missing values are "NA", or empty fields in the 2024 export. TOT-RF repeats RF and is 0.00
  in otherwise empty rows, so it is dropped.

Flow: CSV files -> table `raw` (one row per reading: our station ID, a CPCB sensor ID,
parameter, unit from the header, value, reading_utc = stamp - 5:30)
-> the same cleaning as the OpenAQ history (pipeline/clean_openaq.py: unit rules, range
check, IST-hour means, flags; OpenAQ's feed problems don't apply, CPCB's do).

Output in data/processed/cpcb/ (kept apart from the main tables: not merged yet):
- readings.parquet: the raw readings, values as in the files.
- hourly.parquet: cleaned hourly table, same columns as data/processed/hourly.parquet.
- inventory.csv: one row per file (rows, time span, % PM2.5, notes).

Run from the project root:
    .venv/bin/python -m pipeline.cpcb_manual
"""

import hashlib
import logging
import re
import sys
from pathlib import Path
from typing import NamedTuple

import duckdb
import pandas as pd

from pipeline.clean_openaq import add_flags, hourly_means, prepare_readings

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "cpcb_manual"
OUT_DIR = ROOT / "data" / "processed" / "cpcb"
LOG_FILE = ROOT / "data" / "logs" / "cpcb_manual.log"

# CPCB site ID -> our station ID (the OpenAQ location ID). Checked by name, and by the
# cross-check against OpenAQ (identical readings), see docs/cpcb_downloads.md.
SITES = {
    258: 5649,  # Toll Gate, Tirumala (OpenAQ: "Tirumala, Tirupati")
    260: 5628,  # GVM Corporation, Visakhapatnam
    1399: 5609,  # Anand Kala Kshetram, Rajamahendravaram (OpenAQ: "Anam Kala Kendram")
    1406: 5408,  # Secretariat, Amaravati (OpenAQ 5596 until 2022, 5408 from 2025)
    5632: 358456,  # Gulzarpet, Anantapur
    5665: 3409372,  # Gangineni Cheruvu, Chittoor
    5666: 3409373,  # Vaikuntapuram, Tirupati
    5685: 3409392,  # Kanuru, Vijayawada
    5693: 3409400,  # Yerramukkapalli, Kadapa
    5848: 3409492,  # HB Colony, Vijayawada
    5849: 3409493,  # Rajiv Gandhi Park, Vijayawada
    5981: 3409518,  # Rajiv Nagar, Vijayawada
    6084: 6267806,  # Rajendra Nagar North, Guntur
    6085: 6267807,  # Srinivas Nagar Colony, Machilipatnam
    6086: 6267808,  # District Court, Eluru
    100387: 6425298,  # Sita Rama Nagar, Kurnool
    100398: 6458518,  # Chinna Bharatham Colony, Srikakulam
    100399: 6458519,  # Rama Rao Peta, Kakinada
}
# A site that OpenAQ doesn't have gets station ID NEW_STATION_BASE + site ID.
NEW_STATION_BASE = 900_000_000

# Column name in the header -> our parameter name (OpenAQ's name where OpenAQ has it).
PARAMETERS = {
    "PM2.5": "pm25",
    "PM10": "pm10",
    "NO": "no",
    "NO2": "no2",
    "NOx": "nox",
    "NH3": "nh3",
    "SO2": "so2",
    "CO": "co",
    "Ozone": "o3",
    "Benzene": "benzene",
    "Toluene": "toluene",
    "Xylene": "xylene",
    "O Xylene": "o_xylene",
    "Eth-Benzene": "ethylbenzene",
    "MP-Xylene": "mp_xylene",
    "AT": "temperature",
    "RH": "relativehumidity",
    "WS": "wind_speed",
    "WD": "wind_direction",
    "RF": "rainfall",
    "SR": "solar_radiation",
    "BP": "pressure",
    "VWS": "vertical_wind_speed",
}
DROPPED = {"TOT-RF"}  # repeats RF; 0.00 in otherwise empty rows (a fill value)
# Columns that count as pollutant data in the inventory.
POLLUTANT_COLUMNS = [
    "PM2.5", "PM10", "NO", "NO2", "NOx", "NH3", "SO2", "CO", "Ozone",
    "Benzene", "Toluene", "Xylene", "O Xylene", "Eth-Benzene", "MP-Xylene",
]  # fmt: skip
NA_STRINGS = ["NA", ""]
IST_OFFSET = "INTERVAL 330 MINUTE"

FILE_NAME = re.compile(
    r"Raw_Data_(?P<year>\d{4})_site_(?P<site>\d+)_(?P<name>.+?)_(?P<freq>[^_ ]+)"
    r"(?P<copy> \(\d+\))?\.csv$"
)
HEADER_COLUMN = re.compile(r"(?P<name>.+?) \((?P<unit>[^()]+)\)")

log = logging.getLogger("cpcb_manual")


class CpcbFile(NamedTuple):
    path: Path
    year: int
    site_id: int
    name: str  # from the file name, e.g. "secretariat_amaravati_appcb"
    frequency: str  # "15M"
    is_copy: bool  # a browser copy such as "... (1).csv"


class Column(NamedTuple):
    header: str  # e.g. "PM2.5 (µg/m³)"
    name: str  # "PM2.5"
    unit: str  # "µg/m³"
    position: int  # 1 = first column after Timestamp


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for handler in (logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def parse_name(path: Path) -> CpcbFile | None:
    """File name -> its parts, or None if it isn't a CPCB raw-data file name."""
    m = FILE_NAME.fullmatch(path.name)
    if m is None:
        return None
    return CpcbFile(
        path,
        int(m["year"]),
        int(m["site"]),
        m["name"],
        m["freq"],
        m["copy"] is not None,
    )


def station_id(site_id: int) -> int:
    return SITES.get(site_id, NEW_STATION_BASE + site_id)


def read_header(path: Path) -> list[str]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return f.readline().rstrip("\r\n").split(",")


def parse_header(header: list[str]) -> list[Column] | None:
    """Data columns of a CPCB header, or None if it isn't one."""
    if not header or header[0] != "Timestamp":
        return None
    columns = []
    for i, h in enumerate(header[1:], start=1):
        m = HEADER_COLUMN.fullmatch(h)
        if m is None:
            return None
        columns.append(Column(h, m["name"], m["unit"], i))
    return columns


def read_wide(con: duckdb.DuckDBPyConnection, path: Path, header: list[str]):
    """The file as a DuckDB relation, every column text, "NA" and empty fields as NULL.

    The format is set explicitly: auto-detection misreads files that are entirely "NA".
    """
    types = "{" + ", ".join(f"'{h}': 'VARCHAR'" for h in header) + "}"
    return con.sql(f"""
        SELECT * FROM read_csv('{path}', header = true, auto_detect = false, delim = ',',
                               quote = '"', columns = {types}, nullstr = {NA_STRINGS})
    """)


def file_stats(
    con: duckdb.DuckDBPyConnection, path: Path, columns: list[Column]
) -> dict:
    """Rows, time span, data span and PM2.5 share of one file."""
    header = ["Timestamp", *(c.header for c in columns)]
    con.register("wide", read_wide(con, path, header))
    pollutant = [f'"{c.header}"' for c in columns if c.name in POLLUTANT_COLUMNS]
    data = [f'"{c.header}"' for c in columns if c.name not in DROPPED]
    pm25 = next((f'"{c.header}"' for c in columns if c.name == "PM2.5"), "NULL")
    any_pollutant = (
        f"coalesce({', '.join(pollutant)}) IS NOT NULL" if pollutant else "false"
    )
    any_data = f"coalesce({', '.join(data)}) IS NOT NULL"
    row = (
        con.sql(f"""
        WITH t AS (SELECT CAST("Timestamp" AS TIMESTAMP) AS ts, * EXCLUDE ("Timestamp") FROM wide)
        SELECT count(*) AS rows,
               min(ts) AS first_timestamp, max(ts) AS last_timestamp,
               count(DISTINCT ts) AS distinct_timestamps,
               min(ts) FILTER (WHERE {any_pollutant}) AS data_first,
               max(ts) FILTER (WHERE {any_pollutant}) AS data_last,
               count(*) FILTER (WHERE {any_pollutant}) AS rows_with_pollutants,
               count(*) FILTER (WHERE {any_data}) AS rows_with_data,
               count({pm25}) AS rows_pm25,
               md5(string_agg(concat_ws(',', {", ".join(data)}), ';' ORDER BY ts))
                   AS data_md5
        FROM t
    """)
        .df()
        .iloc[0]
        .to_dict()
    )
    con.unregister("wide")
    return row


def inventory(
    files: list[Path], con: duckdb.DuckDBPyConnection | None = None
) -> pd.DataFrame:
    """One row per file in the folder: what it is, what it holds, and what's odd about it."""
    con = con or duckdb.connect()
    rows = []
    for path in files:
        meta = parse_name(path)
        header = read_header(path)
        columns = parse_header(header)
        with open(path, "rb") as f:
            first_line = f.readline()
        row = {
            "file": path.name,
            "site_id": meta.site_id if meta else None,
            "station_id": station_id(meta.site_id) if meta else None,
            "cpcb_name": meta.name.removesuffix("_appcb").replace("_", " ")
            if meta
            else None,
            "year": meta.year if meta else None,
            "frequency": meta.frequency if meta else None,
            "line_endings": "CRLF" if first_line.endswith(b"\r\n") else "LF",
            "file_md5": hashlib.md5(path.read_bytes()).hexdigest(),
        }
        if columns is not None:
            row |= file_stats(con, path, columns)
        rows.append(row)
    inv = pd.DataFrame(rows)
    inv["pct_pm25"] = (100 * inv["rows_pm25"] / inv["rows"]).round(1)
    inv["notes"] = notes(inv, files)
    return inv


def notes(inv: pd.DataFrame, files: list[Path]) -> list[str]:
    """Plain-language flags per file: copies, non-15M, empty, partial, unknown sites..."""
    meta = {p.name: parse_name(p) for p in files}
    nonempty = inv["rows_with_data"].fillna(0) > 0
    same_content = inv[nonempty].groupby("data_md5")["file"].agg(list)
    out = []
    for r in inv.itertuples():
        m = meta[r.file]
        n = []
        if m is None:
            n.append("not a CPCB raw-data file name")
        if pd.isna(getattr(r, "rows", None)):
            n.append(
                "not a CPCB file: header isn't 'Timestamp' + 'Name (unit)' columns"
            )
            out.append("; ".join(n))
            continue
        if m is not None:
            if m.is_copy:
                n.append("browser copy ('(n)' in the name)")
            if m.frequency != "15M":
                n.append(f"frequency {m.frequency}, not 15M")
            if m.site_id not in SITES:
                n.append("site not in our OpenAQ station list")
        if r.rows_with_data == 0:
            n.append("empty: every value NA")
        else:
            if r.rows_with_pollutants == 0:
                n.append("no pollutant data (weather only)")
            twins = [f for f in same_content.get(r.data_md5, []) if f != r.file]
            if twins:
                n.append("same data as " + ", ".join(twins))
            if m is not None:
                year_start = pd.Timestamp(m.year, 1, 1)
                year_end = pd.Timestamp(m.year, 12, 31, 23, 45)
                if r.first_timestamp > year_start:
                    n.append(f"file starts {r.first_timestamp:%d %b %Y}")
                if r.last_timestamp < year_end:
                    n.append(f"file ends {r.last_timestamp:%d %b %Y}")
                if r.data_first - year_start > pd.Timedelta(days=31):
                    n.append(f"data starts {r.data_first:%d %b}")
                if min(year_end, r.last_timestamp) - r.data_last > pd.Timedelta(
                    days=31
                ):
                    n.append(f"data ends {r.data_last:%d %b}")
            if r.pct_pm25 < 50:
                n.append(f"PM2.5 in {r.pct_pm25:.0f} % of rows")
        if r.distinct_timestamps != r.rows:
            n.append("duplicate timestamps")
        out.append("; ".join(n))
    return out


def files_to_load(inv: pd.DataFrame, files: list[Path]) -> list[Path]:
    """CPCB 15-min files with data; a browser copy only if its original is missing."""
    by_name = {p.name: p for p in files}
    ok = inv[inv["rows_with_data"].fillna(0).gt(0) & inv["frequency"].eq("15M")]
    keep = []
    for r in ok.itertuples():
        copy = FILE_NAME.fullmatch(r.file)["copy"]
        if copy:
            original = r.file.replace(copy, "")
            if original in by_name:
                log.info("skipping %s: copy of %s", r.file, original)
                continue
        keep.append(by_name[r.file])
    return keep


def load_raw(files: list[Path], con: duckdb.DuckDBPyConnection | None = None):
    """DuckDB connection with table `raw` in clean_openaq's raw-reading format.

    Columns: location_id (our station ID), sensor_id (-(site ID x 100 + column position):
    negative, so never an OpenAQ ID), parameter, raw_unit (from the header), raw_value,
    reading_utc (stamp - 5:30: the start of the reading, see the module docstring) and
    cpcb_site_id.
    """
    con = con or duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    con.execute("""
        CREATE OR REPLACE TABLE raw (location_id BIGINT, sensor_id BIGINT, parameter VARCHAR,
            raw_unit VARCHAR, raw_value DOUBLE, reading_utc TIMESTAMP, cpcb_site_id INTEGER)
    """)
    for path in files:
        meta = parse_name(path)
        header = read_header(path)
        columns = parse_header(header)
        unknown = [
            c.name
            for c in columns
            if c.name not in PARAMETERS and c.name not in DROPPED
        ]
        if unknown:
            raise ValueError(
                f"{path.name}: unknown columns {unknown}; add them to PARAMETERS"
            )
        cols = pd.DataFrame(
            [(c.header, PARAMETERS[c.name], c.unit, c.position) for c in columns
             if c.name in PARAMETERS],
            columns=["col", "parameter", "raw_unit", "position"],
        )  # fmt: skip
        con.register("cols_df", cols)
        con.register("wide", read_wide(con, path, header))
        con.execute(f"""
            INSERT INTO raw
            SELECT {station_id(meta.site_id)}, -({meta.site_id} * 100 + c.position),
                   c.parameter, c.raw_unit, TRY_CAST(u.v AS DOUBLE),
                   CAST(u."Timestamp" AS TIMESTAMP) - {IST_OFFSET}, {meta.site_id}
            FROM (UNPIVOT wide ON COLUMNS(* EXCLUDE ("Timestamp")) INTO NAME col VALUE v) u
            JOIN cols_df c USING (col)
        """)
        con.unregister("wide")
        con.unregister("cols_df")
    bad = con.sql("SELECT count(*) FROM raw WHERE raw_value IS NULL").fetchone()[0]
    if bad:
        log.warning("%d values that aren't numbers were left out", bad)
        con.execute("DELETE FROM raw WHERE raw_value IS NULL")
    return con


def main(raw_dir: Path = RAW_DIR, out_dir: Path = OUT_DIR) -> pd.DataFrame:
    files = sorted(p for p in raw_dir.iterdir() if p.is_file())
    con = duckdb.connect()
    inv = inventory(files, con)
    load = files_to_load(inv, files)
    log.info("%d files in %s, %d with data to load", len(files), raw_dir, len(load))

    load_raw(load, con)
    prepare_readings(con, source="cpcb")
    hourly = add_flags(hourly_means(con))

    out_dir.mkdir(parents=True, exist_ok=True)
    inv.to_csv(out_dir / "inventory.csv", index=False)
    con.execute(f"""
        COPY (SELECT * FROM raw ORDER BY location_id, parameter, reading_utc)
        TO '{out_dir / "readings.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    hourly.to_parquet(out_dir / "hourly.parquet", index=False)
    n_raw = con.sql("SELECT count(*) FROM raw").fetchone()[0]
    log.info(
        "readings.parquet: %d readings; hourly.parquet: %d rows, %d stations, %s to %s",
        n_raw,
        len(hourly),
        hourly["station_id"].nunique(),
        hourly["time_utc"].min(),
        hourly["time_utc"].max(),
    )
    flags = pd.crosstab(hourly["parameter"], hourly["flag"], normalize="index").mul(100)
    log.info("flags per parameter (%% of hours):\n%s", flags.round(2).to_string())
    return hourly


if __name__ == "__main__":
    setup_logging()
    main()
