"""CAMS PM2.5/PM10 and archived weather forecasts from Open-Meteo, at the 20 stations.

Three sets (docs/map_method.md, CAMS fallback):
- cams: Open-Meteo Air Quality API, CAMS global (0.4°, ~45 km), hourly pm2_5 and pm10,
  from 1 Aug 2022 (the start of the global archive) to yesterday. Archived CAMS
  forecasts: a model, never a measurement.
- prevruns: Open-Meteo Previous Runs API (best-match weather model), the forecast issued
  1 day (and 2 days) before each hour: what a forecaster knew in advance (from 2024).
- forecast: the current CAMS forecast (2 past days + 5 ahead), for the website's fallback
  and the live forecast; one small request, at most every FORECAST_EVERY.

Budget: the weather-grid download (pipeline/openmeteo_weather.py) may use 8,000 weighted
calls a day and does not see other requests. Open-Meteo's free limit is 10,000 a day, so
this script keeps to its own OWN_DAILY over a rolling 24 h (its ledger rows start with
"cams_", "prevruns_" or "camsfc_") and to a total under TOTAL_DAILY; the grid job's pace
does not change. Chunks: 10 stations x one calendar year, newest year first, resumable
(a chunk whose file exists is skipped).

Raw: data/raw/openmeteo/<set>/<set>_b<batch>_<year>.json.gz (fetch time, URL, params).
Clean: data/processed/cams/stations_hourly.parquet (station_id, time_utc = our IST-hour
label, pm2_5, pm10) and data/processed/weather/prevruns_hourly.parquet (station_id,
time_utc, the forecast variables).

Run from the project root:
    .venv/bin/python -m pipeline.cams --set cams       # history (resumes)
    .venv/bin/python -m pipeline.cams --set prevruns   # forecast-weather history
    .venv/bin/python -m pipeline.cams --set forecast   # current CAMS forecast
    .venv/bin/python -m pipeline.cams --clean          # Parquet from the raw files
    .venv/bin/python -m pipeline.cams --fit-bias       # per-station correction for the website
"""

import argparse
import gzip
import json
import logging
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd

from pipeline.openmeteo_weather import (
    BATCH,
    LEDGER,
    RAW_DIR,
    Budget,
    station_locations,
    weight,
)

ROOT = Path(__file__).resolve().parent.parent
OUT_CAMS = ROOT / "data" / "processed" / "cams"
OUT_PREV = ROOT / "data" / "processed" / "weather" / "prevruns_hourly.parquet"
LOG_FILE = ROOT / "data" / "logs" / "cams.log"
URLS = {
    "cams": "https://air-quality-api.open-meteo.com/v1/air-quality",
    "forecast": "https://air-quality-api.open-meteo.com/v1/air-quality",
    "prevruns": "https://previous-runs-api.open-meteo.com/v1/forecast",
}
FIRST = {"cams": date(2022, 8, 1), "prevruns": date(2024, 1, 1)}
CAMS_VARS = ["pm2_5", "pm10"]
# Forecast weather issued 1 day before (all variables) and 2 days before (for 48 h ahead).
# Boundary layer height is not archived for the best-match model, so it is left out.
PREV_DAY1 = [
    "temperature_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_direction_10m",
    "precipitation",
]
PREV_DAY2 = [
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_direction_10m",
    "precipitation",
]
PREV_VARS = [f"{v}_previous_day1" for v in PREV_DAY1] + [
    f"{v}_previous_day2" for v in PREV_DAY2
]
OWN_DAILY = 1900
OWN_HOURLY = 1500
OWN_MINUTE = 300
TOTAL_DAILY = 9900
OWN_PREFIXES = ("cams_", "prevruns_", "camsfc_")
FORECAST_EVERY = timedelta(hours=3)

log = logging.getLogger("cams")


class SharedBudget(Budget):
    """Our own caps on our own ledger rows, and the total of all rows under TOTAL_DAILY."""

    def __init__(self, ledger: Path = LEDGER):
        self.ledger = ledger
        self.reload()

    def reload(self) -> None:
        self.mine, self.all = [], []
        if self.ledger.exists():
            for line in self.ledger.read_text().splitlines()[1:]:
                t, w, what = line.split(",")[:3]
                row = (datetime.fromisoformat(t).timestamp(), float(w))
                self.all.append(row)
                if what.startswith(OWN_PREFIXES):
                    self.mine.append(row)
        self.spent = self.mine

    def wait_for(self, w: float, now: float | None = None) -> float:
        now = time.time() if now is None else now
        wait = 0.0
        for rows, windows in (
            (self.mine, ((60, OWN_MINUTE), (3600, OWN_HOURLY), (86400, OWN_DAILY))),
            (self.all, ((86400, TOTAL_DAILY),)),
        ):
            for seconds, limit in windows:
                recent = sorted((t, x) for t, x in rows if t > now - seconds)
                used = sum(x for _, x in recent)
                for t, x in recent:
                    if used + w <= limit:
                        break
                    used -= x
                    wait = max(wait, t + seconds - now + 1)
        return wait

    def record(self, w: float, what: str) -> None:
        super().record(w, what)
        self.reload()


def params_for(set_name: str, locs: pd.DataFrame, start: date, end: date) -> dict:
    p = {
        "latitude": ",".join(f"{x:.4f}" for x in locs["lat"]),
        "longitude": ",".join(f"{x:.4f}" for x in locs["lon"]),
        "timezone": "GMT",
    }
    if set_name == "prevruns":
        return p | {"hourly": ",".join(PREV_VARS), "wind_speed_unit": "ms",
                    "start_date": start.isoformat(), "end_date": end.isoformat()}  # fmt: skip
    p |= {"hourly": ",".join(CAMS_VARS), "domains": "cams_global"}
    if set_name == "forecast":
        return p | {"past_days": 2, "forecast_days": 5}
    return p | {"start_date": start.isoformat(), "end_date": end.isoformat()}


def chunks(set_name: str, locs: pd.DataFrame, last: date) -> list[dict]:
    out = []
    for year in range(last.year, FIRST[set_name].year - 1, -1):  # newest first
        for b in range(0, len(locs), BATCH):
            start = max(FIRST[set_name], date(year, 1, 1))
            end = min(last, date(year, 12, 31))
            out.append({
                "set": set_name, "batch": b // BATCH, "year": year, "start": start, "end": end,
                "locations": locs.iloc[b : b + BATCH],
                "path": RAW_DIR / set_name / f"{set_name}_b{b // BATCH:02d}_{year}.json.gz",
            })  # fmt: skip
    return out


def is_done(chunk: dict) -> bool:
    """A finished year: the file exists; the current year: it reaches `end`."""
    path = chunk["path"]
    if not path.exists():
        return False
    with gzip.open(path, "rt") as f:
        stored = date.fromisoformat(json.load(f)["params"]["end_date"])
    return stored >= chunk["end"]


def fetch(client: httpx.Client, url: str, params: dict, w: float, what: str,
          budget: SharedBudget, path: Path, n: int) -> None:  # fmt: skip
    for attempt in range(6):
        wait = budget.wait_for(w)
        if wait > 0:
            log.info("budget: waiting %.0f min before %s", wait / 60, what)
            time.sleep(wait)
        budget.record(w, what)
        try:
            resp = client.get(url, params=params, timeout=300)
        except httpx.HTTPError as exc:
            log.warning("  %s: %s; retrying", what, exc)
            time.sleep(min(60 * 2**attempt, 3600))
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            log.warning("  %s: HTTP %d %s", what, resp.status_code, resp.text[:200])
            time.sleep(600 if resp.status_code == 429 else min(60 * 2**attempt, 3600))
            continue
        resp.raise_for_status()
        body = resp.json()
        body = body if isinstance(body, list) else [body]
        if len(body) != n:
            raise RuntimeError(f"{what}: {len(body)} locations returned, {n} asked")
        record = {"fetched_at_utc": datetime.now(UTC).isoformat(), "url": url,
                  "params": params, "weight": round(w, 2), "response": body}  # fmt: skip
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with gzip.open(tmp, "wt") as f:
            json.dump(record, f)
        tmp.replace(path)
        log.info("  saved %s (weight %.0f)", path.name, w)
        return
    raise RuntimeError(f"{what}: gave up")


def run_history(
    set_name: str, last: date, budget: SharedBudget, min_year: int = 0
) -> None:
    locs = station_locations()
    todo = [
        c
        for c in chunks(set_name, locs, last)
        if c["year"] >= min_year and not is_done(c)
    ]
    nvars = len(CAMS_VARS) if set_name == "cams" else len(PREV_VARS)
    ws = [
        weight(len(c["locations"]), c["start"], c["end"]) * max(1, nvars / 10)
        for c in todo
    ]
    log.info("%s: %d chunks to fetch (weight %.0f)", set_name, len(todo), sum(ws))
    with httpx.Client(
        headers={"User-Agent": "ap-air-quality (open-source student project)"}
    ) as client:
        for c, w in zip(todo, ws):
            fetch(client, URLS[set_name], params_for(set_name, c["locations"], c["start"], c["end"]),
                  w, c["path"].name, budget, c["path"], len(c["locations"]))  # fmt: skip
    clean(set_name)


def run_forecast(budget: SharedBudget, force: bool = False) -> bool:
    """The current CAMS forecast at the stations; skipped if fetched < FORECAST_EVERY ago."""
    path = RAW_DIR / "camsfc" / "camsfc_latest.json.gz"
    if path.exists() and not force:
        age = datetime.now(UTC) - datetime.fromtimestamp(path.stat().st_mtime, UTC)
        if age < FORECAST_EVERY:
            log.info(
                "CAMS forecast fetched %s ago: nothing to do", str(age).split(".")[0]
            )
            return False
    locs = station_locations()
    w = len(locs) * 1.0  # 7 days, 2 variables: one call per location
    if budget.wait_for(w) > 0:
        log.info("CAMS forecast: no budget room now, next run")
        return False
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dated = RAW_DIR / "camsfc" / f"camsfc_{stamp}.json.gz"
    with httpx.Client(
        headers={"User-Agent": "ap-air-quality (open-source student project)"}
    ) as client:
        fetch(client, URLS["forecast"], params_for("forecast", locs, *[datetime.now(UTC).date()] * 2),
              w, f"camsfc_{stamp}", budget, dated, len(locs))  # fmt: skip
    path.write_bytes(dated.read_bytes())
    clean("forecast")
    return True


# ---------------------------------------------------------------------------- cleaning


def frames(files: list[Path], variables: list[str]) -> pd.DataFrame:
    """Raw chunk files -> station_id, time_utc (our IST-hour label), variables. Open-Meteo's
    value at hh:00 UTC is the middle of the IST hour labelled hh:00 - 30 min."""
    locs = station_locations().reset_index(drop=True)
    parts = []
    for f in files:
        with gzip.open(f, "rt") as fh:
            rec = json.load(fh)
        lats = [float(x) for x in rec["params"]["latitude"].split(",")]
        lons = [float(x) for x in rec["params"]["longitude"].split(",")]
        for (la, lo), body in zip(zip(lats, lons), rec["response"]):
            sid = locs.loc[
                ((locs["lat"] - la).abs() < 1e-3) & ((locs["lon"] - lo).abs() < 1e-3),
                "id",
            ]
            if sid.empty:
                continue
            h = body["hourly"]
            d = pd.DataFrame({v: h.get(v) for v in variables})
            d["time_utc"] = pd.to_datetime(h["time"], utc=True) - pd.Timedelta(
                minutes=30
            )
            d["station_id"] = int(sid.iat[0])
            parts.append(d)
    if not parts:
        return pd.DataFrame(columns=["station_id", "time_utc", *variables])
    out = pd.concat(parts, ignore_index=True)
    out = out.drop_duplicates(["station_id", "time_utc"], keep="last")
    return out.sort_values(["station_id", "time_utc"]).reset_index(drop=True)


def clean(set_name: str) -> None:
    if set_name == "prevruns":
        files = sorted((RAW_DIR / "prevruns").glob("prevruns_b*_*.json.gz"))
        df = frames(files, PREV_VARS)
        OUT_PREV.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(OUT_PREV, index=False)
        log.info("prevruns: %d rows -> %s", len(df), OUT_PREV.relative_to(ROOT))
        return
    if set_name == "forecast":
        f = RAW_DIR / "camsfc" / "camsfc_latest.json.gz"
        df = frames([f], CAMS_VARS)
        with gzip.open(f, "rt") as fh:
            df["fetched_utc"] = pd.Timestamp(json.load(fh)["fetched_at_utc"])
        out = OUT_CAMS / "stations_forecast.parquet"
    else:
        df = frames(sorted((RAW_DIR / "cams").glob("cams_b*_*.json.gz")), CAMS_VARS)
        out = OUT_CAMS / "stations_hourly.parquet"
    OUT_CAMS.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(out)
    log.info("%s: %d rows -> %s", set_name, len(df), out.relative_to(ROOT))


BIAS_FILE = ROOT / "data" / "models" / "cams_bias.json"
BIAS_DAYS = 365
BIAS_MIN_HOURS = 500


def fit_bias(days: int = BIAS_DAYS) -> dict:
    """Per station: measured PM2.5 = a + b x CAMS PM2.5, fitted on the last `days` days where
    both exist (at least BIAS_MIN_HOURS hours, else the pooled fit). The website shows
    CAMS through this correction (docs/map_method.md)."""
    from sklearn.linear_model import LinearRegression

    from ml.forecast_features import hourly_pm25

    cams = pd.read_parquet(OUT_CAMS / "stations_hourly.parquet")
    cams["time_utc"] = pd.to_datetime(cams["time_utc"], utc=True)
    pm = hourly_pm25()
    both = pm.merge(
        cams[["station_id", "time_utc", "pm2_5"]], on=["station_id", "time_utc"]
    ).dropna()
    both = both[both["time_utc"] >= both["time_utc"].max() - pd.Timedelta(days=days)]
    if both.empty:
        raise SystemExit("no hours with both CAMS and station PM2.5")
    pooled = LinearRegression().fit(both[["pm2_5"]], both["pm25"])
    out = {"fitted_utc": datetime.now(UTC).isoformat(), "days": days,
           "pooled": {"a": float(pooled.intercept_), "b": float(pooled.coef_[0]), "n": len(both)},
           "stations": {}}  # fmt: skip
    for sid, g in both.groupby("station_id"):
        if len(g) >= BIAS_MIN_HOURS:
            m = LinearRegression().fit(g[["pm2_5"]], g["pm25"])
            out["stations"][str(int(sid))] = {
                "a": float(m.intercept_),
                "b": float(m.coef_[0]),
                "n": len(g),
            }
    BIAS_FILE.parent.mkdir(parents=True, exist_ok=True)
    BIAS_FILE.write_text(json.dumps(out, indent=1))
    log.info("CAMS bias fit: %d stations + pooled (a %.1f, b %.2f) -> %s", len(out["stations"]),
             out["pooled"]["a"], out["pooled"]["b"], BIAS_FILE.relative_to(ROOT))  # fmt: skip
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--set", choices=["cams", "prevruns", "forecast"], default="cams")
    ap.add_argument("--clean", action="store_true")
    ap.add_argument(
        "--fit-bias", action="store_true", help="refit the per-station CAMS correction"
    )
    ap.add_argument(
        "--force", action="store_true", help="forecast: fetch even if recent"
    )
    ap.add_argument(
        "--min-year", type=int, default=0, help="history: only this year on"
    )
    args = ap.parse_args(argv)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(LOG_FILE)])  # fmt: skip
    if args.fit_bias:
        fit_bias()
        return
    if args.clean:
        clean(args.set)
        return
    budget = SharedBudget()
    if args.set == "forecast":
        run_forecast(budget, args.force)
    else:
        run_history(
            args.set,
            datetime.now(UTC).date() - timedelta(days=1),
            budget,
            args.min_year,
        )


if __name__ == "__main__":
    sys.exit(main())
