"""API tests on a small made-up dataset (no real data needed).

Run: .venv/bin/python -m pytest tests/test_api.py
"""

from datetime import UTC, datetime

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from backend.services.routes import RouterUnavailable
from pipeline.aqi import POLLUTANTS

T0 = pd.Timestamp("2026-09-30 18:30", tz="UTC")  # first hour: 1 Oct 00:00-01:00 IST
LAST = T0 + pd.Timedelta(hours=47)  # newest AQI hour (station 1)


def station_rows():
    return pd.DataFrame(
        {
            "station_id": pd.array([1, 2, 3], dtype="int32"),
            "name": ["A - APPCB", "B - APPCB", "C - APPCB"],
            "station": ["A", "B", "C"],
            "city": ["Acity", "Bcity", "Ccity"],
            "latitude": [16.5, 17.0, 14.0],
            "longitude": [80.5, 82.0, 79.0],
            "source_location_ids": ["1", "2", "3"],
            "first_hour_utc": [T0, T0, pd.NaT],
            "last_hour_utc": [LAST, T0 + pd.Timedelta(hours=17), pd.NaT],
            "last_reading_utc": [
                LAST + pd.Timedelta(minutes=30),
                T0 + pd.Timedelta(hours=17, minutes=45),
                pd.NaT,
            ],
            "n_hours_pm25": pd.array([48, 18, 0], dtype="int32"),
            "parameters": ["pm25,so2", "pm25", ""],
        }
    )


def aqi_rows():
    """Station 1: 48 hours, AQI 60 except 512 at hour 10. Station 2: ends at hour 17
    (30 h before the newest AQI -> stale). Station 3: nothing."""
    rows = []
    for sid, n in [(1, 48), (2, 18)]:
        for h in range(n):
            aqi = 512 if (sid, h) == (1, 10) else 60
            rows.append(
                {
                    "station_id": sid,
                    "time_utc": T0 + pd.Timedelta(hours=h),
                    "aqi": aqi,
                    "category": "Severe" if aqi > 400 else "Satisfactory",
                    "prominent": "pm25",
                    "n_subindices": 3,
                    "reason": None,
                }
            )
    df = pd.DataFrame(rows)
    df["station_id"] = df["station_id"].astype("int32")
    df["aqi"] = df["aqi"].astype("Int16")
    for p in POLLUTANTS:
        df[f"si_{p}"] = 100.0 if p == "pm25" else float("nan")
        df[f"conc_{p}"] = float("nan")
    return df


def hourly_rows():
    """Station 1, last 3 hours: PM2.5 with one invalid hour and one PM spike (kept);
    SO2 with one spike (gas spikes are hidden)."""
    t = [LAST - pd.Timedelta(hours=k) for k in (2, 1, 0)]
    rows = [
        ("pm25", t[0], 40.0, "ok", True),
        ("pm25", t[1], 41.0, "stuck", False),
        ("pm25", t[2], 300.0, "spike", True),
        ("so2", t[0], 10.0, "ok", True),
        ("so2", t[1], 800.0, "spike", True),
        ("so2", t[2], 11.0, "ok", True),
    ]
    df = pd.DataFrame(rows, columns=["parameter", "time_utc", "value", "flag", "valid"])
    df["station_id"] = pd.array([1] * len(df), dtype="int32")
    df["unit"] = "µg/m³"
    df["n_readings"] = 4
    return df


@pytest.fixture
def client(tmp_path):
    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    return TestClient(create_app(Settings(data_dir=tmp_path)))


def test_stations_have_status_relative_to_newest_reading(client):
    body = client.get("/api/v1/stations").json()
    assert body["reference_utc"] == "2026-10-02T17:30:00Z"
    status = {s["id"]: s["status"] for s in body["stations"]}
    assert status == {1: "active", 2: "stale", 3: "no_data"}
    assert {s["id"]: s["aqi_current"] for s in body["stations"]} == {
        1: True,
        2: False,
        3: False,
    }
    a = body["stations"][0]["latest"]
    assert (
        a["time_utc"] == "2026-10-02T17:30:00Z"
        and a["until_utc"] == "2026-10-02T18:30:00Z"
    )
    assert (a["aqi"], a["aqi_display"]) == (60, "60")


def test_station_reporting_again_is_active_without_a_current_aqi(tmp_path):
    """Recent readings but no recent 24-h AQI (back after a gap: the window needs 16 hours):
    the station is active, its old AQI is not current, and News does not call it silent."""
    rows = station_rows()
    rows.loc[1, "last_reading_utc"] = LAST + pd.Timedelta(
        minutes=15
    )  # AQI ends 30 h earlier
    rows.to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly = hourly_rows()
    back = hourly[hourly["parameter"] == "pm25"].tail(1).assign(  # one new hour at station 2
        station_id=pd.array([2], dtype="int32"), time_utc=LAST - pd.Timedelta(hours=1), value=35.0, flag="ok"
    )  # fmt: skip
    pd.concat([hourly, back], ignore_index=True).to_parquet(tmp_path / "hourly.parquet")
    api = TestClient(create_app(Settings(data_dir=tmp_path)))
    two = api.get("/api/v1/stations").json()["stations"][1]
    assert (two["status"], two["aqi_current"]) == ("active", False)
    assert two["latest"]["aqi"] == 60  # still there, as the last AQI
    status = api.get("/api/v1/status").json()
    assert (status["stations_active"], status["stations_stale"]) == (2, 0)
    news = api.get("/api/v1/news", params={"type": "update"}).json()
    assert not [i for i in news["items"] if i["title"].startswith("Station silent")]
    # Its panel ends at the newest hour with values, not at the old AQI.
    series = api.get("/api/v1/stations/2/series", params={"days": 1}).json()
    assert series["end_utc"] == "2026-10-02T16:30:00Z"
    assert (series["values"]["pm25"][-1], series["aqi"][-1]) == (35.0, None)
    # A station with a current AQI still ends at its AQI hour.
    assert (
        api.get("/api/v1/stations/1/series").json()["end_utc"] == "2026-10-02T17:30:00Z"
    )


def test_aqi_above_500_is_displayed_as_500_plus(client):
    body = client.get("/api/v1/aqi", params={"time": "2026-10-01T04:45:00Z"}).json()
    assert body["time_utc"] == "2026-10-01T04:30:00Z"  # its IST clock hour (10:00 IST)
    one = next(s for s in body["stations"] if s["id"] == 1)
    assert (one["aqi"], one["aqi_display"]) == (512, "500+")
    three = next(s for s in body["stations"] if s["id"] == 3)
    assert three["aqi"] is None and three["aqi_display"] is None


def test_time_without_zone_is_utc_and_ist_is_converted(client):
    naive = client.get("/api/v1/aqi", params={"time": "2026-10-01T04:30"}).json()
    ist = client.get("/api/v1/aqi", params={"time": "2026-10-01T10:20+05:30"}).json()
    assert naive["time_utc"] == ist["time_utc"] == "2026-10-01T04:30:00Z"


def test_status_reports_feed_delay(client):
    body = client.get("/api/v1/status").json()
    assert body["latest_data_utc"] == "2026-10-02T18:00:00Z"
    assert body["feed_delayed"] is True  # the fixture is in the past
    assert (body["stations_active"], body["stations_stale"]) == (1, 1)


def test_status_not_delayed_with_fresh_data(client):
    service = client.app.state.service
    now = datetime(2026, 10, 2, 19, 30, tzinfo=UTC)  # 1.5 h after the newest reading
    status = service.status(now=now)
    assert status.feed_delayed is False and status.latest_data_age_hours == 1.5


def test_series_hides_invalid_hours_and_gas_spikes_but_keeps_pm_spikes(client):
    body = client.get("/api/v1/stations/1/series", params={"days": 1}).json()
    assert len(body["times_utc"]) == 24
    assert body["end_utc"] == "2026-10-02T17:30:00Z"  # default: station's newest AQI
    assert body["values"]["pm25"][-3:] == [40.0, None, 300.0]
    assert body["values"]["so2"][-3:] == [10.0, None, 11.0]
    assert body["aqi"][-1] == 60 and body["sub_index"]["pm25"][-1] == 100.0
    assert body["units"]["co"] == "mg/m³"


def test_series_unknown_station_is_404(client):
    assert client.get("/api/v1/stations/999/series").status_code == 404


def test_frames_grid_and_limits(client):
    body = client.get("/api/v1/aqi/frames", params={"days": 2}).json()
    assert body["station_ids"] == [1, 2, 3]
    assert (
        len(body["times_utc"]) == 48 and body["times_utc"][0] == "2026-09-30T18:30:00Z"
    )
    assert body["aqi"][0][10] == 512
    assert body["aqi"][1][17] == 60 and body["aqi"][1][18] is None
    assert all(v is None for v in body["aqi"][2])
    assert client.get("/api/v1/aqi/frames", params={"days": 40}).status_code == 422


def write_live(directory, aqi_last=99, aqi_next=70):
    """Live files: station 1 gets one more hour, and a different AQI for the last one."""
    nxt = LAST + pd.Timedelta(hours=1)
    aqi = aqi_rows()
    live_aqi = aqi[(aqi["station_id"] == 1) & (aqi["time_utc"] == LAST)].copy()
    live_aqi = pd.concat(
        [live_aqi.assign(aqi=aqi_last), live_aqi.assign(time_utc=nxt, aqi=aqi_next)]
    )
    live_aqi["aqi"] = live_aqi["aqi"].astype("Int16")
    live_aqi.to_parquet(directory / "aqi_live.parquet")
    hourly = hourly_rows().iloc[:1].assign(time_utc=nxt, value=55.0)
    hourly.to_parquet(directory / "live_hourly.parquet")
    pd.DataFrame(
        {
            "station_id": pd.array([1], dtype="int32"),
            "last_reading_utc": [nxt + pd.Timedelta(minutes=30)],
        }
    ).to_parquet(directory / "live_stations.parquet")


def test_live_tables_extend_and_override_history(tmp_path, client):
    write_live(tmp_path)
    body = client.get(
        "/api/v1/stations"
    ).json()  # files changed: the API reloads by itself
    assert body["reference_utc"] == "2026-10-02T18:30:00Z"
    one = body["stations"][0]
    assert (one["latest"]["time_utc"], one["latest"]["aqi"]) == (
        "2026-10-02T18:30:00Z",
        70,
    )
    assert one["last_reading_utc"] == "2026-10-02T19:00:00Z"
    last = client.get("/api/v1/aqi", params={"time": "2026-10-02T17:30:00Z"}).json()
    assert next(s for s in last["stations"] if s["id"] == 1)["aqi"] == 99  # live wins
    status = client.get("/api/v1/status").json()
    assert status["latest_data_utc"] == "2026-10-02T19:00:00Z"
    series = client.get("/api/v1/stations/1/series", params={"days": 1}).json()
    assert (
        series["end_utc"] == "2026-10-02T18:30:00Z"
        and series["values"]["pm25"][-1] == 55.0
    )


class FakeRoutes:
    """Stands in for RouteService: fixed answers, no computation."""

    def __init__(self):
        self.calls = []

    def plan(self, origin, destination, mode, lam, day):
        if 999 in (origin, destination):
            raise KeyError(999)
        if 998 in (origin, destination):
            raise RouterUnavailable("GraphHopper not reachable")
        self.calls.append((origin, destination, mode, lam, day))
        route = {
            "time_minutes": 60.0,
            "exposure_index": 10.0,
            "distance_km": 50.0,
            "mean_pm25": 40.0,
            "polyline": [[80.5, 16.5], [82.0, 17.0]],
        }
        return {
            "from": origin, "to": destination, "mode": mode, "lambda": lam,
            "date": "2026-10-01", "note": "test",
            "fastest": route, "cleanest": route | {"time_minutes": 70.0}, "balanced": route,
        }  # fmt: skip


def test_routes_endpoint_contract(client):
    fake = FakeRoutes()
    client.app.state.routes = fake
    r = client.post("/api/v1/routes", json={"from": 1, "to": 2, "mode": "bike"})
    assert r.status_code == 200
    body = r.json()
    assert set(body) >= {"fastest", "cleanest", "balanced", "from", "to", "lambda"}
    assert set(body["fastest"]) >= {"time_minutes", "exposure_index", "polyline"}
    assert body["cleanest"]["time_minutes"] == 70
    assert fake.calls == [(1, 2, "bike", 0.5, None)]  # lambda defaults to 0.5


def test_routes_endpoint_rejects_bad_requests(client):
    client.app.state.routes = FakeRoutes()
    post = lambda body: client.post("/api/v1/routes", json=body).status_code
    assert post({"from": 1, "to": 2, "mode": "plane"}) == 422
    assert post({"from": 1, "to": 1}) == 422
    assert post({"from": 1, "to": 2, "lambda": 1.5}) == 422
    assert post({"from": 1, "to": 999}) == 404
    assert post({"from": 1, "to": 998}) == 503  # routing server down
