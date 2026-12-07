"""NASA FIRMS active fires (VIIRS 375 m) over the AP bounding box.

Source: the FIRMS area API, https://firms.modaps.eosdis.nasa.gov/api/area/ (MAP_KEY in .env
as FIRMS_MAP_KEY; limit 5,000 transactions per 10 minutes, one request = one transaction).
- Satellites: VIIRS on NOAA-20, NOAA-21 and Suomi NPP (SNPP stops on 2 Nov 2026). Each
  overpass is its own detection, so a fire seen by two satellites appears twice.
- Products per day: near real time (…_NRT) where FIRMS has it, else the standard archive
  (…_SP, about 3 months behind); NOAA-21 has NRT only (since Jan 2024). The ranges come from
  FIRMS's data_availability API.
- Requests cover at most 5 days (the API's limit); the box is AP's limits with BBOX, so fires
  just across the borders are kept too (in_ap says whether the fire's H3 cell is an AP cell).

Raw answers: data/raw/firms/<product>_<first day>_<days>d_<fetched>.csv (never edited).
Table: data/processed/fires.parquet: date (IST day), acq_utc, lat, lon, frp (MW), confidence
(VIIRS: l/n/h = low, nominal, high), bright_ti4 (K), satellite, product, daynight, in_ap.

Run from the project root:
    .venv/bin/python -m pipeline.firms --backfill 30         # the last 30 days
    .venv/bin/python -m pipeline.firms --start 2026-01-25 --end 2026-02-02
    .venv/bin/python -m pipeline.firms --recent              # last 2 days, at most every 6 h (live loop)
"""

import argparse
import io
import logging
import os
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import h3
import httpx
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "firms"
OUT = ROOT / "data" / "processed" / "fires.parquet"
STAMP = RAW / "last_recent_fetch.txt"
API = "https://firms.modaps.eosdis.nasa.gov/api"
BBOX = (76.7, 12.6, 84.8, 19.2)  # west, south, east, north
MAX_DAYS = 5
RECENT_EVERY = timedelta(hours=6)
SATELLITES = {  # satellite -> (NRT product, archive product or None)
    "NOAA-20": ("VIIRS_NOAA20_NRT", "VIIRS_NOAA20_SP"),
    "NOAA-21": ("VIIRS_NOAA21_NRT", None),
    "Suomi NPP": ("VIIRS_SNPP_NRT", "VIIRS_SNPP_SP"),
}
COLUMNS = ["date", "acq_utc", "lat", "lon", "frp", "confidence", "bright_ti4",
           "satellite", "product", "daynight", "in_ap"]  # fmt: skip

log = logging.getLogger("firms")


def map_key() -> str:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    key = os.getenv("FIRMS_MAP_KEY", "")
    if not key or key.startswith("your-"):
        raise SystemExit("FIRMS_MAP_KEY is not set in .env")
    return key


def get(client: httpx.Client, url: str, what: str) -> str:
    """GET without ever showing the URL (it holds the MAP_KEY) in errors or logs."""
    try:
        r = client.get(url)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"FIRMS {what}: {type(exc).__name__}") from None
    if r.status_code != 200:
        raise RuntimeError(f"FIRMS {what}: HTTP {r.status_code}")
    return r.text


def availability(client: httpx.Client, key: str) -> dict[str, tuple[date, date]]:
    text = get(client, f"{API}/data_availability/csv/{key}/ALL", "data availability")
    if not text.startswith("data_id"):
        raise RuntimeError(f"FIRMS data availability: {text.strip()[:80]}")
    df = pd.read_csv(io.StringIO(text))
    return {
        row.data_id: (
            date.fromisoformat(row.min_date),
            date.fromisoformat(row.max_date),
        )
        for row in df.itertuples()
    }


def plan(first: date, last: date, avail: dict) -> list[tuple[str, str, date, int]]:
    """(satellite, product, start day, days) requests covering first..last for every
    satellite: NRT for the days it has, else the archive; at most MAX_DAYS per request."""
    out = []
    for sat, (nrt, sp) in SATELLITES.items():
        day = first
        while day <= last:
            product = None
            for p in (nrt, sp):
                if p and p in avail and avail[p][0] <= day <= avail[p][1]:
                    product = p
                    break
            if product is None:
                day += timedelta(days=1)
                continue
            end = min(last, avail[product][1], day + timedelta(days=MAX_DAYS - 1))
            n = (end - day).days + 1
            out.append((sat, product, day, n))
            day = end + timedelta(days=1)
    return out


def parse(text: str, satellite: str, product: str) -> pd.DataFrame:
    """One FIRMS CSV answer -> table rows (empty answer = no fires)."""
    if not text.strip() or not text.lstrip().startswith("latitude"):
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(io.StringIO(text))
    if df.empty:
        return pd.DataFrame(columns=COLUMNS)
    t = df["acq_time"].astype(int).astype(str).str.zfill(4)
    acq = pd.to_datetime(df["acq_date"] + " " + t.str[:2] + ":" + t.str[2:], utc=True)
    return pd.DataFrame({
        "date": acq.dt.tz_convert("Asia/Kolkata").dt.date,
        "acq_utc": acq,
        "lat": df["latitude"].astype(float),
        "lon": df["longitude"].astype(float),
        "frp": df["frp"].astype(float),
        "confidence": df["confidence"].astype(str),
        "bright_ti4": df.get("bright_ti4", pd.Series(float("nan"), index=df.index)).astype(float),
        "satellite": satellite,
        "product": product,
        "daynight": df.get("daynight", pd.Series("", index=df.index)).astype(str),
        "in_ap": False,
    })  # fmt: skip


def mark_in_ap(df: pd.DataFrame, cells_file: Path) -> pd.DataFrame:
    if df.empty or not cells_file.exists():
        return df
    ap = set(pd.read_parquet(cells_file, columns=["h3"])["h3"])
    res = h3.get_resolution(next(iter(ap)))
    return df.assign(
        in_ap=[h3.latlng_to_cell(a, b, res) in ap for a, b in zip(df["lat"], df["lon"])]
    )


def merge(new: pd.DataFrame, out: Path = OUT) -> pd.DataFrame:
    """Add to the table; a detection is one satellite, time and place."""
    old = pd.read_parquet(out) if out.exists() else pd.DataFrame(columns=COLUMNS)
    parts = [d for d in (old, new) if len(d)]
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=COLUMNS)
    df = df.drop_duplicates(["satellite", "acq_utc", "lat", "lon"], keep="last")
    df = df.sort_values(["acq_utc", "lat", "lon"]).reset_index(drop=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out, index=False)
    return df


def fetch(first: date, last: date, client: httpx.Client | None = None, key: str | None = None,
          raw: Path = RAW, out: Path = OUT) -> pd.DataFrame:  # fmt: skip
    """Fetch first..last (UTC acquisition days, as FIRMS counts them), save raw, merge."""
    key = key or map_key()
    quiet_http_logs()
    client = client or httpx.Client(timeout=120)
    avail = availability(client, key)
    requests = plan(first, last, avail)
    raw.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    area = ",".join(str(x) for x in BBOX)
    frames = []
    for sat, product, start, days in requests:
        what = f"{product} {start} +{days}d"
        text = get(
            client,
            f"{API}/area/csv/{key}/{product}/{area}/{days}/{start.isoformat()}",
            what,
        )
        (raw / f"{product}_{start}_{days}d_{stamp}.csv").write_text(text)
        if text.strip() and not text.lstrip().startswith("latitude"):
            log.warning("%s: unexpected answer: %s", what, text.strip()[:80])
        rows = parse(text, sat, product)
        log.info("%s %s +%dd: %d detections", product, start, days, len(rows))
        frames.append(rows)
    new = (
        pd.concat([f for f in frames if len(f)], ignore_index=True)
        if any(len(f) for f in frames)
        else pd.DataFrame(columns=COLUMNS)
    )
    new = mark_in_ap(new, ROOT / "data" / "processed" / "grid_cells.parquet")
    table = merge(new, out)
    log.info("%d requests, %d new detections (%d in AP); table: %d rows, %s to %s",
             len(requests), len(new), int(new["in_ap"].sum()) if len(new) else 0, len(table),
             table["date"].min() if len(table) else "-", table["date"].max() if len(table) else "-")  # fmt: skip
    return table


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--backfill", type=int, metavar="DAYS", help="the last DAYS days up to today"
    )
    ap.add_argument("--start", type=date.fromisoformat)
    ap.add_argument("--end", type=date.fromisoformat)
    ap.add_argument(
        "--recent",
        action="store_true",
        help="last 2 days, if not fetched in the last 6 h",
    )
    args = ap.parse_args(argv)
    today = datetime.now(UTC).date()
    if args.recent:
        if (
            STAMP.exists()
            and datetime.now(UTC) - datetime.fromisoformat(STAMP.read_text().strip())
            < RECENT_EVERY
        ):
            log.info("fetched less than %s ago: nothing to do", RECENT_EVERY)
            return
        fetch(today - timedelta(days=1), today)
        STAMP.write_text(datetime.now(UTC).isoformat())
    elif args.backfill:
        fetch(today - timedelta(days=args.backfill - 1), today)
    elif args.start:
        fetch(args.start, args.end or args.start)
    else:
        ap.error("give --backfill, --start or --recent")


def quiet_http_logs() -> None:
    """httpx logs every request URL at INFO, and FIRMS URLs hold the MAP_KEY."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


if __name__ == "__main__":
    quiet_http_logs()
    logging.basicConfig(
        stream=sys.stdout,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    main()
