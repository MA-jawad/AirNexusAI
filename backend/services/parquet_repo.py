"""AirQualityRepository on the pipeline's Parquet files, queried with DuckDB.

History (stations, hourly, aqi_hourly) plus, when present, the live tables written by
pipeline/openaq_latest.py (live_stations, live_hourly, aqi_live). For the same station,
hour and parameter the live row wins; a station's newest reading is the later of both.

The tables are loaded into memory (about 1 s) and loaded again whenever one of the files
changes, so the hourly live job needs no API restart. Each query uses its own DuckDB
cursor, because FastAPI runs requests in parallel threads.
"""

import threading
from datetime import datetime
from pathlib import Path

import duckdb
import pandas as pd

from backend.services.repository import AqiRecord, HourlyValue, StationRecord
from pipeline.aqi import GAS_SPIKES_EXCLUDED, POLLUTANTS

HISTORY = {
    "stations": "stations.parquet",
    "hourly": "hourly.parquet",
    "aqi_hourly": "aqi_hourly.parquet",
}
LIVE = {
    "stations": "live_stations.parquet",
    "hourly": "live_hourly.parquet",
    "aqi_hourly": "aqi_live.parquet",
}
KEYS = {
    "hourly": "station_id, time_utc, parameter",
    "aqi_hourly": "station_id, time_utc",
}


def _opt(value):
    """pandas missing values (NaN, NA, NaT) -> None."""
    return None if pd.isna(value) else value


def _dt(value) -> datetime | None:
    return None if pd.isna(value) else value.to_pydatetime()


def _aqi_records(df: pd.DataFrame) -> list[AqiRecord]:
    return [
        AqiRecord(
            station_id=int(r["station_id"]),
            time_utc=r["time_utc"].to_pydatetime(),
            aqi=None if pd.isna(r["aqi"]) else int(r["aqi"]),
            category=_opt(r["category"]),
            prominent=_opt(r["prominent"]),
            reason=_opt(r["reason"]),
            sub_index={
                p: None if pd.isna(r[f"si_{p}"]) else round(float(r[f"si_{p}"]), 1)
                for p in POLLUTANTS
            },
        )
        for r in df.to_dict("records")
    ]


class ParquetRepository:
    def __init__(self, data_dir: Path):
        self._dir = data_dir
        self._lock = threading.Lock()
        self._stamp: tuple | None = None
        self._con: duckdb.DuckDBPyConnection | None = None
        self._refresh()

    def _stamp_now(self) -> tuple:
        files = [self._dir / f for f in (*HISTORY.values(), *LIVE.values())]
        return tuple(f.stat().st_mtime_ns if f.exists() else None for f in files)

    def _refresh(self) -> None:
        """(Re)load the tables if any file changed since the last load."""
        stamp = self._stamp_now()
        if stamp == self._stamp:
            return
        with self._lock:
            if stamp != self._stamp:
                self._con = self._load()
                self._stamp = stamp

    def _load(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect()
        con.execute("SET TimeZone = 'UTC'")
        for name, file in HISTORY.items():
            path = self._dir / file
            if not path.exists():
                raise FileNotFoundError(
                    f"{path} missing: run the pipeline first (README)"
                )
            live = self._dir / LIVE[name]
            if not live.exists():
                con.execute(f"CREATE TABLE {name} AS FROM read_parquet('{path}')")
            elif name == "stations":
                con.execute(f"CREATE TABLE stations AS FROM read_parquet('{path}')")
                con.execute(f"""
                    UPDATE stations SET last_reading_utc = greatest(stations.last_reading_utc, l.last_reading_utc)
                    FROM read_parquet('{live}') l WHERE l.station_id = stations.station_id
                """)
            else:
                con.execute(f"""
                    CREATE TABLE {name} AS
                    (SELECT h.* FROM read_parquet('{path}') h
                     ANTI JOIN read_parquet('{live}') l USING ({KEYS[name]}))
                    UNION ALL BY NAME
                    (SELECT * FROM read_parquet('{live}'))
                """)
        excluded = ", ".join(f"'{p}'" for p in GAS_SPIKES_EXCLUDED)
        # The same hours the AQI step uses (pipeline/aqi.py).
        con.execute(f"""
            CREATE VIEW usable AS
            SELECT station_id, time_utc, parameter, value, unit FROM hourly
            WHERE valid AND NOT (flag = 'spike' AND parameter IN ({excluded}))
        """)
        return con

    def _df(self, sql: str, params: list | None = None) -> pd.DataFrame:
        self._refresh()
        cur = self._con.cursor()  # a cursor starts in the PC's time zone, not UTC
        cur.execute("SET TimeZone = 'UTC'")
        return cur.execute(sql, params or []).df()

    def stations(self) -> list[StationRecord]:
        df = self._df("""
            SELECT station_id, name, station, city, latitude, longitude,
                   first_hour_utc, last_reading_utc
            FROM stations ORDER BY station_id
        """)
        return [
            StationRecord(
                id=int(r["station_id"]),
                name=r["name"],
                station=r["station"],
                city=r["city"],
                lat=float(r["latitude"]),
                lon=float(r["longitude"]),
                first_hour_utc=_dt(r["first_hour_utc"]),
                last_reading_utc=_dt(r["last_reading_utc"]),
            )
            for r in df.to_dict("records")
        ]

    def latest_aqi(self) -> list[AqiRecord]:
        return _aqi_records(
            self._df("""
                FROM aqi_hourly WHERE aqi IS NOT NULL
                QUALIFY row_number() OVER (PARTITION BY station_id ORDER BY time_utc DESC) = 1
                ORDER BY station_id
            """)
        )

    def aqi_between(
        self, start: datetime, end: datetime, station_id: int | None = None
    ) -> list[AqiRecord]:
        sql = "FROM aqi_hourly WHERE time_utc BETWEEN ? AND ?"
        params: list = [start, end]
        if station_id is not None:
            sql += " AND station_id = ?"
            params.append(station_id)
        return _aqi_records(self._df(sql + " ORDER BY station_id, time_utc", params))

    def hourly_between(
        self, station_id: int, start: datetime, end: datetime, parameters: list[str]
    ) -> list[HourlyValue]:
        df = self._df(
            """
            SELECT station_id, time_utc, parameter, value, unit FROM usable
            WHERE station_id = ? AND time_utc BETWEEN ? AND ?
              AND list_contains(?, parameter)
            ORDER BY time_utc, parameter
            """,
            [station_id, start, end, parameters],
        )
        return [
            HourlyValue(
                station_id=int(r["station_id"]),
                time_utc=r["time_utc"].to_pydatetime(),
                parameter=r["parameter"],
                value=float(r["value"]),
                unit=r["unit"],
            )
            for r in df.to_dict("records")
        ]
