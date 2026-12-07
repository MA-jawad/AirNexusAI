"""Cut the small sample dataset (sample_data/) out of a full data folder.

The sample lets the app start without days of downloads: STATIONS (8 of the ~20 AP stations)
over one week (FIRST_DAY to LAST_DAY, IST days), plus the derived layers the website shows.
It is made from a full `data/` folder of a running installation:

    .venv/bin/python scripts/make_sample_data.py --src /path/to/full/data [--out sample_data]

Then the map layers are rebuilt from the sample itself (so they match it):

    scripts/load_sample_data.sh     # copies sample_data/ into data/
    .venv/bin/python -m pipeline.grid_pm25 && .venv/bin/python -m pipeline.city_surface
    cp data/processed/grid_*.parquet data/processed/grid_pm25_meta.json \
       data/processed/city_surface.parquet sample_data/processed/

What goes in (see sample_data/README.md and DATA.md for sources and licences):
- stations, hourly concentrations and hourly AQI of STATIONS for the week (the live tables;
  the same rows also stand in for the history tables, so the Data Explorer has data);
- the station forecast and forecast wind issued at the end of the week;
- the CAMS model forecast at the stations, NASA FIRMS fires of the week, the newest
  satellite week, the typical daily PM2.5 cycle, industrial sites (OSM + WRI), the place
  gazetteer (OSM) and the stations' geography features;
- the OpenStreetMap boundary of Andhra Pradesh (data/raw/boundaries/).
Left out on purpose: news headlines (they belong to their publishers), raw API responses,
trained models, logs and chat logs.
"""

import argparse
import json
import shutil
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
# Vijayawada (3, for the street-scale city surface), Visakhapatnam, Rajamahendravaram,
# Tirupati (Tirumala), Anantapur, Nellore: >= 6 stations a day, as the daily map needs.
STATIONS = [3409492, 3409493, 3409518, 5628, 5609, 5649, 358456, 6276317]
FIRST_DAY = "2026-12-01"
LAST_DAY = "2026-12-07"
IST = "Asia/Kolkata"
SATELLITE_DAYS = 7  # the newest week of satellite data, whatever its dates


def window(df: pd.DataFrame, col: str = "time_utc") -> pd.DataFrame:
    t = pd.to_datetime(df[col], utc=True).dt.tz_convert(IST).dt.date.astype(str)
    return df[(t >= FIRST_DAY) & (t <= LAST_DAY)]


def ours(df: pd.DataFrame, col: str = "station_id") -> pd.DataFrame:
    return df[df[col].isin(STATIONS)]


def write(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.reset_index(drop=True).to_parquet(path, index=False, compression="zstd")
    print(
        f"{path.relative_to(ROOT)}: {len(df):,} rows, {path.stat().st_size / 1024:.0f} KB"
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--src", type=Path, default=ROOT / "data", help="full data folder")
    ap.add_argument("--out", type=Path, default=ROOT / "sample_data")
    args = ap.parse_args()
    src, out = args.src / "processed", args.out / "processed"

    stations = ours(pd.read_parquet(src / "stations.parquet"))
    live_hourly = window(ours(pd.read_parquet(src / "live_hourly.parquet")))
    aqi_live = window(ours(pd.read_parquet(src / "aqi_live.parquet")))
    newest = (
        live_hourly.groupby("station_id")["time_utc"].max().rename("last_reading_utc")
    )
    live_stations = newest.reset_index()
    stations = stations.assign(
        first_hour_utc=live_hourly["time_utc"].min(),
        last_hour_utc=live_hourly["time_utc"].max(),
        last_reading_utc=stations["station_id"].map(newest),
    )
    write(stations, out / "stations.parquet")
    write(live_hourly, out / "live_hourly.parquet")
    write(aqi_live, out / "aqi_live.parquet")
    write(live_stations, out / "live_stations.parquet")
    # The same week as "history", so the Data Explorer and charts have data.
    write(live_hourly, out / "hourly.parquet")
    write(aqi_live, out / "aqi_hourly.parquet")

    write(
        ours(pd.read_parquet(src / "forecast_stations.parquet")),
        out / "forecast_stations.parquet",
    )
    wind = pd.read_parquet(src / "forecast_wind.parquet")
    wind = wind[(wind["kind"] == "grid") | wind["id"].isin(STATIONS)]
    write(wind, out / "forecast_wind.parquet")
    write(ours(pd.read_parquet(src / "pm25_cycle.parquet")), out / "pm25_cycle.parquet")
    write(ours(pd.read_parquet(src / "cams" / "stations_forecast.parquet")),
          out / "cams" / "stations_forecast.parquet")  # fmt: skip

    fires = pd.read_parquet(src / "fires.parquet")
    fires = fires[
        (fires["date"].astype(str) >= FIRST_DAY)
        & (fires["date"].astype(str) <= LAST_DAY)
    ]
    write(fires, out / "fires.parquet")
    sat = pd.read_parquet(src / "satellite.parquet")
    newest_day = pd.to_datetime(sat["date"]).max()
    sat = sat[
        pd.to_datetime(sat["date"]) > newest_day - pd.Timedelta(days=SATELLITE_DAYS)
    ]
    write(sat, out / "satellite.parquet")

    for name in ("industries", "industry_clusters", "news_places"):
        write(pd.read_parquet(src / f"{name}.parquet"), out / f"{name}.parquet")
    geo = pd.read_parquet(src / "features" / "station_geography.parquet")
    write(geo[geo["id"].isin(STATIONS)], out / "features" / "station_geography.parquet")

    boundary = max((args.src / "raw" / "boundaries").glob("osm_andhra_pradesh_*.json"))
    dest = args.out / "raw" / "boundaries" / boundary.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(boundary, dest)
    print(f"{dest.relative_to(ROOT)}: OSM boundary of AP")
    info = {"stations": STATIONS, "first_day_ist": FIRST_DAY, "last_day_ist": LAST_DAY,
            "satellite_days": SATELLITE_DAYS}  # fmt: skip
    (args.out / "sample_info.json").write_text(json.dumps(info, indent=1) + "\n")


if __name__ == "__main__":
    main()
