"""Tests for the wind field (pipeline/wind.py) and GET /api/v1/grid/wind, /stations/wind.

Run: .venv/bin/python -m pytest tests/test_wind.py
"""

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from pipeline import wind as wd
from tests.test_grid import write_grid
from tests.test_industries_helpers import data_dir  # noqa: F401  (fixture)

T0 = pd.Timestamp("2026-10-01 06:30", tz="UTC")  # hour label (12:00 IST)


def test_meteorological_convention():
    u, v = wd.to_uv(5.0, 0.0)  # wind FROM the north blows south
    assert u == pytest.approx(0) and v == pytest.approx(-5)
    u, v = wd.to_uv(3.0, 270.0)  # from the west blows east
    assert u == pytest.approx(3) and v == pytest.approx(0, abs=1e-9)
    s, d = wd.from_uv(*wd.to_uv(np.array([2.0, 4.0]), np.array([45.0, 200.0])))
    assert np.allclose(s, [2, 4]) and np.allclose(d, [45, 200])


def src(speeds, dirs, lats, lons):
    u, v = wd.to_uv(np.array(speeds), np.array(dirs))
    return pd.DataFrame(
        {"kind": "grid", "id": range(len(u)), "lat": lats, "lon": lons, "u": u, "v": v}
    )


def test_field_idw_of_vectors():
    s = src([4, 4], [90, 90], [16.0, 17.0], [80.0, 81.0])
    f = wd.field(s, np.array([16.5, 16.0]), np.array([80.5, 80.0]))
    assert np.allclose(f.speed, 4) and np.allclose(f.direction, 90)
    # opposite winds cancel halfway (the vector mean is calm), and the nearer one wins
    s = src([4, 4], [0, 180], [16.0, 17.0], [80.0, 80.0])
    f = wd.field(s, np.array([16.5, 16.1]), np.array([80.0, 80.0]))
    assert f.speed[0] == pytest.approx(0, abs=1e-6) and f.direction[1] == pytest.approx(
        0
    )


def write_weather(d):
    """ERA5 at two stations for T0 only (ERA5 time = label + 30 min)."""
    w = d / "weather"
    w.mkdir()
    pd.DataFrame({"id": [1, 2], "lat": [16.5, 17.0], "lon": [80.5, 82.0]}).to_parquet(
        w / "stations_locations.parquet"
    )
    pd.DataFrame({"id": [1, 2], "time_utc": [T0 + wd.ERA5_SHIFT] * 2, "wind_speed_10m": [3.0, 5.0],
                  "wind_direction_10m": [270.0, 270.0]}).to_parquet(w / "stations_hourly_2026.parquet")  # fmt: skip
    return w


def write_forecast(d):
    rows = []
    for h in range(25):
        t = T0 + pd.Timedelta(hours=h)
        rows += [
            ("station", 1, 16.5, 80.5, t, 1.0, 0.0),
            ("grid", 0, 16.75, 81.25, t, 2.0, 0.0),
        ]
    f = pd.DataFrame(
        rows,
        columns=[
            "kind",
            "id",
            "lat",
            "lon",
            "time_utc",
            "wind_speed",
            "wind_direction",
        ],
    )
    f.assign(issued_utc=T0).to_parquet(d / "forecast_wind.parquet")


def test_points_prefer_era5_then_forecast(tmp_path):
    w = write_weather(tmp_path)
    write_forecast(tmp_path)
    p = wd.points(T0, T0 + pd.Timedelta(hours=1), w, tmp_path / "forecast_wind.parquet")
    at0 = p[p["time_utc"] == T0]
    assert set(at0["source"]) == {"ERA5 (Open-Meteo)"} and len(at0) == 2
    at1 = p[p["time_utc"] == T0 + pd.Timedelta(hours=1)]
    assert set(at1["source"]) == {"Open-Meteo forecast (best match)"} and len(at1) == 2


@pytest.fixture
def client(data_dir):  # noqa: F811
    write_grid(data_dir)
    write_forecast(data_dir)
    app = create_app(Settings(data_dir=data_dir))
    app.state.wind._weather = write_weather(data_dir)
    return TestClient(app)


def test_grid_wind_hour_and_forecast(client):
    b = client.get("/api/v1/grid/wind", params={"time": "2026-10-01T06:45:00Z"}).json()
    assert b["mode"] == "hour" and b["time_utc"] == "2026-10-01T06:30:00Z"
    assert b["source"] == "ERA5 (Open-Meteo)" and len(b["lat"]) == len(b["speed"]) > 0
    assert set(b["direction"]) == {270.0} and {
        s["station_id"] for s in b["stations"]
    } == {1, 2}
    f = client.get("/api/v1/grid/wind", params={"horizon": 12}).json()
    assert f["mode"] == "forecast" and f["time_utc"] == "2026-10-01T18:30:00Z"
    assert f["stations"] == [{"speed": 1.0, "direction": 0.0, "station_id": 1}]
    assert client.get("/api/v1/grid/wind", params={"horizon": 48}).status_code == 422
    assert (
        client.get(
            "/api/v1/grid/wind", params={"time": "2019-01-01T00:00:00Z"}
        ).status_code
        == 404
    )


def test_grid_wind_day_and_default(client):
    d = client.get("/api/v1/grid/wind", params={"date": "2026-10-01"}).json()
    assert d["mode"] == "day" and d["date"] == "2026-10-01"
    assert (
        client.get("/api/v1/grid/wind").json()["time_utc"] == "2026-10-01T06:30:00Z"
    )  # the issue hour


def test_stations_wind(client):
    b = client.get("/api/v1/stations/wind").json()
    s1 = next(s for s in b["stations"] if s["station_id"] == 1)
    assert s1["current"] == {
        "speed": 3.0,
        "direction": 270.0,
    }  # ERA5 has the issue hour
    assert [f["horizon_h"] for f in s1["forecast"]] == [6, 12, 24]
    assert s1["forecast"][0]["direction"] == 0.0


def test_wind_503_without_forecast(data_dir):  # noqa: F811
    write_grid(data_dir)
    c = TestClient(create_app(Settings(data_dir=data_dir)))
    assert c.get("/api/v1/stations/wind").status_code == 503
