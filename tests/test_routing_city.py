"""Tests for city-scale routing (docs/routing_city.md): busy-road factors for walking and
cycling, the quiet-street route, and the street-scale city surface.

Run: .venv/bin/python -m pytest tests/test_routing_city.py
"""

import numpy as np
import pandas as pd
import pytest

from backend.services import trips as tp
from backend.services.city_surface import CitySurfaceRepository
from pipeline import city_surface as cs
from tests.test_routes import gh_path
from tests.test_trips import A, make_field

# A 4-segment road due east from A, one grid cell, PM2.5 50.
ROAD = [(A[1] + 0.005 * i, A[0]) for i in range(5)]


def path(minutes, busy_ranges, km=2.0, coords=ROAD):
    p = gh_path(coords, km, minutes)
    p["details"]["road_class"] = [[a, b, "primary" if (a, b) in busy_ranges else "residential"]
                                  for a, b in zip(range(len(coords) - 1), range(1, len(coords)))]  # fmt: skip
    return p


def field():
    return make_field({A: 50.0})


def test_walk_and_cycle_split_busy_and_quiet_factors():
    walk, car = tp.MODES["walk"], tp.MODES["car"]
    assert walk.factors(0.5) == pytest.approx((1.4, 1.2))
    assert walk.factors(0.0) == pytest.approx((1.4, 1.0))  # quiet street = ambient air
    assert walk.factors(1.0) == pytest.approx((1.4, 1.4))  # quiet street = busy road
    assert car.factors(0.0) == (0.5, 0.5)  # closed vehicle: no street-level split


def test_busy_segments_and_exposure():
    f = field()
    all_busy = tp.leg_path(path(40, {(0, 1), (1, 2), (2, 3), (3, 4)}), f)
    none_busy = tp.leg_path(path(40, set()), f)
    half = tp.leg_path(path(40, {(0, 1), (1, 2)}), f)
    assert all_busy.busy == [[0, 4]] and none_busy.busy == [] and half.busy == [[0, 2]]
    assert float(half.run_busy_km.sum()) == pytest.approx(
        float(half.run_km.sum()) / 2, rel=0.01
    )
    factors = tp.MODES["walk"].factors(0.5)
    hours = 40 / 60
    assert tp.exposure(all_busy, f, 0, factors) == pytest.approx(50 * 1.4 * hours)
    assert tp.exposure(none_busy, f, 0, factors) == pytest.approx(50 * 1.2 * hours)
    assert tp.exposure(half, f, 0, factors) == pytest.approx(50 * 1.3 * hours)


def test_city_factor_scales_the_pm25():
    f = field()
    plain = tp.leg_path(path(40, set()), f)
    city = tp.leg_path(path(40, set()), f, city=lambda la, lo: np.full(len(la), 1.2))
    factors = tp.MODES["walk"].factors(0.5)
    assert tp.exposure(city, f, 0, factors) == pytest.approx(
        1.2 * tp.exposure(plain, f, 0, factors)
    )


def test_quiet_route_is_capped_and_must_avoid_enough_busy_road():
    f = field()
    factors = tp.MODES["walk"].factors(0.5)
    fast = tp.leg_path(path(20, {(0, 1), (1, 2), (2, 3), (3, 4)}), f)  # 2 km busy
    quiet_ok = tp.leg_path(path(24, set()), f)  # +20 %: within the cap
    quiet_far = tp.leg_path(path(40, set()), f)  # +100 %: too long
    q = tp.choose([[fast, quiet_ok, quiet_far]], f, 0, factors, "quiet")
    assert q.paths[0] is quiet_ok
    q = tp.choose([[fast, quiet_far]], f, 0, factors, "quiet")
    assert q.paths[0] is fast  # the only quiet one is too long
    nearly = tp.leg_path(path(21, {(0, 1), (1, 2), (2, 3), (3, 4)}, km=1.95), f)
    nearly.run_busy_km = fast.run_busy_km - 0.05 / len(fast.run_busy_km)  # only 50 m less
    q = tp.choose([[fast, nearly]], f, 0, factors, "quiet")
    assert q.paths[0] is fast


def test_trip_route_reports_busy_km_and_the_exposure_range():
    f = field()
    walk = tp.MODES["walk"]
    p = tp.leg_path(path(40, {(0, 1), (1, 2)}), f)
    choice = tp.Choice([p], [0.0], [tp.exposure(p, f, 0, walk.factors(0.5))])
    r = tp.to_trip_route(choice, f, walk, [], walk.factors(0.5))
    assert r.busy == [[0, 2]] and r.busy_km == pytest.approx(
        float(p.run_busy_km.sum()), abs=0.01
    )
    assert r.exposure_low < r.exposure < r.exposure_high
    assert r.breathed_pm25 == pytest.approx(50 * 1.3, abs=0.1)


# ------------------------------------------------------------------ city surface


def test_city_groups_need_three_active_stations_close_together():
    now = pd.Timestamp("2026-10-13", tz="UTC")
    st = pd.DataFrame({
        "station_id": [1, 2, 3, 4, 5, 6],
        "city": ["V", "V", "V", "X", "Y", "Y"],
        "latitude": [16.50, 16.53, 16.55, 17.7, 13.6, 13.67],
        "longitude": [80.61, 80.59, 80.65, 83.3, 79.4, 79.35],
        "last_reading_utc": [now, now, now, now, now, now - pd.Timedelta(days=90)],
    })  # fmt: skip
    groups = cs.city_groups(st, now - pd.Timedelta(days=60))
    assert groups == {"v": [1, 2, 3]}


def test_correction_is_the_residual_near_a_station_and_fades_away():
    near = cs.correction([16.5], [80.6], [16.5], [80.6], [10.0])[0]
    far = cs.correction([16.7], [80.6], [16.5], [80.6], [10.0])[0]  # 22 km away
    assert near == pytest.approx(10.0, rel=0.02)
    assert abs(far) < 0.3


def test_city_repository_factor(tmp_path):
    vals = np.full((2, 3), 60.0, dtype=np.float32)
    pd.DataFrame([{"city": "vijayawada", "day": pd.Timestamp("2026-10-13").date(), "lat0": 16.5,
                   "lon0": 80.6, "step": 0.003, "nx": 3, "ny": 2, "n_stations": 4,
                   "values": vals.ravel().tolist()}]).to_parquet(tmp_path / "city_surface.parquet")  # fmt: skip
    repo = CitySurfaceRepository(tmp_path)
    (g,) = repo.grids()
    assert (g.city, g.nx, g.ny) == ("vijayawada", 3, 2)
    state = lambda la, lo: np.full(len(la), 50.0)
    f = repo.factor([16.501, 16.9], [80.601, 80.601], state)
    assert f == pytest.approx([1.2, 1.0])  # inside: 60 / 50; outside the grid: 1
