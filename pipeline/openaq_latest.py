"""Live OpenAQ data for the AP stations, in the same format as the cleaned history.

One run:
1. GET /v3/locations/{id}/latest for every AP location (~21 requests): the newest reading
   of each sensor.
2. For each AQI-pollutant sensor (all sensors with --all-parameters) whose newest reading is
   newer than what we already hold (archive history + earlier runs), GET
   /v3/sensors/{id}/measurements from our last reading on: the raw 15-min readings, one
   request per sensor (more pages only after a long break). So the first run also fills
   the gap between the archive's end (~6 Oct 2026 00:00 IST) and the newest data.
3. Every response is saved untouched under data/raw/openaq/live/<run time>/ with its
   fetch time.
4. New readings are added to data/processed/live_readings.parquet (one row per sensor and
   timestamp, no duplicates). From all live readings the live tables are rebuilt with the
   same code as the history: pipeline.clean_openaq (unit rules, range check, IST-hour
   means, flags) and pipeline.aqi:
     live_hourly.parquet    same columns as hourly.parquet
     aqi_live.parquet       same columns as aqi_hourly.parquet
     live_stations.parquet  newest reading per station
   The hour where the archive ends is in both; its readings are pooled. Flags and AQI look
   at the last 7 days of history too, so the stuck/spike checks and 24-h windows have
   context. A station's newest hour is held back until its hh:45 reading is in, so the map
   never claims data up to hh+1:00 when it ends earlier. The API reads history + live; for
   the same station, hour and parameter, live wins.

Fallback for stations whose /measurements fail (since Oct 2026 OpenAQ answers HTTP 500 for every
sensor of Kurnool, Srikakulam and Kakinada, while /locations/{id}/latest works; docs/live_fallback.md):
the /latest value of each AQI sensor of a location that is failing after this run is kept as a
reading with kind = "latest". Such a value is added only to an IST hour of that sensor that holds
no /measurements reading, so it never touches a measured hour; when /measurements readings for
that hour arrive later, they replace it. Hours built from these values get
source = "openaq_latest" in live_hourly (pipeline.clean_openaq.LATEST_ONLY_SOURCE), and the
daily map, the forecast's training data and the typical daily cycle drop them. held_until ignores them, so a recovered endpoint
backfills the full readings.

Stations whose requests keep failing (since 10 Oct 2026 every sensor of Sita Rama Nagar,
Kurnool, Chinna Bharatham Colony, Srikakulam and Rama Rao Peta, Kakinada gets HTTP errors after
5 retries, ~1 min each a run): after SLOW_AFTER of failures in a row the station is tried only once every SLOW_EVERY,
and the log says so. State: data/processed/openaq_failing.json (per location: failing since,
last try). One good request puts the station back to every hour.

Why raw readings and not /sensors/{id}/hours: since 10 Oct 2026 both use IST clock hours,
but OpenAQ's hourly means include out-of-range readings, while the history drops them one by
one (and counts them in n_rejected). Raw readings go through exactly the history's cleaning.

Run from the project root (hourly: scripts/live_loop.sh):
    .venv/bin/python -m pipeline.openaq_latest
    .venv/bin/python -m pipeline.openaq_latest --all-parameters   # also NO, NOx and weather
    .venv/bin/python -m pipeline.openaq_latest --rebuild-only     # no requests: rebuild tables
"""

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pandas as pd
from dotenv import load_dotenv

from pipeline.aqi import compute_aqi
from pipeline.clean_openaq import ALIASES, add_flags, hourly_means, readings_connection
from pipeline.openaq_client import OpenAQClient, client_from_env

ROOT = Path(__file__).resolve().parent.parent
PROCESSED = ROOT / "data" / "processed"
RAW_LIVE = ROOT / "data" / "raw" / "openaq" / "live"
LOG_FILE = ROOT / "data" / "logs" / "openaq_latest.log"

AQI_PARAMETERS = ["pm25", "pm10", "no2", "so2", "co", "o3"]
PAGE_LIMIT = 1000
CONTEXT = pd.Timedelta(days=7)  # history used around the live data (flags, AQI windows)
MAX_BACKFILL = pd.Timedelta(days=30)  # never pull more than this per sensor in one run
KEY = ["station_id", "time_utc", "parameter"]
FAILING = PROCESSED / "openaq_failing.json"
# A location failing for SLOW_AFTER in a row is tried only once every SLOW_EVERY.
SLOW_AFTER = pd.Timedelta(days=7)
SLOW_EVERY = pd.Timedelta(hours=24)
RAW_COLUMNS = [
    "location_id",
    "sensor_id",
    "parameter",
    "raw_unit",
    "raw_value",
    "reading_utc",
]
# Readings' `kind`: which endpoint gave them.
MEASURED, LATEST = "measurements", "latest"

log = logging.getLogger("openaq_latest")


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for handler in (logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def utc(ts: str) -> pd.Timestamp:
    """OpenAQ time string -> UTC timestamp without time zone (as in the readings table)."""
    return pd.Timestamp(ts).tz_convert("UTC").tz_localize(None)


def iso(ts: pd.Timestamp) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def save_raw(
    run_dir: Path, name: str, path: str, params: dict | None, body: dict
) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "path": path,
        "params": params,
        "response": body,
    }
    (run_dir / f"{name}.json").write_text(json.dumps(record))


# --------------------------------------------------------------------------- fetching


def fetch_latest(client: OpenAQClient, location_ids, run_dir: Path) -> pd.DataFrame:
    """Newest reading per sensor (sensor_id, location_id, newest_utc, latest_value)."""
    rows = []
    for loc in location_ids:
        path = f"/locations/{loc}/latest"
        body = client.get(path)
        save_raw(run_dir, f"latest_{loc}", path, None, body)
        for r in body.get("results", []):
            rows.append(
                {
                    "sensor_id": int(r["sensorsId"]),
                    "location_id": int(r["locationsId"]),
                    "newest_utc": utc(r["datetime"]["utc"]),
                    "latest_value": r.get("value"),
                }
            )
    return pd.DataFrame(
        rows, columns=["sensor_id", "location_id", "newest_utc", "latest_value"]
    )


def fetch_measurements(
    client: OpenAQClient,
    sensor_id: int,
    location_id: int,
    since: pd.Timestamp,
    until: pd.Timestamp,
    run_dir: Path,
) -> list[dict]:
    """Raw readings of one sensor stamped after `since` (exclusive) up to `until`."""
    rows, page = [], 1
    while True:
        path = f"/sensors/{sensor_id}/measurements"
        params = {
            "datetime_from": iso(since),
            "datetime_to": iso(until),
            "limit": PAGE_LIMIT,
            "page": page,
        }
        body = client.get(path, params)
        save_raw(run_dir, f"measurements_{sensor_id}_p{page}", path, params, body)
        results = body.get("results", [])
        for r in results:
            # OpenAQ's datetimeTo is CPCB's stamp, which the archive uses too; it marks the
            # START of the 15 minutes (docs/data_pipeline.md, 10 Oct 2026).
            stamp = utc(r["period"]["datetimeTo"]["utc"])
            if stamp > since and r.get("value") is not None:
                rows.append(
                    {
                        "location_id": location_id,
                        "sensor_id": sensor_id,
                        "parameter": r["parameter"]["name"],
                        "raw_unit": r["parameter"]["units"],
                        "raw_value": float(r["value"]),
                        "reading_utc": stamp,
                    }
                )
        if len(results) < PAGE_LIMIT:
            return rows
        page += 1


def held_until(
    sensors: pd.DataFrame, stations: pd.DataFrame, live: pd.DataFrame
) -> pd.Series:
    """Per sensor: the newest reading we already hold (history or earlier live runs)."""
    station_of = sensors["location_id"].map(lambda loc: ALIASES.get(loc, loc))
    history_end = station_of.map(
        stations.set_index("station_id")["last_reading_utc"]
        .dt.tz_convert("UTC")
        .dt.tz_localize(None)
    )
    held = pd.Series(history_end.to_numpy(), index=sensors["sensor_id"])
    # /latest values do not count, so a recovered endpoint backfills the full readings.
    if "kind" in live.columns:
        live = live[live["kind"].fillna(MEASURED) == MEASURED]
    if len(live):
        live_end = live.groupby("sensor_id")["reading_utc"].max()
        held = pd.concat([held, live_end], axis=1).max(axis=1)
    return held


# --------------------------------------------------------------------------- live tables


def load_failing(path: Path = FAILING) -> dict[int, dict[str, pd.Timestamp]]:
    """Per location: since when its requests fail and when it was last tried."""
    if not path.exists():
        return {}
    raw = json.loads(path.read_text())
    return {
        int(k): {f: pd.Timestamp(v[f]) for f in ("since", "last_try")}
        for k, v in raw.items()
    }


def save_failing(
    state: dict[int, dict[str, pd.Timestamp]], path: Path = FAILING
) -> None:
    out = {
        str(k): {f: v[f].isoformat() for f in ("since", "last_try")}
        for k, v in sorted(state.items())
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1) + "\n")
    tmp.replace(path)


def slowed(rec: dict[str, pd.Timestamp] | None, now: pd.Timestamp) -> bool:
    """True if a location failing for >= SLOW_AFTER was tried less than SLOW_EVERY ago."""
    return (
        rec is not None
        and now - rec["since"] >= SLOW_AFTER
        and now - rec["last_try"] < SLOW_EVERY
    )


def update_failing(
    state: dict[int, dict[str, pd.Timestamp]],
    ok: set[int],
    bad: set[int],
    now: pd.Timestamp,
) -> dict[int, dict[str, pd.Timestamp]]:
    """A good request clears a location; a failed one starts or extends its record."""
    out = {k: v for k, v in state.items() if k not in ok}
    for loc in bad - ok:
        out[loc] = {"since": state.get(loc, {}).get("since", now), "last_try": now}
    return out


def ist_hour(t: pd.Series) -> pd.Series:
    """IST clock hour of a reading stamp (UTC, no zone), as its label in UTC (no zone)."""
    return (pd.to_datetime(t) + pd.Timedelta(minutes=330)).dt.floor("h") - pd.Timedelta(
        minutes=330
    )


def drop_superseded_latest(readings: pd.DataFrame) -> pd.DataFrame:
    """Drop /latest values in any sensor-hour that holds a /measurements reading.

    So an hour is made of measured readings or of /latest values, never both.
    """
    kind = readings["kind"].fillna(MEASURED)
    hour = ist_hour(readings["reading_utc"])
    key = readings["sensor_id"].astype(str) + "|" + hour.astype(str)
    measured = set(key[kind == MEASURED])
    keep = (kind == MEASURED) | ~key.isin(measured)
    return readings[keep.to_numpy()]


def append_readings(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """All live readings, one row per sensor and timestamp (a refetched reading replaces).

    Rows without a `kind` are /measurements readings. A /latest value never replaces a
    measured reading, and measured readings drop the /latest values of their hour.
    """
    both = pd.concat([old, new], ignore_index=True)
    both["kind"] = both["kind"].fillna(MEASURED) if "kind" in both.columns else MEASURED
    # Same stamp twice: a measured reading wins over a /latest value, else the newest fetch.
    both = both.assign(_m=(both["kind"] == MEASURED).astype(int), _i=range(len(both)))
    both = both.sort_values(["_m", "_i"]).drop_duplicates(
        ["sensor_id", "reading_utc"], keep="last"
    )
    both = drop_superseded_latest(both.drop(columns=["_m", "_i"]))
    return both.sort_values(["sensor_id", "reading_utc"]).reset_index(drop=True)


def latest_fallback(
    newest: pd.DataFrame, sensors: pd.DataFrame, locations: set[int]
) -> pd.DataFrame:
    """/latest values of the given locations' sensors as readings with kind = "latest".

    `newest`: from fetch_latest; `sensors`: location_id, sensor_id, parameter, units (only
    the sensors we want, e.g. the AQI pollutants).
    """
    d = newest[
        newest["location_id"].isin(locations) & newest["latest_value"].notna()
    ].merge(sensors[["sensor_id", "parameter", "units"]], on="sensor_id")
    out = pd.DataFrame(
        {
            "location_id": d["location_id"].astype(int),
            "sensor_id": d["sensor_id"].astype(int),
            "parameter": d["parameter"],
            "raw_unit": d["units"],
            "raw_value": d["latest_value"].astype(float),
            "reading_utc": pd.to_datetime(d["newest_utc"]),
        },
        columns=RAW_COLUMNS,
    )
    return out.assign(kind=LATEST)


def pool_boundary_hours(history: pd.DataFrame, live: pd.DataFrame) -> pd.DataFrame:
    """Live hourly rows; an hour also in the history pools both sets of readings.

    Hourly means are means of in-range readings, so pooling = weighted by n_readings.
    """
    h = history.set_index(KEY)
    both = live.set_index(KEY).index.intersection(h.index)
    if len(both) == 0:
        return live
    out = live.set_index(KEY)
    hn = h.loc[both, "n_readings"].astype(int)
    ln = out.loc[both, "n_readings"].astype(int)
    total = hn + ln
    sums = h.loc[both, "value"].fillna(0) * hn + out.loc[both, "value"].fillna(0) * ln
    out.loc[both, "value"] = (sums / total.where(total > 0)).to_numpy()
    out.loc[both, "n_readings"] = total.astype("int8").to_numpy()
    out.loc[both, "n_rejected"] = (
        (
            h.loc[both, "n_rejected"].astype(int)
            + out.loc[both, "n_rejected"].astype(int)
        )
        .astype("int8")
        .to_numpy()
    )
    same = h.loc[both, "source"] == out.loc[both, "source"]
    out.loc[both, "source"] = out.loc[both, "source"].where(same, "mixed").to_numpy()
    return out.reset_index()


def open_hours(newest: pd.DataFrame) -> pd.Series:
    """Per station: the label of its newest hour if that hour is still incomplete.

    `newest`: station_id and t, the station's newest reading stamp (UTC, no zone). Stamps mark
    the start of 15 minutes, so an hour is complete once its hh:45 IST reading is in.
    """
    ist = pd.to_datetime(newest["t"]) + pd.Timedelta(minutes=330)
    label = (ist.dt.floor("h") - pd.Timedelta(minutes=330)).dt.tz_localize("UTC")
    incomplete = ist.dt.minute != 45
    return pd.Series(
        label[incomplete].to_numpy(),
        index=newest.loc[incomplete, "station_id"].to_numpy(),
    )


def drop_open_hours(df: pd.DataFrame, open_from: pd.Series) -> pd.DataFrame:
    """Rows from each station's incomplete newest hour on are left out."""
    if open_from.empty:
        return df.reset_index(drop=True)
    cut = df["station_id"].map(open_from)
    return df[cut.isna() | (df["time_utc"] < cut)].reset_index(drop=True)


def build_live_tables(
    readings: pd.DataFrame, history: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(live_hourly, aqi_live, live_stations) from all live readings + recent history."""
    cols = RAW_COLUMNS + (["kind"] if "kind" in readings.columns else [])
    con = readings_connection(readings[cols])
    live = hourly_means(con)
    live = pool_boundary_hours(history, live)

    # Flags and AQI on history (recent part) + live together, so they see context.
    columns = list(live.columns)
    start = live["time_utc"].min() - CONTEXT
    recent = history[history["time_utc"] >= start]
    recent = recent.merge(live[KEY], on=KEY, how="left", indicator=True)
    recent = recent[recent["_merge"] == "left_only"][columns]
    flagged = add_flags(pd.concat([recent, live], ignore_index=True))
    live_keys = live.set_index(KEY).index
    live_hourly = flagged[flagged.set_index(KEY).index.isin(live_keys)].reset_index(
        drop=True
    )

    aqi = compute_aqi(flagged)
    first_live = live.groupby("station_id")["time_utc"].min()
    aqi_live = aqi[aqi["time_utc"] >= aqi["station_id"].map(first_live)].reset_index(
        drop=True
    )

    newest = con.sql(
        "SELECT station_id, max(reading_utc) AS t FROM readings WHERE in_range GROUP BY ALL"
    ).df()
    open_from = open_hours(newest)
    live_hourly = drop_open_hours(live_hourly, open_from)
    aqi_live = drop_open_hours(aqi_live, open_from)
    live_stations = pd.DataFrame(
        {
            "station_id": newest["station_id"].astype("int32"),
            "last_reading_utc": pd.to_datetime(newest["t"]).dt.tz_localize("UTC"),
        }
    )
    return live_hourly, aqi_live, live_stations


# --------------------------------------------------------------------------- main


def write_atomic(df: pd.DataFrame, path: Path) -> None:
    """Write next to the target, then rename: the API never sees a half-written file."""
    tmp = path.with_suffix(".tmp.parquet")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def rebuild(readings: pd.DataFrame) -> None:
    """Live tables from all live readings (+ recent history), written atomically."""
    if readings.empty:
        log.info("no live readings yet")
        return

    history = pd.read_parquet(
        PROCESSED / "hourly.parquet",
        filters=[
            (
                "time_utc",
                ">=",
                readings["reading_utc"].min().tz_localize("UTC")
                - CONTEXT
                - pd.Timedelta(days=1),
            )
        ],
    )
    live_hourly, aqi_live, live_stations = build_live_tables(readings, history)
    write_atomic(live_hourly, PROCESSED / "live_hourly.parquet")
    write_atomic(aqi_live, PROCESSED / "aqi_live.parquet")
    write_atomic(live_stations, PROCESSED / "live_stations.parquet")
    log.info(
        "live tables: %d hourly rows (%s to %s), %d AQI rows; newest reading %s",
        len(live_hourly),
        live_hourly["time_utc"].min(),
        live_hourly["time_utc"].max(),
        len(aqi_live),
        live_stations["last_reading_utc"].max(),
    )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--all-parameters", action="store_true", help="also NO, NOx and weather sensors"
    )
    ap.add_argument(
        "--rebuild-only",
        action="store_true",
        help="no requests: rebuild the live tables from live_readings.parquet",
    )
    args = ap.parse_args(argv)
    load_dotenv(ROOT / ".env")
    if args.rebuild_only:
        rebuild(pd.read_parquet(PROCESSED / "live_readings.parquet"))
        return

    stations = pd.read_parquet(PROCESSED / "stations.parquet")
    sensors = pd.read_csv(PROCESSED / "ap_sensors.csv")
    if not args.all_parameters:
        sensors = sensors[sensors["parameter"].isin(AQI_PARAMETERS)]
    locations = pd.read_csv(PROCESSED / "ap_stations.csv")["location_id"].tolist()
    readings_path = PROCESSED / "live_readings.parquet"
    old = (
        pd.read_parquet(readings_path)
        if readings_path.exists()
        else pd.DataFrame(columns=RAW_COLUMNS)
    )

    run_dir = RAW_LIVE / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with client_from_env() as client:
        newest = fetch_latest(client, locations, run_dir)
        todo = sensors.merge(newest[["sensor_id", "newest_utc"]], on="sensor_id")
        todo["since"] = todo["sensor_id"].map(held_until(sensors, stations, old))
        todo["since"] = todo["since"].fillna(todo["newest_utc"] - MAX_BACKFILL)
        todo["since"] = (
            todo[["since"]].assign(cap=todo["newest_utc"] - MAX_BACKFILL).max(axis=1)
        )
        todo = todo[todo["newest_utc"] > todo["since"]]
        unknown = set(newest["sensor_id"]) - set(
            pd.read_csv(PROCESSED / "ap_sensors.csv")["sensor_id"]
        )
        if unknown:
            log.warning(
                "sensors not in ap_sensors.csv (re-run pipeline.openaq_stations): %s",
                sorted(unknown),
            )
        log.info(
            "%d locations checked; %d sensors have new data", len(locations), len(todo)
        )
        rows, failed, bad_locations, good_locations = [], [], set(), set()
        failing, now = load_failing(), pd.Timestamp.now(tz="UTC")
        for loc in sorted(set(todo["location_id"])):
            rec = failing.get(loc)
            if slowed(rec, now):
                log.warning(
                    "location %d failing since %s (>= %d days): checked once a day, "
                    "next check after %s",
                    loc,
                    f"{rec['since']:%Y-%m-%d %H:%M} UTC",
                    SLOW_AFTER.days,
                    f"{rec['last_try'] + SLOW_EVERY:%Y-%m-%d %H:%M} UTC",
                )
        todo = todo[
            ~todo["location_id"]
            .map(lambda loc: slowed(failing.get(loc), now))
            .astype(bool)
        ]
        for t in todo.itertuples():
            # OpenAQ sometimes fails for every sensor of a location (HTTP 500, seen Oct 2026
            # for the stations added in Jul 2026); after one failure skip the location's
            # other sensors in this run instead of spending ~1 min of retries on each.
            if t.location_id in bad_locations:
                failed.append(t.sensor_id)
                continue
            try:
                got = fetch_measurements(
                    client, t.sensor_id, t.location_id, t.since, t.newest_utc, run_dir
                )
            except (RuntimeError, httpx.HTTPError) as exc:
                # One bad sensor must not cost the whole run; it is tried again next time.
                log.warning(
                    "  sensor %d (%s, location %d) failed: %s; skipping this location",
                    t.sensor_id,
                    t.parameter,
                    t.location_id,
                    exc,
                )
                failed.append(t.sensor_id)
                bad_locations.add(t.location_id)
                continue
            good_locations.add(t.location_id)
            log.info(
                "  sensor %d (%s, location %d): %d readings after %s",
                t.sensor_id,
                t.parameter,
                t.location_id,
                len(got),
                t.since,
            )
            rows.extend(got)

    still_failing = update_failing(failing, good_locations, bad_locations, now)
    save_failing(still_failing)
    new = pd.DataFrame(rows, columns=RAW_COLUMNS)
    new["reading_utc"] = pd.to_datetime(new["reading_utc"])
    fetched = pd.Timestamp.now(tz="UTC")
    readings = append_readings(old, new.assign(kind=MEASURED, fetched_at_utc=fetched))
    fallback = latest_fallback(newest, sensors, set(still_failing))
    if len(fallback):
        before = len(readings)
        readings = append_readings(readings, fallback.assign(fetched_at_utc=fetched))
        log.info(
            "fallback: %d /latest values for failing locations %s, %d kept "
            "(hours with measured readings are left alone)",
            len(fallback),
            sorted(set(fallback["location_id"])),
            len(readings) - before,
        )
    write_atomic(readings, readings_path)
    log.info("live readings: %d new, %d in total", len(new), len(readings))
    if failed:
        log.warning("%d sensors failed, tried again next run: %s", len(failed), failed)
    rebuild(readings)


if __name__ == "__main__":
    setup_logging()
    main()
