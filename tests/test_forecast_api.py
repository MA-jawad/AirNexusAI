"""Tests for GET /api/v1/forecast (backend/services/forecast.py) on a made-up forecast file.

Run: .venv/bin/python -m pytest tests/test_forecast_api.py
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.services import forecast as fc
from tests.test_api import aqi_rows, hourly_rows, station_rows

T0 = pd.Timestamp("2026-10-07 13:30", tz="UTC")


@pytest.fixture
def data_dir(tmp_path):
    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    return tmp_path


def write_forecast(directory):
    rows = []
    for h in (6, 12, 24):
        rows += [
            (1, h, T0, T0 + pd.Timedelta(hours=h), 25.0 + h, 20.0, 2.5, 45.0),
            (2, h, T0, T0 + pd.Timedelta(hours=h), 95.0, 80.0, None, None),
        ]
    df = pd.DataFrame(rows, columns=["station_id", "horizon_h", "issued_utc", "valid_utc",
                                     "pm25_forecast", "pm25_now", "wind_speed", "wind_direction"])  # fmt: skip
    df["weather_source"] = "test"
    df.to_parquet(directory / fc.FORECAST_FILE)


def test_forecast_endpoint(data_dir):
    write_forecast(data_dir)
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    body = client.get("/api/v1/forecast", params={"horizon": 12}).json()
    assert body["horizon_h"] == 12
    assert (
        body["issued_utc"] == "2026-10-07T13:30:00Z"
        and body["valid_utc"] == "2026-10-08T01:30:00Z"
    )
    one, two = body["stations"]
    assert one == {"station_id": 1, "pm25_forecast": 37.0, "pm25_now": 20.0,
                   "category": "Satisfactory", "wind_speed": 2.5, "wind_direction": 45.0,
                   "wind_to": 225.0}  # fmt: skip
    assert two["category"] == "Poor" and two["wind_to"] is None  # 95 -> sub-index 217
    assert client.get("/api/v1/forecast").json()["horizon_h"] == 6  # default
    assert client.get("/api/v1/forecast", params={"horizon": 48}).status_code == 422


def test_forecast_missing_is_503(data_dir):
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    assert client.get("/api/v1/forecast").status_code == 503


@pytest.mark.parametrize(
    "came_from, goes_to", [(0, 180), (90, 270), (225, 45), (360, 180)]
)
def test_arrow_points_where_the_wind_goes(came_from, goes_to):
    assert fc.wind_to(came_from) == goes_to
