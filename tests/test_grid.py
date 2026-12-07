"""Tests for the estimated-PM2.5 grid: pipeline/grid_pm25.py and the /grid endpoints.

Run: .venv/bin/python -m pytest tests/test_grid.py
"""

import h3
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from pipeline import grid_pm25 as gp
from tests.test_api import aqi_rows, hourly_rows, station_rows


def stations(n):
    return pd.DataFrame(
        {"latitude": 15 + np.arange(n) * 0.5, "longitude": np.full(n, 80.0)},
        index=pd.Index(np.arange(1, n + 1), name="station_id"),
    )


def test_daily_means_need_16_hours_per_ist_day():
    t = pd.date_range("2025-12-31 18:30", periods=20, freq="h", tz="UTC")  # 1 Jan IST
    pm = pd.DataFrame({"station_id": 1, "time_utc": t, "value": 30.0})
    d = gp.daily_means(pd.concat([pm, pm.iloc[:15].assign(station_id=2)]))
    assert d["station_id"].tolist() == [1]  # station 2 has only 15 hours
    assert d["day"].iat[0] == pd.Timestamp("2026-01-01") and d["value"].iat[0] == 30


def test_daily_grid_idw_power_1_and_min_stations():
    st = stations(6)
    days = pd.Timestamp("2026-01-01"), pd.Timestamp("2026-01-02")
    daily = pd.concat(
        [
            pd.DataFrame({"station_id": st.index, "day": days[0], "value": 40.0}),
            pd.DataFrame({"station_id": st.index[:5], "day": days[1], "value": 40.0}),
        ]
    )
    daily.loc[daily["station_id"] == 1, "value"] = 100.0
    clat, clon = np.array([15.0, 25.0]), np.array([80.0, 80.0])
    g = gp.daily_grid(daily, st, clat, clon)
    assert g["day"].unique().tolist() == [days[0]]  # day 2 has 5 stations only
    at_station = g.iloc[0]
    assert at_station["pm25"] == pytest.approx(100, abs=0.1)  # a cell on a station
    assert at_station["nearest_km"] == 0 and at_station["n_stations"] == 6
    assert at_station["category"] == 3  # PM2.5 100 -> sub-index 233 -> Poor
    far = g.iloc[1]
    dist = gp.haversine_km(25.0, 80.0, st["latitude"].to_numpy(), 80.0)
    w = 1 / dist
    expected = (w * np.where(st.index == 1, 100.0, 40.0)).sum() / w.sum()
    assert far["pm25"] == pytest.approx(expected, abs=0.05)
    assert far["category"] == 1  # Satisfactory


def write_grid(directory):
    cells = [h3.latlng_to_cell(16.5, 80.5, 6), h3.latlng_to_cell(17.0, 82.0, 6)]
    pd.DataFrame(
        {"cell": np.arange(2, dtype="uint16"), "h3": cells, "lat": [16.5, 17.0],
         "lon": [80.5, 82.0]}
    ).to_parquet(directory / gp.CELLS_FILE)  # fmt: skip
    rows = []
    for day in ("2026-09-30", "2026-10-01", "2026-10-02"):
        for cell, pm25, km in [(0, 45.04, 3), (1, 95.0, 80)]:
            rows.append((pd.Timestamp(day), cell, pm25, km, 2 if pm25 > 90 else 1, 7))
    pd.DataFrame(
        rows, columns=["day", "cell", "pm25", "nearest_km", "category", "n_stations"]
    ).to_parquet(directory / gp.DAILY_FILE)
    return cells


@pytest.fixture
def data_dir(tmp_path):
    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    return tmp_path


def test_grid_endpoints_503_without_files_and_rest_of_api_works(data_dir):
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    assert client.get("/api/v1/grid/cells").status_code == 503
    assert client.get("/api/v1/grid/pm25").status_code == 503
    assert client.get("/api/v1/stations").status_code == 200


def test_grid_cells_and_days(data_dir):
    cells = write_grid(data_dir)
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    body = client.get("/api/v1/grid/cells").json()
    assert body["h3"] == cells and body["h3_resolution"] == 6
    assert len(body["boundary"][0]) == 6 and len(body["boundary"][0][0]) == 2

    # The 24 hours up to 2 Oct 12:00-13:00 IST overlap the IST days 1 and 2 Oct.
    body = client.get(
        "/api/v1/grid/pm25", params={"end": "2026-10-02T06:30:00Z", "days": 1}
    ).json()
    assert [d["date"] for d in body["days"]] == ["2026-10-01", "2026-10-02"]
    day = body["days"][0]
    assert day["pm25"] == [45.0, 95.0] and day["category"] == [1, 2]
    assert day["far"] == [False, True] and day["n_stations"] == 7
    assert body["far_km"] == 50 and body["categories"][1] == "Satisfactory"
    assert (body["first_date"], body["last_date"]) == ("2026-09-30", "2026-10-02")

    newest = client.get("/api/v1/grid/pm25").json()  # default: the newest grid day
    assert [d["date"] for d in newest["days"]] == ["2026-10-02"]
    assert client.get("/api/v1/grid/pm25", params={"days": 9}).status_code == 422
