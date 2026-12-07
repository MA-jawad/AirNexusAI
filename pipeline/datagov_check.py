"""One request to data.gov.in's CPCB real-time AQI resource, for Andhra Pradesh.

Checks whether api.data.gov.in answers (it refused connections from 8 Oct 2026), saves
the raw answer under data/raw/datagov/ with the fetch time, and prints what came back:
number of records, newest last_update, pollutants and the value columns. The API key
(DATAGOV_API_KEY in .env) is never printed or saved; it is scrubbed from any error text.

Weekly mode (task 15, docs/live_fallback.md): the hourly live loop calls it with --weekly; it
requests the API at most once every 7 days and appends one line to data/logs/datagov_check.log
saying whether data came back (state: data/logs/datagov_check.json). It never fails the loop.
Nothing here feeds the map: this only tells us when the API works again.

Run from the project root:  .venv/bin/python -m pipeline.datagov_check [--weekly]
"""

import argparse
import json
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "datagov"
RESOURCE = "3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69"
URL = f"https://api.data.gov.in/resource/{RESOURCE}"
PARAMS = {"format": "json", "limit": 1000, "filters[state]": "Andhra_Pradesh"}
LOG_FILE = ROOT / "data" / "logs" / "datagov_check.log"
STATE_FILE = ROOT / "data" / "logs" / "datagov_check.json"
EVERY = timedelta(days=7)
TIMEOUT = 90  # s; the broken backend answers HTTP 502 only after 60 s


def request(key: str, get=httpx.get, timeout: float = TIMEOUT) -> dict:
    """One request; the raw answer as a record. The key is scrubbed from everything kept."""

    def scrub(text: str) -> str:
        return text.replace(key, "***")

    fetched = datetime.now(timezone.utc)
    record: dict = {"fetched_at_utc": fetched.isoformat(), "url": URL, "params": PARAMS}
    try:
        resp = get(URL, params={**PARAMS, "api-key": key}, timeout=timeout)
        record["status"] = resp.status_code
        try:
            record["response"] = json.loads(scrub(resp.text))
        except ValueError:
            record["response_text"] = scrub(resp.text)[:5000]
    except httpx.HTTPError as exc:
        record["error"] = scrub(f"{type(exc).__name__}: {exc}")
    return record


def summary(record: dict) -> str:
    """One line: did the API return station data?"""
    if "error" in record:
        return f"data: no (no answer: {record['error'][:120]})"
    body = record.get("response")
    rows = body.get("records", []) if isinstance(body, dict) else []
    if record.get("status") == 200 and rows:
        newest = max(str(r.get("last_update", "")) for r in rows)
        stations = len({r.get("station") for r in rows})
        return f"data: YES ({len(rows)} records, {stations} stations, newest last_update {newest})"
    return f"data: no (HTTP {record.get('status')}, {len(rows)} records)"


def weekly(key: str, now: datetime | None = None, get=httpx.get) -> str | None:
    """At most once every EVERY: request, save the raw answer, log one line. None if not due."""
    now = now or datetime.now(timezone.utc)
    try:
        last = datetime.fromisoformat(
            json.loads(STATE_FILE.read_text())["last_check_utc"]
        )
    except (OSError, ValueError, KeyError):
        last = None
    if last is not None and now - last < EVERY:
        return None
    if not key or key.startswith("your-"):
        line = "data: not checked (DATAGOV_API_KEY is missing in .env)"
    else:
        record = request(key, get=get)
        save(record)
        line = summary(record)
    stamp = now.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime(
        "%Y-%m-%d %H:%M IST"
    )
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a") as f:
        f.write(f"{stamp}  data.gov.in CPCB real-time AQI (AP): {line}\n")
    STATE_FILE.write_text(
        json.dumps({"last_check_utc": now.isoformat(), "result": line}) + "\n"
    )
    return line


def save(record: dict) -> Path:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    fetched = datetime.fromisoformat(record["fetched_at_utc"])
    out = RAW_DIR / f"aqi_andhra_pradesh_{fetched:%Y%m%dT%H%M%SZ}.json"
    out.write_text(json.dumps(record))
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--weekly", action="store_true", help="at most once a week; log one line"
    )
    args = ap.parse_args(argv)
    load_dotenv(ROOT / ".env")
    key = os.environ.get("DATAGOV_API_KEY", "")
    if args.weekly:
        try:
            line = weekly(key)
        except (OSError, ValueError, KeyError, TypeError) as exc:  # never fail the loop
            line = f"check failed: {type(exc).__name__}"
        if line:
            print(f"data.gov.in weekly check: {line}")
        return
    if not key or key.startswith("your-"):
        raise SystemExit("DATAGOV_API_KEY is missing in .env")
    record = request(key, timeout=30)
    out = save(record)
    print(f"saved {out.relative_to(ROOT)}")

    if "error" in record:
        print(f"no connection: {record['error']}")
        return
    print(f"HTTP {record['status']}")
    body = record.get("response")
    if not isinstance(body, dict):
        print("not JSON:", record.get("response_text", "")[:300])
        return
    rows = body.get("records", [])
    fields = list(rows[0]) if rows else []
    print(f"records: {len(rows)} (total {body.get('total')}), fields: {fields}")
    if rows:
        print("newest last_update:", max(r.get("last_update", "") for r in rows))
        print("pollutants:", dict(Counter(r.get("pollutant_id") for r in rows)))
        print("stations:", len({r.get("station") for r in rows}))
        print("example:", json.dumps(rows[0])[:400])


if __name__ == "__main__":
    main()
