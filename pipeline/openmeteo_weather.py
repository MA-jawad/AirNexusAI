"""Hourly weather history from Open-Meteo's Historical Weather API (ERA5), Jun 2016 to now.

For (a) the 20 station locations and (b) a 0.25° grid over AP (ERA5's own grid points
inside AP or within about 13 km of it: 277 points). Model features for later; see
docs/weather_openmeteo.md for the source, terms and attribution.

Free, non-commercial use (Open-Meteo terms): < 10,000 calls a day, 5,000 an hour, 600 a
minute. Calls are weighted: one location with up to 10 variables and up to 14 days counts as
one call, so a location-year counts about 26. This script stays below DAILY_BUDGET,
HOURLY_BUDGET and MINUTE_BUDGET over rolling windows, with a ledger of every request
(data/raw/openmeteo/ledger.csv), so restarts don't reset the count. The whole history
(about 80,000 weighted calls) takes about ten days; the stations come first (a few hours).

Resumable: one request = up to BATCH locations x one calendar year, saved gzipped under
data/raw/openmeteo/<set>/<set>_b<batch>_<year>.json.gz with the fetch time, URL and
parameters. A chunk whose file exists is skipped. With --update, current-year chunks that
end before the newest available day are fetched again.

Clean Parquet in data/processed/weather/ (built after a set is complete, or with --clean):
- <set>_locations.parquet: id (station_id or grid point), requested lat/lon, the ERA5 cell
  Open-Meteo used (lat, lon, elevation);
- <set>_hourly_<year>.parquet: id, time_utc, the VARIABLES (float32).

Run from the project root:
    .venv/bin/python -m pipeline.openmeteo_weather                  # stations, then grid
    .venv/bin/python -m pipeline.openmeteo_weather --set stations
    .venv/bin/python -m pipeline.openmeteo_weather --clean          # Parquet from what exists
"""

import argparse
import gzip
import json
import logging
import math
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import h3
import httpx
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "openmeteo"
OUT_DIR = ROOT / "data" / "processed" / "weather"
LEDGER = RAW_DIR / "ledger.csv"
LOG_FILE = ROOT / "data" / "logs" / "openmeteo_weather.log"

URL = "https://archive-api.open-meteo.com/v1/archive"
MODEL = (
    "era5"  # one consistent reanalysis for 2016-2026, 0.25°, with boundary layer height
)
VARIABLES = [
    "temperature_2m",  # °C
    "relative_humidity_2m",  # %
    "precipitation",  # mm, sum over the hour before the time stamp
    "pressure_msl",  # hPa
    "surface_pressure",  # hPa
    "wind_speed_10m",  # m/s (wind_speed_unit=ms)
    "wind_direction_10m",  # degrees, where the wind comes from
    "boundary_layer_height",  # m
    "shortwave_radiation",  # W/m², mean over the hour before
    "cloud_cover",  # %
]  # 10 variables = weight 1 per location and 14 days
FIRST_DAY = date(2016, 6, 1)
ERA5_DELAY_DAYS = 7  # ERA5 arrives with about 5 days' delay; keep a margin
GRID_STEP = 0.25  # ERA5's grid
GRID_BUFFER_K = 2  # H3 res-6 rings around AP (about 13 km)
BATCH = 10  # locations per request

DAILY_BUDGET = 8000  # weighted calls; the limit is 10,000 (headroom for other uses)
HOURLY_BUDGET = 4000  # limit 5,000
MINUTE_BUDGET = 500  # limit 600
# Left free by the backfill for the live loop's own requests (station forecast weather, wind
# grid, map weather, CAMS: < 1,000 a day). Without it the forecast stopped for 2 days while
# the grid backfill ran (28-29 Oct 2026).
LIVE_RESERVE = {60: 50, 3600: 200, 86400: 1000}

log = logging.getLogger("openmeteo_weather")


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for handler in (logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


# ---------------------------------------------------------------------------- locations


def station_locations() -> pd.DataFrame:
    st = pd.read_parquet(ROOT / "data" / "processed" / "stations.parquet")
    return pd.DataFrame(
        {"id": st["station_id"], "lat": st["latitude"], "lon": st["longitude"]}
    ).sort_values("id", ignore_index=True)


def grid_locations() -> pd.DataFrame:
    """ERA5 grid points (0.25°) whose H3 res-6 cell is in AP or within GRID_BUFFER_K rings."""
    from ml.idw import H3_RES, ap_grid

    _, cells, clat, clon = ap_grid()
    near = set().union(*(h3.grid_disk(c, GRID_BUFFER_K) for c in cells))
    lats = np.arange(
        math.floor(clat.min() / GRID_STEP) * GRID_STEP,
        clat.max() + GRID_STEP,
        GRID_STEP,
    )
    lons = np.arange(
        math.floor(clon.min() / GRID_STEP) * GRID_STEP,
        clon.max() + GRID_STEP,
        GRID_STEP,
    )
    pts = [
        (round(la, 2), round(lo, 2))
        for la in lats[::-1]
        for lo in lons
        if h3.latlng_to_cell(la, lo, H3_RES) in near
    ]
    return pd.DataFrame(
        {"id": range(len(pts)), "lat": [p[0] for p in pts], "lon": [p[1] for p in pts]}
    )


SETS = {"stations": station_locations, "grid": grid_locations}
# Stations: the ERA5 land cell nearest in elevation (Open-Meteo's default), so coastal
# stations don't get a sea cell. Grid: exactly the ERA5 grid point.
CELL_SELECTION = {"stations": "land", "grid": "nearest"}


# ---------------------------------------------------------------------------- budget


def weight(n_locations: int, start: date, end: date) -> float:
    """Open-Meteo's call weight: per location, x(variables / 10), x(days / 14), each >= 1."""
    days = (end - start).days + 1
    return n_locations * max(1.0, len(VARIABLES) / 10) * max(1.0, days / 14)


class Budget:
    """Rolling-window budget over the ledger of past requests (survives restarts)."""

    WINDOWS = ((60, MINUTE_BUDGET), (3600, HOURLY_BUDGET), (86400, DAILY_BUDGET))

    def __init__(self, ledger: Path = LEDGER, reserve: dict[int, float] | None = None):
        self.ledger = ledger
        self.reserve = reserve or {}
        self.spent: list[tuple[float, float]] = []
        if ledger.exists():
            for line in ledger.read_text().splitlines()[1:]:
                t, w = line.split(",")[:2]
                self.spent.append((datetime.fromisoformat(t).timestamp(), float(w)))

    def wait_for(self, w: float, now: float | None = None) -> float:
        """Seconds to wait until `w` more fits into every window (0 = now)."""
        now = time.time() if now is None else now
        wait = 0.0
        for seconds, limit in self.WINDOWS:
            limit -= self.reserve.get(seconds, 0)
            recent = sorted((t, x) for t, x in self.spent if t > now - seconds)
            used = sum(x for _, x in recent)
            for t, x in recent:  # oldest first: wait until enough has expired
                if used + w <= limit:
                    break
                used -= x
                wait = max(wait, t + seconds - now + 1)
        return wait

    def record(self, w: float, what: str) -> None:
        now = time.time()
        self.spent.append((now, w))
        new = not self.ledger.exists()
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger.open("a") as f:
            if new:
                f.write("time_utc,weight,request\n")
            f.write(f"{datetime.fromtimestamp(now, UTC).isoformat()},{w:.2f},{what}\n")


# ---------------------------------------------------------------------------- fetching


def chunks(set_name: str, locs: pd.DataFrame, last_day: date) -> list[dict]:
    out = []
    for b in range(0, len(locs), BATCH):
        part = locs.iloc[b : b + BATCH]
        for year in range(FIRST_DAY.year, last_day.year + 1):
            start = max(FIRST_DAY, date(year, 1, 1))
            end = min(last_day, date(year, 12, 31))
            out.append(
                {
                    "set": set_name,
                    "batch": b // BATCH,
                    "year": year,
                    "start": start,
                    "end": end,
                    "locations": part,
                    "path": RAW_DIR
                    / set_name
                    / f"{set_name}_b{b // BATCH:02d}_{year}.json.gz",
                }
            )
    return out


def is_done(chunk: dict, update: bool) -> bool:
    path = chunk["path"]
    if not path.exists():
        return False
    if not update or chunk["year"] != chunk["end"].year:
        return True
    with gzip.open(path, "rt") as f:
        stored_end = date.fromisoformat(json.load(f)["params"]["end_date"])
    return stored_end >= chunk["end"]


def params_for(chunk: dict) -> dict:
    locs = chunk["locations"]
    return {
        "latitude": ",".join(f"{x:.4f}" for x in locs["lat"]),
        "longitude": ",".join(f"{x:.4f}" for x in locs["lon"]),
        "start_date": chunk["start"].isoformat(),
        "end_date": chunk["end"].isoformat(),
        "hourly": ",".join(VARIABLES),
        "models": MODEL,
        "wind_speed_unit": "ms",
        "timezone": "GMT",
        "cell_selection": CELL_SELECTION[chunk["set"]],
    }


def fetch_chunk(client: httpx.Client, chunk: dict, budget: Budget) -> None:
    w = weight(len(chunk["locations"]), chunk["start"], chunk["end"])
    params = params_for(chunk)
    for attempt in range(8):
        wait = budget.wait_for(w)
        if wait > 0:
            log.info(
                "budget: waiting %.0f min before %s", wait / 60, chunk["path"].name
            )
            time.sleep(wait)
        budget.record(w, chunk["path"].name)
        try:
            resp = client.get(URL, params=params, timeout=300)
        except httpx.HTTPError as exc:
            log.warning("  %s: %s; retrying", chunk["path"].name, exc)
            time.sleep(min(60 * 2**attempt, 3600))
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            pause = 600 if resp.status_code == 429 else min(60 * 2**attempt, 3600)
            log.warning(
                "  %s: HTTP %d %s; waiting %d s",
                chunk["path"].name,
                resp.status_code,
                resp.text[:200],
                pause,
            )
            time.sleep(pause)
            continue
        resp.raise_for_status()
        body = resp.json()
        body = body if isinstance(body, list) else [body]
        if len(body) != len(chunk["locations"]):
            raise RuntimeError(f"{chunk['path'].name}: {len(body)} locations returned")
        record = {
            "fetched_at_utc": datetime.now(UTC).isoformat(),
            "url": URL,
            "params": params,
            "weight": round(w, 2),
            "ids": chunk["locations"]["id"].tolist(),
            "response": body,
        }
        chunk["path"].parent.mkdir(parents=True, exist_ok=True)
        tmp = chunk["path"].with_suffix(".tmp")
        with gzip.open(tmp, "wt") as f:
            json.dump(record, f)
        tmp.replace(chunk["path"])
        log.info("  saved %s (weight %.0f)", chunk["path"].name, w)
        return
    raise RuntimeError(f"{chunk['path'].name}: gave up after 8 attempts")


# ---------------------------------------------------------------------------- cleaning


def clean(set_name: str, out_dir: Path = OUT_DIR) -> None:
    """Raw chunks of one set -> <set>_locations.parquet and <set>_hourly_<year>.parquet."""
    files = sorted((RAW_DIR / set_name).glob(f"{set_name}_b*_*.json.gz"))
    if not files:
        log.info("clean %s: no raw files yet", set_name)
        return
    out_dir.mkdir(parents=True, exist_ok=True)
    locations, years = {}, {}
    for path in files:
        with gzip.open(path, "rt") as f:
            rec = json.load(f)
        year = int(path.stem.split("_")[-1].split(".")[0])
        lats = [float(x) for x in rec["params"]["latitude"].split(",")]
        lons = [float(x) for x in rec["params"]["longitude"].split(",")]
        for i, body in enumerate(rec["response"]):
            loc_id = rec["ids"][i]
            locations[loc_id] = {
                "id": loc_id,
                "lat": lats[i],
                "lon": lons[i],
                "era5_lat": body["latitude"],
                "era5_lon": body["longitude"],
                "elevation_m": body["elevation"],
            }
            h = body["hourly"]
            df = pd.DataFrame({v: np.asarray(h[v], dtype="float32") for v in VARIABLES})
            df.insert(0, "time_utc", pd.to_datetime(h["time"]).tz_localize("UTC"))
            df.insert(0, "id", np.int64(loc_id))
            years.setdefault(year, []).append(df)
    pd.DataFrame(locations.values()).sort_values("id").to_parquet(
        out_dir / f"{set_name}_locations.parquet", index=False
    )
    for year, parts in sorted(years.items()):
        df = pd.concat(parts).sort_values(["id", "time_utc"])
        df.to_parquet(
            out_dir / f"{set_name}_hourly_{year}.parquet",
            index=False,
            compression="zstd",
        )
        log.info(
            "clean %s %d: %d locations, %d rows, %.1f %% missing values",
            set_name,
            year,
            df["id"].nunique(),
            len(df),
            100 * df[VARIABLES].isna().to_numpy().mean(),
        )


# ---------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", choices=["stations", "grid", "all"], default="all")
    ap.add_argument(
        "--update", action="store_true", help="refetch stale current-year chunks"
    )
    ap.add_argument(
        "--clean", action="store_true", help="only build Parquet from raw files"
    )
    ap.add_argument(
        "--last-day", type=date.fromisoformat, help="default: today - 7 days"
    )
    args = ap.parse_args(argv)
    sets = ["stations", "grid"] if args.set == "all" else [args.set]
    if args.clean:
        for s in sets:
            clean(s)
        return

    last_day = args.last_day or (
        datetime.now(UTC).date() - timedelta(days=ERA5_DELAY_DAYS)
    )
    budget = Budget(reserve=LIVE_RESERVE)
    with httpx.Client(
        headers={"User-Agent": "ap-air-quality (open-source student project)"}
    ) as client:
        for s in sets:
            locs = SETS[s]()
            todo = [c for c in chunks(s, locs, last_day) if not is_done(c, args.update)]
            total = sum(weight(len(c["locations"]), c["start"], c["end"]) for c in todo)
            log.info(
                "%s: %d locations, %s to %s; %d chunks to fetch (weight %.0f)",
                s, len(locs), FIRST_DAY, last_day, len(todo), total,
            )  # fmt: skip
            for c in todo:
                fetch_chunk(client, c, budget)
            clean(s)
    log.info("done")


if __name__ == "__main__":
    setup_logging()
    main()
