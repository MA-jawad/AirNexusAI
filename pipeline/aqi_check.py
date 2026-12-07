"""Our hourly AQI against CPCB's own, from AQI Repository files downloaded by hand.

Files (read only): data/raw/cpcb_check/AQI_Data_Station_Level_Site_<site>_..._<Month>_<year>
_Hourly.xlsx, a days x hours grid of CPCB's hourly AQI ("NA" = none).

Alignment: CPCB's cell (day D, hour hh) is matched with our AQI for the 24 h up to
D hh:00 IST + OFFSET. Both offsets (0 and 1 h) are scored and reported; the comparison uses
the better one.

Our AQI in four variants, to explain differences:
- published: data/processed/aqi_hourly.parquet, our rules (docs/aqi_method.md): CO and O3
  from the current 8-h mean;
- max_8h_in_24h: the same with the highest 8-h mean inside the 24 h for CO and O3 (CPCB's
  written method; our rule until 11 Oct 2026);
- with_nh3: the same plus NH3, which CPCB's AQI includes;
- no_cleaning: plus NH3, and every hour with in-range readings counts (no stuck, spike or
  suspect flags): the closest we get to a computation on CPCB's raw data.

Output in data/reports/: aqi_check.csv (per file, variant: hours compared, % exact, % within
+-5, % same category, mean difference) and aqi_check_hours.csv (hour by hour).

Run from the project root (after pipeline.aqi):
    .venv/bin/python -m pipeline.aqi_check
"""

import logging
import re
import sys
from pathlib import Path

import openpyxl
import pandas as pd

from pipeline.aqi import CPCB_POLLUTANTS, category, compute_aqi
from pipeline.clean_openaq import PROCESSED_DIR
from pipeline.cpcb_manual import station_id

ROOT = PROCESSED_DIR.parent.parent
CHECK_DIR = ROOT / "data" / "raw" / "cpcb_check"
RESULTS_DIR = ROOT / "data" / "reports"  # check reports (not committed)
IST = "Asia/Kolkata"
FILE_NAME = re.compile(
    r"AQI_Data_Station_Level_Site_(\d+)_.*_([A-Za-z]+)_(\d{4})_Hourly\.xlsx"
)
OFFSETS_H = [0, 1]

log = logging.getLogger("aqi_check")


def setup_logging() -> None:
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(fmt)
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def read_cpcb(path: Path) -> pd.DataFrame:
    """One AQI Repository file -> rows: file, station_id, label_ist (D hh:00), aqi_cpcb."""
    site, month, year = FILE_NAME.fullmatch(path.name).groups()
    first = pd.Timestamp(f"1 {month} {year}")
    ws = openpyxl.load_workbook(path, read_only=True, data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    hours = [int(str(h)[:2]) for h in rows[0][1:]]
    out = []
    for row in rows[1:]:
        if row[0] is None:
            continue
        day = first + pd.Timedelta(days=int(row[0]) - 1)
        for h, v in zip(hours, row[1:]):
            aqi = float(v) if isinstance(v, (int, float)) else float("nan")
            out.append((day + pd.Timedelta(hours=h), aqi))
    df = pd.DataFrame(out, columns=["label_ist", "aqi_cpcb"])
    df.insert(0, "station_id", station_id(int(site)))
    df.insert(0, "file", f"{path.name.split('_Site_')[1].removesuffix('_Hourly.xlsx')}")
    return df


def variants(hourly: pd.DataFrame, published: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Our AQI per variant: station_id, end_ist (end of the 24-h window, naive IST), aqi."""
    raw = hourly.assign(valid=hourly["n_readings"] > 0, flag="ok")
    out = {
        "published": published,
        "max_8h_in_24h": compute_aqi(hourly, eight_hour="max_in_24h"),
        "with_nh3": compute_aqi(hourly, pollutants=CPCB_POLLUTANTS),
        "no_cleaning": compute_aqi(
            raw, exclude_gas_spikes=False, pollutants=CPCB_POLLUTANTS
        ),
    }
    return {
        name: a.assign(
            end_ist=(a["time_utc"] + pd.Timedelta(hours=1))
            .dt.tz_convert(IST)
            .dt.tz_localize(None)
        )[["station_id", "end_ist", "aqi"]].astype({"aqi": "float"})
        for name, a in out.items()
    }


def compare(
    cpcb: pd.DataFrame, ours: dict[str, pd.DataFrame], offset_h: int
) -> pd.DataFrame:
    """Hour-by-hour table: CPCB's AQI and each variant at the matching window end."""
    t = cpcb.assign(end_ist=cpcb["label_ist"] + pd.Timedelta(hours=offset_h))
    for name, a in ours.items():
        t = t.merge(
            a.rename(columns={"aqi": name}), on=["station_id", "end_ist"], how="left"
        )
    return t


def score(t: pd.DataFrame, name: str) -> dict:
    both = t["aqi_cpcb"].notna() & t[name].notna()
    d = t.loc[both, name] - t.loc[both, "aqi_cpcb"]
    same_cat = category(t.loc[both, name]) == category(t.loc[both, "aqi_cpcb"])
    return {
        "variant": name,
        "hours_cpcb": int(t["aqi_cpcb"].notna().sum()),
        "hours_compared": int(both.sum()),
        "pct_exact": round(100 * (d == 0).mean(), 1),
        "pct_within_5": round(100 * (d.abs() <= 5).mean(), 1),
        "pct_same_category": round(100 * same_cat.mean(), 1),
        "mean_diff": round(d.mean(), 1),
        "cpcb_only": int((t["aqi_cpcb"].notna() & t[name].isna()).sum()),
        "ours_only": int((t["aqi_cpcb"].isna() & t[name].notna()).sum()),
    }


def main(check_dir: Path = CHECK_DIR, out_dir: Path = RESULTS_DIR) -> pd.DataFrame:
    cpcb = pd.concat([read_cpcb(p) for p in sorted(check_dir.glob("AQI_Data_*.xlsx"))])
    lo = (cpcb["label_ist"].min() - pd.Timedelta(days=3)).tz_localize(IST)
    hi = (cpcb["label_ist"].max() + pd.Timedelta(days=1)).tz_localize(IST)
    stations = sorted(cpcb["station_id"].unique())
    hourly = pd.read_parquet(
        PROCESSED_DIR / "hourly.parquet", filters=[("station_id", "in", stations)]
    )
    hourly = hourly[hourly["time_utc"].between(lo, hi)]
    published = pd.read_parquet(PROCESSED_DIR / "aqi_hourly.parquet")
    published = published[published["station_id"].isin(stations)]
    ours = variants(hourly, published)

    rows = []
    for offset in OFFSETS_H:
        t = compare(cpcb, ours, offset)
        for file, g in t.groupby("file"):
            rows += [{"offset_h": offset, "file": file, **score(g, n)} for n in ours]
    scores = pd.DataFrame(rows)
    published_exact = (
        scores[scores["variant"] == "published"].groupby("offset_h")["pct_exact"].mean()
    )
    best = int(published_exact.idxmax())
    out_dir.mkdir(parents=True, exist_ok=True)
    scores.to_csv(out_dir / "aqi_check.csv", index=False)
    compare(cpcb, ours, best).to_csv(out_dir / "aqi_check_hours.csv", index=False)
    log.info("CPCB label hh:00 matches our window ending hh:00 + %d h", best)
    log.info("scores:\n%s", scores.to_string(index=False))
    return scores


if __name__ == "__main__":
    setup_logging()
    main()
