"""Daily PM2.5 estimated between stations on the H3 resolution-6 grid of AP (website layer).

IDW (power 1) of the stations' daily means (docs/map_method.md):
- daily means (IST days) of valid hourly PM2.5 per station, kept when the day has at
  least 16 valid hours; history + live tables (live wins for the same station and hour);
- a surface only for days with at least MIN_STATIONS such stations;
- every cell: IDW of the stations reporting that day, the distance to the nearest of
  them, and the CPCB category of the value as a PM2.5 24-h sub-index.

Output in data/processed/:
- grid_cells.parquet: cell (index), h3, lat, lon (cell centres), 4,309 cells;
- grid_pm25_daily.parquet: the layer the API serves: day, cell, pm25 (µg/m³, 0.1 steps),
  nearest_km (whole km), category (0 = Good ... 5 = Severe, CATEGORIES order),
  n_stations, model ("idw"). One row per day and cell, sorted by day;
- grid_pm25_meta.json: which method made the layer (shown by the API).

Run from the project root (after pipeline.clean_history or the live tables; seconds):
    .venv/bin/python -m pipeline.grid_pm25
"""

import json
import logging
import sys

import numpy as np
import pandas as pd

from ml.idw import H3_RES, MIN_HOURS, ap_grid, haversine_km, idw
from pipeline.aqi import CATEGORIES, category, sub_index
from pipeline.clean_openaq import PROCESSED_DIR, not_latest_only

IST = "Asia/Kolkata"
POWER = 1  # inverse distance, not squared: smoother between far-apart stations
MIN_STATIONS = 6  # fewer stations give no surface
CELLS_FILE = "grid_cells.parquet"
DAILY_FILE = "grid_pm25_daily.parquet"
META_FILE = "grid_pm25_meta.json"

log = logging.getLogger("grid_pm25")


def setup_logging() -> None:
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(fmt)
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def hourly_pm25(processed_dir) -> pd.DataFrame:
    """Valid hourly PM2.5 from history + live (live wins): station_id, time_utc, value.

    Hours built from OpenAQ /latest values alone are left out (pipeline.clean_openaq.LATEST_ONLY_SOURCE):
    the daily map uses measured hours only.
    """
    cols = ["station_id", "time_utc", "value", "valid", "source"]
    parts = []
    for name in ("hourly.parquet", "live_hourly.parquet"):
        path = processed_dir / name
        if path.exists():
            parts.append(
                pd.read_parquet(
                    path, columns=cols, filters=[("parameter", "==", "pm25")]
                )
            )
    pm = pd.concat(parts).drop_duplicates(["station_id", "time_utc"], keep="last")
    pm = not_latest_only(pm[pm["valid"]])
    return pm.drop(columns=["valid", "source"])


def daily_means(pm: pd.DataFrame) -> pd.DataFrame:
    """station_id, day (IST date as datetime64), value: days with >= MIN_HOURS hours."""
    day = pm["time_utc"].dt.tz_convert(IST).dt.tz_localize(None).dt.normalize()
    d = pm.groupby([pm["station_id"], day.rename("day")])["value"].agg(["mean", "size"])
    d = d[d["size"] >= MIN_HOURS].rename(columns={"mean": "value"})
    return d[["value"]].reset_index()


def daily_grid(
    daily: pd.DataFrame, stations: pd.DataFrame, clat: np.ndarray, clon: np.ndarray
) -> pd.DataFrame:
    """One row per day with >= MIN_STATIONS stations and cell (see module docstring)."""
    ids = stations.index.to_numpy()
    dist = haversine_km(
        clat[:, None], clon[:, None],
        stations["latitude"].to_numpy()[None, :], stations["longitude"].to_numpy()[None, :],
    )  # fmt: skip
    col = {sid: j for j, sid in enumerate(ids)}
    parts = []
    for day, g in daily.groupby("day"):
        if len(g) < MIN_STATIONS:
            continue
        j = g["station_id"].map(col).to_numpy()
        d = dist[:, j]
        pm25 = idw(d, g["value"].to_numpy(), POWER)
        parts.append(
            pd.DataFrame(
                {
                    "day": day,
                    "cell": np.arange(len(clat), dtype="uint16"),
                    "pm25": pm25.round(1).astype("float32"),
                    "nearest_km": d.min(axis=1).round().astype("uint16"),
                    "n_stations": np.uint8(len(g)),
                }
            )
        )
    out = pd.concat(parts, ignore_index=True)
    out["category"] = categories(out["pm25"])
    return out


def categories(pm25) -> np.ndarray:
    aqi = pd.Series(np.floor(sub_index(pm25, "pm25") + 0.5))
    return pd.Categorical(category(aqi), categories=CATEGORIES).codes.astype("uint8")


def write(grid: pd.DataFrame, path) -> None:
    # cell runs 0..n every day and nearest_km changes smoothly: delta encoding halves the file.
    grid.to_parquet(
        path,
        index=False,
        compression="zstd",
        use_dictionary=["day", "pm25", "n_stations", "category", "model"],
        column_encoding={
            "cell": "DELTA_BINARY_PACKED",
            "nearest_km": "DELTA_BINARY_PACKED",
        },
    )


def main(processed_dir=PROCESSED_DIR) -> pd.DataFrame:
    stations = pd.read_parquet(processed_dir / "stations.parquet").set_index(
        "station_id"
    )
    daily = daily_means(hourly_pm25(processed_dir))
    _, cells, clat, clon = ap_grid()
    grid = daily_grid(daily, stations, clat, clon)
    pd.DataFrame(
        {"cell": np.arange(len(cells), dtype="uint16"), "h3": cells, "lat": clat,
         "lon": clon}
    ).to_parquet(processed_dir / CELLS_FILE, index=False)  # fmt: skip
    grid["model"] = "idw"
    write(grid, processed_dir / DAILY_FILE)
    method = "idw"
    (processed_dir / META_FILE).write_text(json.dumps({"method": method}))
    log.info("layer: %s (%s)", method, grid["model"].value_counts().to_dict())
    days = grid.drop_duplicates("day")
    log.info(
        "%d cells (H3 res %d); %d days with >= %d stations (%s to %s); %d rows",
        len(cells),
        H3_RES,
        len(days),
        MIN_STATIONS,
        days["day"].min().date(),
        days["day"].max().date(),
        len(grid),
    )
    log.info(
        "share of cells more than 50 km from the nearest station: %.0f %%",
        100 * (grid["nearest_km"] > 50).mean(),
    )
    return grid


if __name__ == "__main__":
    setup_logging()
    main()
