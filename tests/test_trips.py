"""Tests for the route planner v2: PM2.5 at any time (backend/services/pm25_time.py), the
typical daily cycle (pipeline/pm25_cycle.py) and trips (backend/services/trips.py), with
GraphHopper mocked.

Run: .venv/bin/python -m pytest tests/test_trips.py
"""

from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from types import SimpleNamespace

import h3
import numpy as np
import pandas as pd
import pytest

from backend.services import pm25_time as pt
from backend.services import trips as tp
from backend.services.routes import RouteNotFound
from pipeline import pm25_cycle as pc
from tests.test_routes import gh_path

RES = 6
A, B, C = (
    (16.5, 80.6),
    (16.5, 81.0),
    (16.5, 81.4),
)  # three places 43 km apart, west-east
M1, S1 = (16.5, 80.8), (16.35, 80.8)  # leg 1: direct (dirty) and southern (clean) roads
M2, S2 = (16.5, 81.2), (16.35, 81.2)  # leg 2: the same


def mid(p, q):
    return ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)


def cell(p):
    return h3.latlng_to_cell(*p, RES)


DIRTY = [mid(A, M1), mid(M1, B), mid(B, M2), mid(M2, C)]
CLEAN = [mid(A, S1), mid(S1, B), mid(B, S2), mid(S2, C)]


def make_field(values: dict, cycle=None, fc=None) -> pt.PM25Field:
    """A field over the cells of `values` ({(lat, lon): PM2.5}); flat cycle unless given
    ({(lat, lon): (24,) factors}); fc = (times, {(lat, lon): ratios})."""
    cells = [cell(p) for p in values]
    n = len(cells)
    base = np.array(list(values.values()), dtype=float)
    cyc = np.ones((n, 12, 24))
    for p, f in (cycle or {}).items():
        cyc[cells.index(cell(p)), :, :] = f
    fc_t, fc_ratio = np.empty(0), np.empty((0, n))
    if fc:
        fc_t = np.asarray(fc[0], dtype=float)
        fc_ratio = np.ones((len(fc_t), n))
        for p, r in fc[1].items():
            fc_ratio[:, cells.index(cell(p))] = r
    return pt.PM25Field(
        h3_index={c: i for i, c in enumerate(cells)},
        res=RES,
        base=base,
        base_day=date(2026, 1, 29),
        cycle=cyc,
        cycle_mean=np.nanmean(base[:, None, None] * cyc, axis=0),
        has_cycle=cycle is not None,
        fc_t=fc_t,
        fc_ratio=fc_ratio,
        fc_mean=np.nanmean(base[None] * fc_ratio, axis=1) if fc else np.empty(0),
        issued=None,
    )


def ist(hour: int, day: int = 29) -> float:
    """Epoch seconds of `hour`:00 IST on `day` Jan 2026."""
    return datetime(2026, 1, day, hour, tzinfo=UTC).timestamp() - 19800


# ------------------------------------------------------------------ PM2.5 at any time


def test_sample_uses_cycle_forecast_and_marks_outside():
    p, q = (16.5, 80.7), (16.5, 80.9)
    night = np.ones(24)
    night[0:6] = 2.0
    t0 = ist(12)
    f = make_field(
        {p: 40.0, q: 20.0},
        cycle={p: night},
        fc=([t0, t0 + 6 * 3600], {q: [1.0, 3.0]}),
    )
    idx = f.cells_of(np.array([p[0], q[0], 10.0]), np.array([p[1], q[1], 75.0]))
    assert idx[0] >= 0 and idx[1] >= 0 and idx[2] == -1
    v, src = f.sample(idx[[0, 0]], [ist(2), ist(14, day=30)])  # p at night, next day
    assert v.tolist() == [80.0, 40.0] and src.tolist() == [pt.TYPICAL] * 2
    # q inside the forecast window: linear between the ratios (1 -> 3 over 6 h).
    v, src = f.sample(idx[[1, 1]], [t0 + 3 * 3600, t0 + 6 * 3600 + 1000])
    assert v == pytest.approx([40.0, 60.0]) and src.tolist() == [pt.FORECAST] * 2
    v, src = f.sample([-1], [ist(2, day=30)])  # outside: the mean of the cells
    assert src.tolist() == [pt.NONE] and v[0] == pytest.approx((80 + 20) / 2)


def test_field_from_files(tmp_path):
    p, q = (16.5, 80.7), (17.7, 83.2)  # two cells near two stations
    cells = [cell(p), cell(q)]
    stations = pd.DataFrame(
        {"station_id": [1, 2], "latitude": [p[0], q[0]], "longitude": [p[1], q[1]]}
    )
    stations.to_parquet(tmp_path / "stations.parquet")
    rows = []
    for s, peak in ((1, 0), (2, 12)):
        prof = np.ones(24)
        prof[peak] = 3.0
        rows += [
            {
                "station_id": s,
                "month": m,
                "hour_ist": h,
                "factor": prof[h] / prof.mean(),
                "days": 30,
                "level": "station-month",
            }
            for m in range(1, 13)
            for h in range(24)
        ]
    pd.DataFrame(rows).to_parquet(tmp_path / "pm25_cycle.parquet")
    issued = pd.Timestamp("2026-01-29 06:30", tz="UTC")
    pd.DataFrame(
        {
            "station_id": [1, 1, 1, 2],
            "horizon_h": [6, 12, 24, 6],
            "issued_utc": [issued] * 4,
            "valid_utc": [issued + pd.Timedelta(hours=h) for h in (6, 12, 24, 6)],
            "pm25_forecast": [100.0, 25.0, 50.0, 40.0],
            "pm25_now": [50.0, 50.0, 50.0, 20.0],
        }
    ).to_parquet(tmp_path / "forecast_stations.parquet")
    grid = SimpleNamespace(
        date_range=lambda: (date(2026, 1, 1), date(2026, 1, 29)),
        method=lambda: "xgb",
        cells=lambda: SimpleNamespace(h3=cells, h3_resolution=RES),
        days=lambda a, b: pd.DataFrame(
            {"cell": [0, 1], "pm25": [50.0, 20.0], "nearest_km": [1.0, 1.0]}
        ),
    )
    heat = SimpleNamespace(
        station_day_means=lambda day: pd.Series({1: 50.0, 2: 20.0}, name="mean")
    )
    f = pt.PM25TimeService(grid, heat, tmp_path).field()
    assert f.base_day == date(2026, 1, 29) and f.has_cycle
    assert f.cycle.mean(axis=2) == pytest.approx(np.ones((2, 12)))  # daily level kept
    assert (
        f.cycle[0, 0, 0] > 2 and f.cycle[1, 0, 12] > 2
    )  # each cell: its station's peak
    # Forecast times: the middle of each hour; horizons 0, 6, 12, 24.
    assert (f.fc_t - issued.timestamp()).tolist() == [1800, 23400, 45000, 88200]
    assert f.issued == issued.to_pydatetime()
    assert f.forecast_until == datetime(2026, 1, 30, 7, 30, tzinfo=UTC)
    v, src = f.sample([0], [issued.timestamp() + 6.5 * 3600])
    assert src[0] == pt.FORECAST and v[0] == pytest.approx(99, rel=0.02)  # ~100 at p


def test_typical_cycle_levels():
    rows = []
    for s, days in ((1, 25), (2, 5)):  # station 2: too few days in January
        for h in range(24):
            rows.append({"station_id": s, "month": 1, "hour_ist": h,
                         "ratio": 2.0 if h == 3 else 1.0, "days": days})  # fmt: skip
    for m in range(2, 13):  # station 2 has enough days over the year
        rows += [{"station_id": 2, "month": m, "hour_ist": h,
                  "ratio": 1.5 if h == 20 else 1.0, "days": 10} for h in range(24)]  # fmt: skip
    out = pc.profiles(pd.DataFrame(rows))
    jan = out[out["month"] == 1].set_index(["station_id", "hour_ist"])
    assert jan.loc[(1, 0), "level"] == "station-month"
    assert jan.loc[(2, 0), "level"] == "station"  # its all-year profile
    assert jan.loc[(0, 0), "level"] == "state"
    assert (
        jan.loc[(1, 3), "factor"] == jan.xs(1)["factor"].max()
    )  # the peak stays at 03
    assert jan.loc[(1, 2), "factor"] > jan.loc[(1, 10), "factor"]  # smoothed into 02
    assert out.groupby(["station_id", "month"])[
        "factor"
    ].mean().to_numpy() == pytest.approx(1)
    assert pc.smooth(np.ones(24)).tolist() == [1.0] * 24


# ------------------------------------------------------------------ trips


def path_through(stops, minutes):
    km = sum(float(tp.haversine_km(a[0], a[1], b[0], b[1])) for a, b in pairwise(stops))
    return gh_path([(lo, la) for la, lo in stops], km, minutes)


class FakeRouter:
    """Per leg: a direct road (fast, dirty) and a southern one (10 min slower, clean)."""

    def __init__(self, missing=None):
        self.roads = {(A, B): (M1, S1), (B, C): (M2, S2)}
        self.calls = []
        self.missing = missing  # GraphHopper message for this leg, if any

    def route(self, points, profile, alternatives=False):
        self.calls.append((tuple(points), profile, alternatives))
        a, b = points[0], points[-1]
        if self.missing and (a, b) == self.missing[0]:
            raise RouteNotFound(self.missing[1])
        direct, south = self.roads[(a, b)]
        if len(points) == 2:
            return [path_through([a, direct, b], 60), path_through([a, south, b], 70)]
        return [path_through([a, points[1], b], 90)]  # via point: slow, filtered out


def field(cycle=None, fc=None):
    values = {p: 100.0 for p in DIRTY} | {p: 30.0 for p in CLEAN}
    return make_field(values, cycle, fc)


def trip_service(router, f):
    return tp.TripService(router, None, SimpleNamespace(field=lambda: f))


def test_cleanest_by_breathed_pm25_and_leg_by_leg_choice():
    router = FakeRouter()
    svc = trip_service(router, field())
    now = datetime.now(UTC).replace(microsecond=0)
    with pytest.raises(ValueError):  # more than 7 days ahead
        svc.plan([A, B, C], "car", 0.5, now + timedelta(days=8))
    depart = now + timedelta(hours=1)
    plan = svc.plan([A, B, C], "car", 0.5, depart)
    # Alternatives per leg, two points each; the via points beside the legs are not on the
    # grid's cells (no estimate there), so no via requests.
    assert sorted(c[0] for c in router.calls) == [(A, B), (B, C)]
    assert all(c[2] and c[1] == "car" for c in router.calls)
    f, cl = plan.fastest, plan.cleanest
    assert f.time_minutes == 120 and cl.time_minutes == 140
    # Car factor 0.5: fastest 0.5 x 100 x 2 h; cleanest 0.5 x 30 x 7/3 h.
    assert f.exposure == pytest.approx(100.0) and cl.exposure == pytest.approx(35.0)
    assert f.mean_pm25 == pytest.approx(100) and f.breathed_pm25 == pytest.approx(50)
    assert plan.balanced.same_as is None and plan.cleanest.same_as == "balanced"
    assert [leg.time_minutes for leg in cl.legs] == [70, 70]
    assert cl.legs[1].arrive_utc == depart + timedelta(minutes=140) == cl.arrive_utc
    assert plan.mode_factor == 0.5 and plan.candidates == 4
    # Runs cover the joined polyline: leg 2 starts where leg 1 ends (shared point).
    assert len(cl.polyline) == 5 and [(r.start, r.end) for r in cl.runs] == [
        (0, 1), (1, 2), (2, 3), (3, 4)]  # fmt: skip
    assert {r.source for r in cl.runs} == {"typical"} and cl.runs[0].pm25 == 30
    # Google Maps: the stop B, plus shaping points on the southern roads, in order.
    wps = cl.google_waypoints
    assert [round(x, 2) for x in wps[1]] == [B[0], B[1]] and len(wps) == 3
    assert wps[0][0] < 16.45 and wps[2][0] < 16.45  # on the southern roads
    assert f.google_waypoints == [[B[0], B[1]]]  # the fastest: only the stop


def test_balanced_trades_time_against_exposure():
    legs = trip_service(FakeRouter(), field()).legs([A, B], "car", field())
    assert len(legs[0]) == 2
    depart = ist(10)
    # λ = 0: fastest; λ = 1: cleanest.
    assert tp.plan_choices(legs, field(), depart, 0.5, 0.0)["balanced"].minutes == 60
    assert tp.plan_choices(legs, field(), depart, 0.5, 1.0)["balanced"].minutes == 70


def forecast_field(now: datetime, hours: float, start_h: float = -1.0, cycle=None):
    """All cells: a forecast from `start_h` to `hours` after now, falling from 3 x to 1 x."""
    t = now.timestamp() + 3600 * np.array([start_h, hours])
    return field(cycle=cycle, fc=(t, {p: np.array([3.0, 1.0]) for p in CLEAN + DIRTY}))


def test_no_forecast_means_no_timing_advice():
    # The typical cycle alone would point at a much cleaner hour: it must not become advice.
    night = np.ones(24)
    night[0:12] = 5.0
    f = field(cycle={p: night for p in CLEAN + DIRTY})
    assert f.forecast_until is None
    plan = trip_service(FakeRouter(), f)
    out = plan.best_times([A, B], "two_wheeler", 0.5, None, hours=24)
    assert out.advice_available is False and out.no_advice_reason == "no_forecast"
    assert out.options == [] and out.best == [] and out.top == []


def test_an_ended_forecast_gives_no_timing_advice():
    f = forecast_field(datetime.now(UTC), -2.0, start_h=-8.0)
    out = trip_service(FakeRouter(), f).best_times([A, B], "two_wheeler", 0.5, None, hours=24)
    assert out.advice_available is False and out.top == []
    assert out.no_advice_reason == "no_forecast"


def test_no_advice_when_the_forecast_ends_before_the_trip_can_arrive():
    # Leaving now would already run past the forecast (trips here take 60-70 min).
    f = forecast_field(datetime.now(UTC), 0.25)
    out = trip_service(FakeRouter(), f).best_times([A, B], "two_wheeler", 0.5, None, hours=24)
    assert out.advice_available is False and out.options == []
    assert out.no_advice_reason == "trip_too_long"


def test_best_time_stops_where_the_forecast_ends():
    # Past the forecast the cycle is 100 x cleaner: those hours must not be scored or advised.
    now = datetime.now(UTC)
    f = forecast_field(now, 6.0, cycle={p: np.full(24, 0.01) for p in CLEAN + DIRTY})
    out = trip_service(FakeRouter(), f).best_times([A, B], "two_wheeler", 0.5, None, hours=24)
    last = out.options[-1].depart_utc
    assert out.advice_available and len(out.options) >= 2 and out.no_advice_reason is None
    assert all(o.forecast_share == 1.0 for o in out.options)
    # 70 min for the slowest route, plus the half-hour margin of sample().
    assert last + timedelta(minutes=70) <= f.forecast_until
    assert all(b.depart_utc <= last for b in out.best + out.top)
    assert all(b.saving_pct < 80 for b in out.best)


def test_the_hour_changes_the_cleanest_road_and_best_time():
    # The southern road's air is 5 x worse from 00:00 to 06:00 IST.
    night = np.ones(24)
    night[0:6] = 5.0
    f = field(cycle={p: night for p in CLEAN})
    svc = trip_service(FakeRouter(), f)
    legs = svc.legs([A, B], "two_wheeler", f)
    at_night = tp.plan_choices(legs, f, ist(1), 1.3, 0.5)["cleanest"]
    at_noon = tp.plan_choices(legs, f, ist(12), 1.3, 0.5)["cleanest"]
    assert at_night.minutes == 60 and at_noon.minutes == 70
    now = datetime.now(UTC)
    svc = trip_service(FakeRouter(), forecast_field(now, 30))
    best = svc.best_times([A, B], "two_wheeler", 0.5, None, hours=24, step_minutes=60)
    assert best.advice_available and best.top
    times = [o.depart_utc for o in best.options]
    assert times[0] <= now + timedelta(seconds=5)  # now first, then on the hour
    assert all(t.minute == 0 and t.second == 0 for t in times[1:]) and len(times) in (
        24,
        25,
    )
    assert times[-1] <= times[0] + timedelta(hours=24)
    fastest = next(b for b in best.best if b.kind == "fastest")
    assert fastest.exposure == min(o.fastest for o in best.options)
    assert fastest.saving_pct >= 0
    # Up to 2 per kind, each at least 5 % below leaving now and 3 h apart.
    for kind in ("fastest", "balanced", "cleanest"):
        top = [b for b in best.top if b.kind == kind]
        assert len(top) <= 2 and all(b.saving_pct >= 5 for b in top)
        if len(top) == 2:
            assert abs(top[0].depart_utc - top[1].depart_utc) >= timedelta(hours=3)


def test_top_departures_are_apart_and_worth_it():
    t0 = datetime(2026, 10, 27, 4, 0, tzinfo=UTC)
    times = [t0 + timedelta(minutes=30 * i) for i in range(10)]
    # now 100; best 80 at +1 h, 81 at +1.5 h (too close), 90 at +4 h, 96 at +4.5 h (< 5 %).
    values = [100, 99, 80, 81, 98, 97, 97, 97, 90, 96]
    assert tp.top_departures(values, times) == [(2, 20.0), (8, 10.0)]
    assert (
        tp.top_departures([100, 97, 96, 98], times[:4]) == []
    )  # nothing saves 5 %: leave now
    assert tp.top_departures([100, 90, 90], times[:3], gap_h=0) == [
        (1, 10.0),
        (2, 10.0),
    ]  # ties: earlier first
    assert tp.top_departures([0, 0], times[:2]) == []


def test_point_errors_and_unroutable_via_points():
    f = field()
    router = FakeRouter(missing=((B, C), "Cannot find point 1: 16.5,81.4"))
    with pytest.raises(tp.TripPointError) as err:
        trip_service(router, f).legs([A, B, C], "car", f)
    assert err.value.point == 2  # leg 2's end = the trip's third point
    other = FakeRouter(missing=((A, B), "Connection between locations not found"))
    with pytest.raises(RouteNotFound):
        trip_service(other, f).legs([A, B], "car", f)
    assert tp.point_error("Cannot find point 0: 1,2", 3).point == 3


def test_shaping_points_follow_where_routes_part():
    fastest = np.array([[80.6, 16.5], [80.8, 16.5], [81.0, 16.5]])
    detour = np.array([[80.6, 16.5], [80.8, 16.35], [81.0, 16.5]])
    pts = tp.shaping_points(detour, fastest, room=3)
    assert len(pts) == 1 and pts[0][1] == pytest.approx(16.35, abs=0.02)
    assert tp.shaping_points(fastest, fastest, room=3) == []
    assert tp.shaping_points(detour, fastest, room=0) == []


def test_trip_api(tmp_path):
    from fastapi.testclient import TestClient

    from backend.config import Settings
    from backend.main import create_app
    from tests.test_api import aqi_rows, hourly_rows, station_rows

    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    app = create_app(Settings(data_dir=tmp_path))
    app.state.trips = trip_service(FakeRouter(), field())
    api = TestClient(app)
    pts = [{"lat": A[0], "lon": A[1], "label": "A"}, {"lat": B[0], "lon": B[1]}]
    body = {"points": pts, "mode": "two_wheeler", "lambda": 0.5}
    plan = api.post("/api/v1/routes/plan", json=body)
    assert plan.status_code == 200
    out = plan.json()
    assert out["lambda"] == 0.5 and out["mode_factor"] == 1.3
    assert {"fastest", "balanced", "cleanest"} <= set(out)
    best = api.post("/api/v1/routes/best-time", json=body | {"hours": 2})
    assert best.status_code == 200 and best.json()["advice_available"] is False
    assert best.json()["options"] == [] and best.json()["top"] == []
    app.state.trips = trip_service(FakeRouter(), forecast_field(datetime.now(UTC), 30))
    best = api.post("/api/v1/routes/best-time", json=body | {"hours": 2})
    assert best.json()["advice_available"] is True and len(best.json()["options"]) in (4, 5)
    sea = body | {"points": [pts[0], {"lat": 30.0, "lon": 77.0}]}
    r = api.post("/api/v1/routes/plan", json=sea)
    assert r.status_code == 422 and r.json()["detail"]["point"] == 1
    twice = body | {"points": [pts[0], pts[0]]}
    assert api.post("/api/v1/routes/plan", json=twice).status_code == 422
    assert (
        api.post("/api/v1/routes/plan", json=body | {"mode": "plane"}).status_code
        == 422
    )
    late = body | {"depart": "2030-01-01T00:00:00Z"}
    assert api.post("/api/v1/routes/plan", json=late).status_code == 422
    app.state.trips = trip_service(
        FakeRouter(missing=((A, B), "Cannot find point 0: x")), field()
    )
    r = api.post("/api/v1/routes/plan", json=body)
    assert r.status_code == 404 and r.json()["detail"]["point"] == 0


def test_a_forecast_covering_one_departure_gives_no_advice_and_says_why():
    # Trips take 60-70 min. Leave on a half-hour mark, so the next departure is 30 min
    # later; the forecast (+ the 30-min margin) ends 85 min after the first departure.
    now = datetime.now(UTC)
    start = now.replace(minute=30 * (now.minute // 30), second=0, microsecond=0)
    f = forecast_field(now, (start - now).total_seconds() / 3600 + 55 / 60)
    out = trip_service(FakeRouter(), f).best_times([A, B], "two_wheeler", 0.5, start, hours=24)
    assert out.advice_available is False and out.options == []
    assert out.no_advice_reason == "too_few_departures"
