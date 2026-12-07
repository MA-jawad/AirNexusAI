"""Fetch AP station metadata from OpenAQ v3.

Flow: OpenAQ /v3/locations (AP bounding box) -> raw JSON saved untouched (with fetch
timestamp) -> filter to APPCB stations -> data/processed/ap_stations.csv (one row per
station) and ap_sensors.csv (one row per sensor; the sensor IDs are needed for history).

Run from the project root:  .venv/bin/python -m pipeline.openaq_stations
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv

from pipeline.openaq_client import OpenAQClient, client_from_env

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw" / "openaq"
PROCESSED_DIR = ROOT / "data" / "processed"

AP_BBOX = "76.7,12.6,84.8,19.2"  # min_lon,min_lat,max_lon,max_lat
PAGE_LIMIT = 1000
LIVE_WITHIN = timedelta(hours=24)
STALE_AFTER = timedelta(days=7)


def fetch_all_locations(client: OpenAQClient) -> tuple[list[dict], list[dict]]:
    """Return (all results, raw page payloads) for the AP bounding box."""
    results: list[dict] = []
    pages: list[dict] = []
    page = 1
    while True:
        payload = client.get(
            "/locations", {"bbox": AP_BBOX, "limit": PAGE_LIMIT, "page": page}
        )
        pages.append(payload)
        batch = payload.get("results", [])
        results.extend(batch)
        print(f"  page {page}: {len(batch)} locations")
        if len(batch) < PAGE_LIMIT:
            break
        page += 1
    return results, pages


def is_ap_station(loc: dict) -> bool:
    return "APPCB" in (loc.get("name") or "").upper()


def split_name(name: str) -> tuple[str, str]:
    """'Secretariat, Amaravati - APPCB' -> ('Secretariat', 'Amaravati').

    OpenAQ's `locality` is empty for these stations, so the city comes from the name.
    """
    base = name.rsplit(" - ", 1)[0]
    station, _, city = base.rpartition(",")
    return station.strip() or base.strip(), city.strip()


def status(last_utc: pd.Timestamp, now: datetime) -> str:
    age = now - last_utc.to_pydatetime()
    if age <= LIVE_WITHIN:
        return "live"
    if age > STALE_AFTER:
        return "stale"
    return "lagging"


def stations_table(locations: list[dict]) -> pd.DataFrame:
    rows = []
    for loc in locations:
        coords = loc.get("coordinates") or {}
        first = loc.get("datetimeFirst") or {}
        last = loc.get("datetimeLast") or {}
        params = sorted({s["parameter"]["name"] for s in loc.get("sensors", [])})
        station, city = split_name(loc.get("name") or "")
        rows.append(
            {
                "location_id": loc["id"],
                "name": loc.get("name"),
                "station": station,
                "city": city,
                "latitude": coords.get("latitude"),
                "longitude": coords.get("longitude"),
                "timezone": loc.get("timezone"),
                "provider": (loc.get("provider") or {}).get("name"),
                "first_utc": first.get("utc"),
                "last_utc": last.get("utc"),
                "n_sensors": len(loc.get("sensors", [])),
                "parameters": ",".join(params),
            }
        )
    df = pd.DataFrame(rows)
    for col in ("first_utc", "last_utc"):
        df[col] = pd.to_datetime(df[col], utc=True)
    return df.sort_values("location_id").reset_index(drop=True)


def sensors_table(locations: list[dict]) -> pd.DataFrame:
    rows = []
    for loc in locations:
        for s in loc.get("sensors", []):
            p = s.get("parameter") or {}
            rows.append(
                {
                    "location_id": loc["id"],
                    "sensor_id": s["id"],
                    "parameter": p.get("name"),
                    "units": p.get("units"),
                }
            )
    return (
        pd.DataFrame(rows)
        .sort_values(["location_id", "parameter"])
        .reset_index(drop=True)
    )


def print_summary(stations: pd.DataFrame, sensors: pd.DataFrame, now: datetime) -> None:
    view = pd.DataFrame(
        {
            "ID": stations["location_id"],
            "city": stations["city"],
            "station": stations["station"],
            "last reading (IST)": stations["last_utc"]
            .dt.tz_convert("Asia/Kolkata")
            .dt.strftime("%Y-%m-%d %H:%M"),
            "age (h)": stations["last_utc"].map(
                lambda t: round((now - t.to_pydatetime()).total_seconds() / 3600)
            ),
            "status": stations["last_utc"].map(lambda t: status(t, now)),
        }
    )
    print(
        f"\nNow: {now.astimezone(timezone(timedelta(hours=5, minutes=30))):%Y-%m-%d %H:%M} IST"
    )
    print(view.to_string(index=False))
    print("\n" + view["status"].value_counts().to_string())
    print(f"\n{len(stations)} APPCB locations, {len(sensors)} sensors")


def main() -> int:
    load_dotenv(ROOT / ".env")
    fetched_at = datetime.now(timezone.utc)
    print(f"Fetching OpenAQ locations for bbox {AP_BBOX} ...")
    with client_from_env() as client:
        locations, pages = fetch_all_locations(client)

    # Raw first: keep the untouched responses with the fetch timestamp.
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    raw_path = RAW_DIR / f"locations_{fetched_at:%Y%m%dT%H%M%SZ}.json"
    raw_path.write_text(
        json.dumps(
            {"fetched_at_utc": fetched_at.isoformat(), "bbox": AP_BBOX, "pages": pages}
        )
    )
    print(f"Raw saved: {raw_path.relative_to(ROOT)}")

    ap = [loc for loc in locations if is_ap_station(loc)]
    print(f"{len(locations)} locations in bbox, {len(ap)} APPCB stations")

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    stations = stations_table(ap)
    sensors = sensors_table(ap)
    stations.to_csv(PROCESSED_DIR / "ap_stations.csv", index=False)
    sensors.to_csv(PROCESSED_DIR / "ap_sensors.csv", index=False)
    print("Wrote data/processed/ap_stations.csv and ap_sensors.csv")

    print_summary(stations, sensors, fetched_at)
    return 0


if __name__ == "__main__":
    sys.exit(main())
