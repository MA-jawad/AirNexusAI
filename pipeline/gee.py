"""Satellite air-quality layers from Google Earth Engine, averaged on our AP grid.

Products (one value per H3 resolution-6 cell of grid_cells.parquet and UTC day; the
satellites pass AP around 13:30 local time):
| product | collection (band) | unit | pixel |
|---|---|---|---|
| no2 | Sentinel-5P TROPOMI, COPERNICUS/S5P/OFFL/L3_NO2 (tropospheric_NO2_column_number_density) | µmol/m² | ~5.5 km |
| so2 | Sentinel-5P, COPERNICUS/S5P/OFFL/L3_SO2 (SO2_column_number_density) | µmol/m² | ~5.5 km |
| co  | Sentinel-5P, COPERNICUS/S5P/OFFL/L3_CO (CO_column_number_density) | mmol/m² | ~5.5 km |
| aod | MODIS MAIAC, MODIS/061/MCD19A2_GRANULES (Optical_Depth_055, x 0.001) | - | 1 km |
These are columns through the whole atmosphere (tropospheric for NO2), not ground-level
concentrations; clouds leave gaps (no value for that cell and day). The offline (OFFL)
Sentinel-5P products lag a few days; for days they do not have yet the near-real-time
(NRTI) ones are used.

Login (docs/gee.md), first that exists:
1. a service account key, .secrets/gee-service-account.json (no weekly renewal);
2. the user login (expires about weekly), once, from the project root:
    HOME=$PWD/.secrets/gee-home .venv/bin/earthengine authenticate --auth_mode=notebook
Both stay inside the project, in .secrets/, which git ignores; the key is never printed.
Project: GEE_PROJECT_ID in .env (default "ap-air-quality").

Daily (--daily, from the hourly live loop; at most once per DAILY_EVERY): the last DAILY_DAYS
UTC days, fetching each product-day the table lacks (the products arrive 1-3 days late) and
re-fetching Sentinel-5P days that so far have only the near-real-time (NRTI) values, so the
offline (OFFL) ones replace them once published. The outcome goes to data/logs/gee_status.json
(read by the watchdog: login expired, newest day per product).

Raw: data/raw/gee/<product>_<day>_<fetched>.json.gz (cell -> mean, as Earth Engine answered).
Table: data/processed/satellite.parquet: date, cell, lat, lon, product, value, unit, source,
collection.

Run from the project root:
    .venv/bin/python -m pipeline.gee --backfill 30 [--products no2 aod]
    .venv/bin/python -m pipeline.gee --start 2026-01-25 --end 2026-02-02
    .venv/bin/python -m pipeline.gee --daily [--days 12] [--force]
    .venv/bin/python -m pipeline.gee --check      # does the login work?
"""

import argparse
import gzip
import json
import logging
import os
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import h3
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CREDENTIALS = ROOT / ".secrets" / "gee-home" / ".config" / "earthengine" / "credentials"
SERVICE_KEY = ROOT / ".secrets" / "gee-service-account.json"
STATUS = ROOT / "data" / "logs" / "gee_status.json"
DAILY_DAYS = 12
DAILY_EVERY = timedelta(hours=20)
RAW = ROOT / "data" / "raw" / "gee"
OUT = ROOT / "data" / "processed" / "satellite.parquet"
CELLS = ROOT / "data" / "processed" / "grid_cells.parquet"
DEFAULT_PROJECT = "ap-air-quality"

PRODUCTS = {  # product -> collections (first with data wins), band, factor, unit, scale m, source
    "no2": (["COPERNICUS/S5P/OFFL/L3_NO2", "COPERNICUS/S5P/NRTI/L3_NO2"],
            "tropospheric_NO2_column_number_density", 1e6, "µmol/m²", 5500, "Sentinel-5P"),
    "so2": (["COPERNICUS/S5P/OFFL/L3_SO2", "COPERNICUS/S5P/NRTI/L3_SO2"],
            "SO2_column_number_density", 1e6, "µmol/m²", 5500, "Sentinel-5P"),
    "co": (["COPERNICUS/S5P/OFFL/L3_CO", "COPERNICUS/S5P/NRTI/L3_CO"],
           "CO_column_number_density", 1e3, "mmol/m²", 5500, "Sentinel-5P"),
    "aod": (["MODIS/061/MCD19A2_GRANULES"], "Optical_Depth_055", 1e-3, "", 1000, "MODIS MAIAC"),
}  # fmt: skip
COLUMNS = [
    "date",
    "cell",
    "lat",
    "lon",
    "product",
    "value",
    "unit",
    "source",
    "collection",
]

log = logging.getLogger("gee")


class LoginExpired(RuntimeError):
    """The user login no longer works (it lasts about a week): renew it, or use a service account."""


def initialize() -> str:
    """Earth Engine with the service account key if present, else the project-local user
    token (see the module docstring). Returns "service account" or "user login"."""
    import ee
    from dotenv import load_dotenv
    from google.oauth2.credentials import Credentials

    load_dotenv(ROOT / ".env")
    env = os.getenv("GEE_PROJECT_ID", "")
    if env.startswith("your-"):  # still the .env.example placeholder
        env = ""
    if SERVICE_KEY.exists():
        key = SERVICE_KEY.read_text()
        info = json.loads(key)
        creds = ee.ServiceAccountCredentials(info["client_email"], key_data=key)
        project = env or info.get("project_id") or DEFAULT_PROJECT
        ee.Initialize(credentials=creds, project=project)
        log.info("Earth Engine ready (service account, project %s)", project)
        return "service account"
    if not CREDENTIALS.exists():
        raise SystemExit(
            "No Earth Engine login yet. Run once, from the project root:\n"
            "  HOME=$PWD/.secrets/gee-home .venv/bin/earthengine authenticate --auth_mode=notebook"
        )
    stored = json.loads(CREDENTIALS.read_text())
    creds = Credentials(
        None,
        refresh_token=stored.get("refresh_token"),
        token_uri=ee.oauth.TOKEN_URI,
        client_id=stored.get("client_id", ee.oauth.CLIENT_ID),
        client_secret=stored.get("client_secret", ee.oauth.CLIENT_SECRET),
        scopes=stored.get("scopes", ee.oauth.SCOPES),
    )
    project = env or stored.get("project") or DEFAULT_PROJECT
    from google.auth.exceptions import RefreshError

    try:
        ee.Initialize(credentials=creds, project=project)
    except (RefreshError, ee.EEException) as exc:
        if "invalid_grant" in str(exc) or isinstance(exc, RefreshError):
            raise LoginExpired(
                "The Earth Engine login has expired (it lasts about a week). Renew it, from the "
                "project root:\n  HOME=$PWD/.secrets/gee-home .venv/bin/earthengine authenticate "
                "--auth_mode=notebook --force\nor set up the service account (docs/gee.md)."
            ) from None
        raise
    log.info("Earth Engine ready (user login, project %s)", project)
    return "user login"


def cells_table() -> pd.DataFrame:
    return pd.read_parquet(CELLS).sort_values("cell").reset_index(drop=True)


def regions(cells: pd.DataFrame):
    """The H3 cells as an Earth Engine FeatureCollection (property `cell`)."""
    import ee

    feats = []
    for c, hx in zip(cells["cell"], cells["h3"]):
        ring = [[round(lo, 4), round(la, 4)] for la, lo in h3.cell_to_boundary(hx)]
        feats.append(
            ee.Feature(ee.Geometry.Polygon([ring + ring[:1]]), {"cell": int(c)})
        )
    return ee.FeatureCollection(feats)


def fetch_day(
    product: str, day: date, fc
) -> tuple[str, dict[int, float | None]] | None:
    """Mean of the product over each cell on one UTC day: (collection, {cell: mean}), or
    None when no image covers the day."""
    import ee

    collections, band, _, _, scale, _ = PRODUCTS[product]
    start, end = day.isoformat(), (day + timedelta(days=1)).isoformat()
    for coll in collections:
        ic = ee.ImageCollection(coll).filterDate(start, end).select(band)
        if ic.size().getInfo() == 0:
            continue
        reduced = ic.mean().reduceRegions(
            collection=fc, reducer=ee.Reducer.mean(), scale=scale, tileScale=4
        )
        info = reduced.select(["cell", "mean"], retainGeometry=False).getInfo()
        return coll, {
            f["properties"]["cell"]: f["properties"].get("mean")
            for f in info["features"]
        }
    return None


def rows(
    product: str, day: date, collection: str, means: dict, cells: pd.DataFrame
) -> pd.DataFrame:
    """Earth Engine's {cell: mean} -> table rows (cells without a value are left out)."""
    _, _, factor, unit, _, source = PRODUCTS[product]
    c = cells.set_index("cell")
    kept = {
        int(k): float(v) * factor
        for k, v in means.items()
        if v is not None and int(k) in c.index
    }
    idx = list(kept)
    return pd.DataFrame({
        "date": [day] * len(idx), "cell": pd.array(idx, dtype="int32"),
        "lat": c.loc[idx, "lat"].to_numpy(), "lon": c.loc[idx, "lon"].to_numpy(),
        "product": product, "value": list(kept.values()), "unit": unit, "source": source,
        "collection": collection,
    }, columns=COLUMNS)  # fmt: skip


def merge(new: pd.DataFrame, out: Path = OUT) -> pd.DataFrame:
    old = pd.read_parquet(out) if out.exists() else pd.DataFrame(columns=COLUMNS)
    parts = [d for d in (old, new) if len(d)]
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=COLUMNS)
    df = df.drop_duplicates(["date", "product", "cell"], keep="last").sort_values(
        ["date", "product", "cell"]
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    df.reset_index(drop=True).to_parquet(out, index=False)
    return df


def run(days: list[date], products: list[str], fetch: Callable | None = None,
        cells: pd.DataFrame | None = None, raw: Path = RAW, out: Path = OUT,
        skip_existing: bool = False, todo: set | None = None) -> pd.DataFrame:  # fmt: skip
    """Fetch every product for every day, save raw answers, merge into the table after each
    day (a long run keeps what it fetched if it stops). skip_existing: leave out the
    product-days the table already has; todo: only these (day, product) pairs."""
    import ee

    if fetch is None:
        initialize()
        cells = cells_table() if cells is None else cells
        fc = regions(cells)

        def fetch(p, d):
            return fetch_day(p, d, fc)

    cells = cells_table() if cells is None else cells
    raw.mkdir(parents=True, exist_ok=True)
    have = set()
    if skip_existing and out.exists():
        t = pd.read_parquet(out, columns=["date", "product"]).drop_duplicates()
        have = set(zip(pd.to_datetime(t["date"]).dt.date, t["product"]))
    table = pd.read_parquet(out) if out.exists() else pd.DataFrame(columns=COLUMNS)
    for k, day in enumerate(days, 1):
        frames = []
        for product in products:
            if (day, product) in have or (
                todo is not None and (day, product) not in todo
            ):
                continue
            try:
                got = fetch(product, day)
            except (
                ee.EEException
            ) as exc:  # Earth Engine errors: log and go on with the next
                log.warning("%s %s: %s", product, day, exc)
                continue
            if got is None:
                log.info("%s %s: no image", product, day)
                continue
            coll, means = got
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
            with gzip.open(raw / f"{product}_{day}_{stamp}.json.gz", "wt") as f:
                json.dump(
                    {
                        "collection": coll,
                        "day": day.isoformat(),
                        "fetched_utc": stamp,
                        "means": means,
                    },
                    f,
                )
            part = rows(product, day, coll, means, cells)
            log.info(
                "%s %s: %d of %d cells with a value (%s)",
                product,
                day,
                len(part),
                len(cells),
                coll,
            )
            frames.append(part)
        if any(len(f) for f in frames):
            table = merge(
                pd.concat([f for f in frames if len(f)], ignore_index=True), out
            )
        if k % 10 == 0 or k == len(days):
            log.info("progress: %d of %d days done (%s)", k, len(days), day)
    return table


def daily_todo(days: list[date], products: list[str], out: Path = OUT) -> set:
    """(day, product) pairs to fetch: missing from the table, or Sentinel-5P near-real-time only."""
    if not out.exists():
        return {(d, p) for d in days for p in products}
    t = pd.read_parquet(out, columns=["date", "product", "collection"]).drop_duplicates(
        ["date", "product"]
    )
    t["date"] = pd.to_datetime(t["date"]).dt.date
    coll = dict(zip(zip(t["date"], t["product"]), t["collection"]))
    return {
        (d, p)
        for d in days
        for p in products
        if (d, p) not in coll or "/NRTI/" in str(coll[(d, p)])
    }


def newest_days(out: Path = OUT) -> dict[str, str]:
    if not out.exists():
        return {}
    t = pd.read_parquet(out, columns=["date", "product"])
    return {
        p: str(pd.to_datetime(g).max().date()) for p, g in t.groupby("product")["date"]
    }


def write_status(**fields) -> None:
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    STATUS.write_text(
        json.dumps(
            {"at": datetime.now(UTC).isoformat(timespec="seconds"), **fields}, indent=1
        )
    )


def daily(
    n_days: int = DAILY_DAYS, force: bool = False, products: list[str] | None = None
) -> int:
    """The daily satellite update (module docstring). Returns an exit code (3: login expired)."""
    products = products or list(PRODUCTS)
    if STATUS.exists() and not force:
        last = json.loads(STATUS.read_text())
        age = datetime.now(UTC) - datetime.fromisoformat(last["at"])
        if last.get("ok") and age < DAILY_EVERY:
            log.info("satellite fetched %s ago: nothing to do", str(age).split(".")[0])
            return 0
    try:
        auth = initialize()
    except LoginExpired as exc:
        log.error("%s", exc)
        write_status(ok=False, error="login_expired", newest=newest_days())
        return 3
    today = datetime.now(UTC).date()
    days = [today - timedelta(days=i) for i in range(n_days, 0, -1)]
    todo = daily_todo(days, products)
    log.info(
        "satellite daily: %d product-days to fetch (%s to %s)",
        len(todo),
        days[0],
        days[-1],
    )
    run(days, products, todo=todo)
    write_status(ok=True, auth=auth, newest=newest_days())
    log.info("newest satellite day per product: %s", newest_days())
    return 0


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--daily", action="store_true", help="the daily update (live loop)")
    ap.add_argument("--days", type=int, default=DAILY_DAYS, help="--daily: days back")
    ap.add_argument(
        "--force", action="store_true", help="--daily: even if run recently"
    )
    ap.add_argument(
        "--check", action="store_true", help="only check that the login works"
    )
    ap.add_argument("--backfill", type=int, metavar="DAYS")
    ap.add_argument("--start", type=date.fromisoformat)
    ap.add_argument("--end", type=date.fromisoformat)
    ap.add_argument(
        "--products", nargs="+", choices=list(PRODUCTS), default=list(PRODUCTS)
    )
    ap.add_argument(
        "--skip-existing",
        action="store_true",
        help="leave out product-days already in the table",
    )
    args = ap.parse_args(argv)
    if args.check:
        try:
            print(f"Earth Engine login works ({initialize()})")
        except LoginExpired as exc:
            sys.exit(str(exc))
        return
    if args.daily:
        sys.exit(daily(args.days, args.force, args.products))
    today = datetime.now(UTC).date()
    if args.backfill:
        first, last = today - timedelta(days=args.backfill - 1), today
    elif args.start:
        first, last = args.start, args.end or args.start
    else:
        ap.error("give --backfill or --start")
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    table = run(days, args.products, skip_existing=args.skip_existing)
    log.info(
        "table: %d rows, %s products",
        len(table),
        sorted(table["product"].unique()) if len(table) else [],
    )


if __name__ == "__main__":
    for name in ("httpx", "httpcore", "googleapiclient.discovery_cache"):
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.basicConfig(
        stream=sys.stdout,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    main()
