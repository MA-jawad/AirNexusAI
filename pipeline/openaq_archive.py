"""Download the OpenAQ AWS archive (raw 15-min readings) for all AP stations.

Flow: list s3://openaq-data-archive/records/csv.gz/locationid=<id>/ (no sign-in) -> save the
listing as raw JSON -> download every day file untouched to
data/raw/openaq/history/locationid=<id>/year=YYYY/month=MM/location-<id>-YYYYMMDD.csv.gz
-> write data/processed/history_inventory.csv (day files per location and month) and print a
gap summary per station.

Each day file holds ALL parameters of one location for one IST day, so one pass covers
pollutants and weather. Files already on disk with the right size are skipped, so the script
can be stopped and re-run at any time. Nothing is cleaned or converted here.

Run from the project root:
    .venv/bin/python -m pipeline.openaq_archive               # list + download + inventory
    .venv/bin/python -m pipeline.openaq_archive --list-only   # listing + inventory only
    .venv/bin/python -m pipeline.openaq_archive --locations 5609 5628
"""

import argparse
import json
import logging
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import boto3
import pandas as pd
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

DOWNLOAD_ERRORS = (BotoCoreError, ClientError, OSError)

ROOT = Path(__file__).resolve().parent.parent
STATIONS_CSV = ROOT / "data" / "processed" / "ap_stations.csv"
HISTORY_DIR = ROOT / "data" / "raw" / "openaq" / "history"
LISTING_DIR = HISTORY_DIR / "_listings"
INVENTORY_CSV = ROOT / "data" / "processed" / "history_inventory.csv"
LOG_FILE = ROOT / "data" / "logs" / "openaq_archive.log"

BUCKET = "openaq-data-archive"
PREFIX = "records/csv.gz/"
# Long-history stations first; the rest follow in order of first reading.
PRIORITY = [5609, 5628, 5649, 5596, 358456]
MAX_ATTEMPTS = 5
PROGRESS_EVERY = 200

log = logging.getLogger("openaq_archive")


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for handler in (logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def s3_client():
    cfg = Config(
        signature_version=UNSIGNED,
        retries={"max_attempts": 10, "mode": "adaptive"},
        max_pool_connections=16,
    )
    return boto3.client("s3", region_name="us-east-1", config=cfg)


def location_order(ids: list[int], stations: pd.DataFrame) -> list[int]:
    first = stations.set_index("location_id")["first_utc"]
    rest = sorted((i for i in ids if i not in PRIORITY), key=lambda i: first.get(i, ""))
    return [i for i in PRIORITY if i in ids] + rest


def list_location(s3, location_id: int) -> list[dict]:
    """All day files that exist for one location, saved as a raw listing JSON."""
    prefix = f"{PREFIX}locationid={location_id}/"
    objects = []
    for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=BUCKET, Prefix=prefix
    ):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith(".csv.gz"):
                objects.append(
                    {
                        "key": obj["Key"],
                        "size": obj["Size"],
                        "etag": obj["ETag"].strip('"'),
                        "last_modified": obj["LastModified"].isoformat(),
                    }
                )
    fetched_at = datetime.now(timezone.utc)
    LISTING_DIR.mkdir(parents=True, exist_ok=True)
    out = LISTING_DIR / f"location-{location_id}_{fetched_at:%Y%m%dT%H%M%SZ}.json"
    out.write_text(
        json.dumps(
            {
                "fetched_at_utc": fetched_at.isoformat(),
                "bucket": BUCKET,
                "prefix": prefix,
                "objects": objects,
            }
        )
    )
    return objects


def local_path(key: str) -> Path:
    return HISTORY_DIR / key.removeprefix(PREFIX)


def is_done(obj: dict) -> bool:
    path = local_path(obj["key"])
    return path.exists() and path.stat().st_size == obj["size"]


def download(s3, obj: dict) -> None:
    """Download one file via a .part file, retrying with exponential backoff."""
    path = local_path(obj["key"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            s3.download_file(BUCKET, obj["key"], str(tmp))
            if tmp.stat().st_size != obj["size"]:
                raise OSError(f"size {tmp.stat().st_size} != expected {obj['size']}")
            os.replace(tmp, path)  # only complete files get the final name
            return
        except DOWNLOAD_ERRORS as exc:
            if attempt == MAX_ATTEMPTS:
                tmp.unlink(missing_ok=True)
                raise
            wait = 2**attempt
            log.warning(
                "%s: %r; retry %d/%d in %ds",
                obj["key"],
                exc,
                attempt,
                MAX_ATTEMPTS,
                wait,
            )
            time.sleep(wait)


def download_location(
    s3, location_id: int, objects: list[dict], workers: int
) -> list[str]:
    """Download missing files for one location; return keys that failed."""
    todo = [o for o in objects if not is_done(o)]
    log.info(
        "location %d: %d files listed, %d already on disk, %d to download",
        location_id,
        len(objects),
        len(objects) - len(todo),
        len(todo),
    )
    failed: list[str] = []
    done = 0
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download, s3, o): o["key"] for o in todo}
        for fut in as_completed(futures):
            try:
                fut.result()
            except DOWNLOAD_ERRORS as exc:
                failed.append(futures[fut])
                log.error("FAILED %s: %r", futures[fut], exc)
            done += 1
            if done % PROGRESS_EVERY == 0 or done == len(todo):
                rate = done / max(time.monotonic() - t0, 1e-6)
                log.info(
                    "location %d: %d/%d (%.1f files/s)",
                    location_id,
                    done,
                    len(todo),
                    rate,
                )
    return failed


def inventory(listings: dict[int, list[dict]], stations: pd.DataFrame) -> pd.DataFrame:
    """Day files per location and month, including empty months inside the date range."""
    rows = []
    for location_id, objects in listings.items():
        if not objects:
            continue
        files = pd.DataFrame(
            {
                "day": pd.to_datetime(
                    [
                        o["key"].rsplit("-", 1)[-1].removesuffix(".csv.gz")
                        for o in objects
                    ],
                    format="%Y%m%d",
                ),
                "on_disk": [is_done(o) for o in objects],
            }
        )
        per_month = files.groupby(files["day"].dt.to_period("M")).agg(
            day_files=("day", "size"), on_disk=("on_disk", "sum")
        )
        months = pd.period_range(per_month.index.min(), per_month.index.max(), freq="M")
        per_month = per_month.reindex(months, fill_value=0)
        for m, r in per_month.iterrows():
            rows.append(
                {
                    "location_id": location_id,
                    "month": str(m),
                    "day_files": int(r.day_files),
                    "days_in_month": m.days_in_month,
                    "on_disk": int(r.on_disk),
                }
            )
    inv = pd.DataFrame(rows)
    names = stations.set_index("location_id")[["city", "station"]]
    inv = inv.join(names, on="location_id")
    inv["pct_days"] = (100 * inv["day_files"] / inv["days_in_month"]).round(1)
    cols = [
        "location_id",
        "city",
        "station",
        "month",
        "day_files",
        "days_in_month",
        "pct_days",
        "on_disk",
    ]
    return inv[cols]


def month_runs(months: list[str]) -> list[str]:
    """['2023-01','2023-02','2023-05'] -> ['2023-01..2023-02', '2023-05']"""
    if not months:
        return []
    periods = [pd.Period(m, "M") for m in months]
    runs, start, prev = [], periods[0], periods[0]
    for p in periods[1:]:
        if p != prev + 1:
            runs.append(f"{start}..{prev}" if start != prev else str(start))
            start = p
        prev = p
    runs.append(f"{start}..{prev}" if start != prev else str(start))
    return runs


def gap_summary(inv: pd.DataFrame) -> None:
    print("\nGap summary (months with no day files; 'thin' = 1-14 day files)")
    for location_id, g in inv.groupby("location_id", sort=False):
        missing = month_runs(g.loc[g.day_files == 0, "month"].tolist())
        thin = month_runs(
            g.loc[(g.day_files > 0) & (g.day_files < 15), "month"].tolist()
        )
        print(
            f"{location_id:>8} {g.city.iloc[0]:<18} {g.month.iloc[0]}..{g.month.iloc[-1]}"
            f"  {g.day_files.sum():>5} day files ({g.on_disk.sum()} on disk)"
        )
        if missing:
            print(f"{'':>10}missing: {', '.join(missing)}")
        if thin:
            print(f"{'':>10}thin:    {', '.join(thin)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--locations", type=int, nargs="*", help="only these location IDs")
    ap.add_argument(
        "--list-only", action="store_true", help="list + inventory, no downloads"
    )
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    setup_logging()
    stations = pd.read_csv(STATIONS_CSV)
    ids = args.locations or stations["location_id"].tolist()
    ids = location_order(ids, stations)
    log.info(
        "start: %d locations, list_only=%s, workers=%d",
        len(ids),
        args.list_only,
        args.workers,
    )

    s3 = s3_client()
    listings: dict[int, list[dict]] = {}
    failed: list[str] = []
    for location_id in ids:
        listings[location_id] = list_location(s3, location_id)
        if not args.list_only:
            failed += download_location(
                s3, location_id, listings[location_id], args.workers
            )
        else:
            log.info(
                "location %d: %d files listed", location_id, len(listings[location_id])
            )

    inv = inventory(listings, stations)
    if args.locations:  # partial run: don't overwrite the full inventory
        out = INVENTORY_CSV.with_name("history_inventory_partial.csv")
    else:
        out = INVENTORY_CSV
    out.parent.mkdir(parents=True, exist_ok=True)
    inv.to_csv(out, index=False)
    log.info("inventory written: %s (%d rows)", out.relative_to(ROOT), len(inv))
    gap_summary(inv)

    if failed:
        log.error("%d files failed; re-run the same command to retry them", len(failed))
        return 1
    log.info("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
