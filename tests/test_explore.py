"""Tests for the Data Explorer endpoints (backend/services/explore.py) on a tiny made-up
data folder.

Run: .venv/bin/python -m pytest tests/test_explore.py
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from tests.test_api import aqi_rows, station_rows

DAY1 = pd.Timestamp("2026-09-30 18:30", tz="UTC")  # 1 Oct 2026, 00:00 IST
DAY2 = DAY1 + pd.Timedelta(days=1)


def hourly():
    rows = []
    for sid, start, n, value in [
        (1, DAY1, 24, 40.0), (1, DAY2, 20, 60.0),
        (2, DAY1, 24, 20.0), (2, DAY2, 10, 100.0),  # day 2: too few hours for a daily mean
        (3, DAY1, 24, 30.0), (3, DAY2, 24, 30.0),
    ]:  # fmt: skip
        rows += [
            (sid, start + pd.Timedelta(hours=k), value, "ok", True) for k in range(n)
        ]
    rows.append((1, DAY2 + pd.Timedelta(hours=21), 999.0, "stuck", False))
    df = pd.DataFrame(
        rows, columns=["station_id", "time_utc", "value", "flag", "valid"]
    )
    df["parameter"] = "pm25"
    df["station_id"] = df["station_id"].astype("int32")
    df["unit"] = "µg/m³"
    df["n_readings"] = 4
    return df


@pytest.fixture
def client(tmp_path):
    st = station_rows()
    st["city"] = ["Acity", "Acity", "Ccity"]
    st["first_hour_utc"] = [DAY1 - pd.Timedelta(days=30), DAY1, DAY2]
    st.to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly().to_parquet(tmp_path / "hourly.parquet")
    return TestClient(create_app(Settings(data_dir=tmp_path)))


def get(client, path, **params):
    r = client.get(f"/api/v1/explore/{path}", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_trend_all_ap_needs_three_stations(client):
    body = get(client, "trend", by="all", freq="day")
    # day 2 has only 2 station-days with >= 16 valid hours
    assert body["labels"] == ["2026-10-01"] and body["series"][0]["values"] == [30.0]


def test_trend_per_city_and_station(client):
    city = get(client, "trend", by="city", freq="day")
    series = {s["key"]: s["values"] for s in city["series"]}
    assert series == {"Acity": [30.0, 60.0], "Ccity": [30.0, 30.0]}
    station = get(client, "trend", by="station", freq="month")
    names = {s["key"]: (s["name"], s["values"]) for s in station["series"]}
    assert names["1"] == ("Acity · A", [pytest.approx(50.0)]) and station["labels"] == [
        "2026-10-01"
    ]


def test_completeness(client):
    body = get(client, "completeness", start="2026-10-01", end="2026-10-02")
    daily = {s["id"]: s["daily"] for s in body["stations"]}
    assert daily[1] == [100, 83] and daily[2] == [100, 42]
    assert daily[3] == [None, 100]  # not installed yet on day 1
    assert body["days"] == 2
    r = client.get(
        "/api/v1/explore/completeness",
        params={"start": "2024-01-01", "end": "2026-01-01"},
    )
    assert r.status_code == 422


def test_outliers(client):
    body = get(client, "outliers", parameter="pm25")
    s1 = next(s for s in body["stations"] if s["id"] == 1)
    assert s1["counts"] == {"ok": 44, "stuck": 1} and s1["hours"] == 45
    assert body["invalid"] == ["stuck"] and "stuck" in body["descriptions"]
    assert (
        client.get("/api/v1/explore/outliers", params={"parameter": "no2"}).status_code
        == 404
    )


def test_missing_data_is_503(client, tmp_path):
    (tmp_path / "hourly.parquet").unlink()
    assert client.get("/api/v1/explore/trend").status_code == 503
