"""Tests for the road routes (backend/services/routes.py) with GraphHopper mocked.

Run: .venv/bin/python -m pytest tests/test_routes.py
"""

from datetime import date
from types import SimpleNamespace

import h3
import httpx
import pandas as pd
import pytest

from backend.services import routes as rt


def gh_path(coords, km, minutes, times_ms=None):
    """A GraphHopper path as /route returns it with points_encoded=false, details=time."""
    n = len(coords)
    times = times_ms or [minutes * 60000 / (n - 1)] * (n - 1)
    return {
        "distance": km * 1000,
        "time": minutes * 60000,
        "points": {"type": "LineString", "coordinates": [list(c) for c in coords]},
        "details": {"time": [[i, i + 1, t] for i, t in enumerate(times)]},
    }


def test_exposure_is_distance_weighted_and_mean_pm25_time_weighted():
    # Two equal segments along the equator: PM2.5 100 on the first, 20 on the second.
    coords = [(80.0, 0.0), (80.1, 0.0), (80.2, 0.0)]
    pm25_at = lambda la, lo: 100.0 if lo < 80.1 else 20.0
    c = rt.score(gh_path(coords, 22.3, 30, times_ms=[600_000, 1_200_000]), pm25_at)
    assert c.exposure == pytest.approx(60.0)  # (100 x d + 20 x d) / 2d
    assert c.mean_pm25 == pytest.approx((100 * 10 + 20 * 20) / 30)  # 10 and 20 minutes
    assert c.km == pytest.approx(22.3) and c.minutes == pytest.approx(30)


def cand(minutes, exposure, km=100.0):
    return rt.Candidate(None, km, minutes, exposure, exposure)


def test_distinct_drops_duplicates_and_slow_detours():
    fast, dup, other, slow = (
        cand(100, 50),
        cand(100.2, 49, 100.3),
        cand(120, 40, 130),
        cand(160, 10),
    )
    assert rt.distinct([slow, other, dup, fast]) == [fast, other]


def test_pick_fastest_cleanest_balanced():
    fast, mid, clean = cand(100, 60), cand(110, 45), cand(140, 40)
    assert rt.pick([fast, mid, clean], 0.5) == (fast, clean, mid)
    assert rt.pick([fast, mid, clean], 0.0)[2] is fast
    assert rt.pick([fast, mid, clean], 1.0)[2] is clean


A, B = (16.5, 80.6), (17.7, 83.2)  # roughly Vijayawada and Visakhapatnam
DIRTY = (17.0, 81.8)  # the direct road passes here
NORTH, SOUTH = rt.via_points(A, B)[1:3]  # the two inner via points


def mid(p, q):
    return ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)


class FakeGrid:
    """Estimated PM2.5 by H3 cell: 90 along the direct road, 20 along the southern road,
    30 at the via points (so they count as land); the day's mean elsewhere."""

    def __init__(self):
        value = {mid(A, DIRTY): 90.0, mid(DIRTY, B): 90.0, mid(A, SOUTH): 20.0,
                 mid(SOUTH, B): 20.0, NORTH: 30.0, SOUTH: 30.0}  # fmt: skip
        self.value = {h3.latlng_to_cell(*p, 6): v for p, v in value.items()}
        self.h3 = sorted(self.value)

    def date_range(self):
        return date(2026, 1, 1), date(2026, 1, 29)

    def days(self, first, last):
        return pd.DataFrame(
            {"cell": range(len(self.h3)), "pm25": [self.value[c] for c in self.h3]}
        )

    def cells(self):
        return SimpleNamespace(h3=self.h3, h3_resolution=6)


class FakeRouter:
    """Direct trip: through DIRTY (fast). Southern via point: a cleaner, slower road.
    Northern via point: no road nearby."""

    def __init__(self):
        self.calls = []

    def route(self, points, profile, alternatives=False):
        self.calls.append((len(points), profile, alternatives))
        if len(points) == 2:
            stops = [A, DIRTY, B]
            km, minutes = 350, 420
        elif points[1] == NORTH:
            raise rt.RouteNotFound("Cannot find point 1")
        else:
            stops, km, minutes = [A, points[1], B], 380, 450
        return [gh_path([(lo, la) for la, lo in stops], km, minutes)]


def service(router):
    station = lambda i, p: SimpleNamespace(id=i, lat=p[0], lon=p[1])
    repo = SimpleNamespace(stations=lambda: [station(1, A), station(2, B)])
    return rt.RouteService(repo, FakeGrid(), router)


def test_plan_scores_real_paths_and_skips_unroutable_via_points():
    router = FakeRouter()
    res = service(router).plan(1, 2, "walk", 0.5, None)
    assert router.calls[0] == (
        2,
        "foot",
        True,
    )  # alternatives, foot profile for walking
    assert all(c[:2] == (3, "foot") for c in router.calls[1:])
    assert res.date == date(2026, 1, 29)  # no day given: the newest
    assert res.fastest.time_minutes == 420 and res.cleanest.time_minutes == 450
    assert res.fastest.exposure_index == 90 and res.cleanest.exposure_index == 20
    assert (
        res.balanced.time_minutes == 450
    )  # λ 0.5: the cleaner road is worth 30 minutes
    assert res.fastest.polyline[0] == [A[1], A[0]]
    assert set(res.model_dump(by_alias=True)) >= {
        "from",
        "to",
        "fastest",
        "cleanest",
        "balanced",
    }


def test_router_errors(monkeypatch):
    client = rt.GraphHopperClient("http://127.0.0.1:9")  # nothing listens there
    with pytest.raises(rt.RouterUnavailable):
        client.route([A, B], "car")
    monkeypatch.setattr(
        httpx,
        "get",
        lambda *a, **k: httpx.Response(400, json={"message": "Cannot find point 0"}),
    )
    with pytest.raises(rt.RouteNotFound, match="Cannot find point 0"):
        client.route([A, B], "car")


def test_get_routes_between_coordinates(tmp_path):
    from fastapi.testclient import TestClient

    from backend.config import Settings
    from backend.main import create_app
    from tests.test_api import aqi_rows, hourly_rows, station_rows

    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    app = create_app(Settings(data_dir=tmp_path))
    app.state.routes = service(FakeRouter())
    client = TestClient(app)
    q = {"from": f"{A[0]},{A[1]}", "to": f"{B[0]},{B[1]}", "mode": "car"}
    fast = client.get("/api/v1/routes", params=q | {"weights": "fastest"}).json()
    clean = client.get("/api/v1/routes", params=q | {"weights": "cleanest"}).json()
    assert fast["route"] == fast["fastest"] and fast["route"]["time_minutes"] == 420
    assert (
        clean["route"] == clean["cleanest"] and clean["route"]["exposure_index"] == 20
    )
    assert (
        fast["origin"] == list(A)
        and fast["candidates"] == 2
        and fast["date"] == "2026-01-29"
    )
    assert client.get("/api/v1/routes", params=q | {"from": "abc"}).status_code == 422
    assert client.get("/api/v1/routes", params=q | {"to": q["from"]}).status_code == 422
    assert (
        client.get("/api/v1/routes", params=q | {"weights": "shortest"}).status_code
        == 422
    )
