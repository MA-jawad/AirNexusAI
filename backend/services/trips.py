"""Healthy trips: the route planner (v2) between any places, with up to 5 stops, a travel
mode and a departure time, scored by the PM2.5 at the time you pass each stretch.

1. Legs: from -> stop 1 -> ... -> to. GraphHopper's alternative routes only work between
   two points (11.1 answers "Currently alternative routes work only with start and end
   point"), so every leg gets its own candidates: GraphHopper's alternatives (up to 3),
   plus routes through a via point beside the leg's middle (VIA_OFFSETS x its straight-line
   length; on AP's grid cells only; legs of MIN_VIA_KM or more). Near-duplicates and paths
   slower than MAX_TIME_FACTOR x the leg's fastest are dropped (backend/services/routes.py).
2. Exposure of a path = mode factor x Σ PM2.5 x hours over its stretches (µg/m³·h), with
   PM2.5 at the time you reach each stretch (backend/services/pm25_time.py). It is the PM2.5
   you breathe over the trip: a longer route only wins if its air is cleaner by more than
   the extra time. Stretches outside the grid count at the AP mean and are marked "none".
3. Choice, leg by leg, each leg starting when the previous one ends:
   fastest = least time; cleanest = least exposure; balanced = least
   (1 - λ) x time / fastest trip time + λ x exposure / cleanest trip exposure.
   Both terms add up over the legs, so the best choice per leg makes the best trip.
4. Best time to leave: the same candidates, chosen again for departures every
   step_minutes over the next hours.

Mode factors: in-vehicle PM2.5 / outdoor (ambient) PM2.5 measured on Delhi's roads,
Goel et al. (2015), Atmospheric Environment 123:129-138, Fig. 3 (docs/routing_v2.md).

Street level (walk and cycle; docs/routing_city.md): Goel et al. measured on an arterial
road, so their factor is the busy-road level. On quieter streets (OSM road class below
secondary) a share QUIET_SHARE of that increment above ambient air is assumed to remain:
0 = ambient air, 1 = as on the busy road. Every route also gets its exposure at both ends of
that range. Walk and cycle candidates also come from the quiet-street profiles (foot_quiet,
bike_quiet). Inside a city with a street-scale surface, PM2.5 is scaled by
city estimate / state estimate (backend/services/city_surface.py).
"""

import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import pairwise

import numpy as np

from backend.models.schemas import (
    BestDeparture,
    BestTimes,
    DepartureScore,
    TripLeg,
    TripPlan,
    TripRoute,
    TripRun,
)
from backend.services.pm25_time import FORECAST, NONE, PM25Field
from backend.services.routes import (
    EARTH_KM,
    MAX_TIME_FACTOR,
    SAME_PATH,
    RouteNotFound,
    haversine_km,
    via_points,
)


@dataclass(frozen=True)
class Mode:
    label: str
    profile: str  # GraphHopper profile
    factor: float  # in-vehicle / outdoor PM2.5 (Goel et al. 2015, Fig. 3)
    quiet_profile: str | None = None  # walk / cycle: quiet-street candidates too
    street_level: bool = False  # breathe outside air: busy / quiet streets differ

    def factors(self, quiet_share: float = 0.5) -> tuple[float, float]:
        """(busy road, quiet street) factors; the same for closed vehicles."""
        if not self.street_level:
            return self.factor, self.factor
        return self.factor, 1 + (self.factor - 1) * quiet_share


MODES = {
    "car": Mode("Car, AC on recirculation, windows closed", "car", 0.5),
    "two_wheeler": Mode("Two-wheeler", "car", 1.3),
    "bus": Mode("Bus (AC or open windows)", "car", 1.2),
    "walk": Mode("Walk", "foot", 1.4, "foot_quiet", True),
    "cycle": Mode("Cycle", "bike", 1.1, "bike_quiet", True),
}
QUIET_SHARE = 0.5  # central assumption; the range uses 0 and 1
QUIET_MAX_EXTRA = 0.25  # the quiet route may take 25 % longer per leg ...
QUIET_MIN_EXTRA_MIN = 3.0  # ... or 3 minutes, whichever is more
QUIET_MIN_AVOID_KM = 0.1  # and must avoid at least this much busy road
BUSY_CLASSES = {"motorway", "trunk", "primary", "secondary"}
KINDS = ("fastest", "balanced", "cleanest")
MIN_VIA_KM = 2.0  # shorter legs: GraphHopper's alternatives only
MAX_DEPART_AHEAD = timedelta(days=7)
SHAPE_STEP_KM = 1.0  # resampling for the Google Maps shaping points
SHAPE_APART_KM = 1.0  # a route further than this from the fastest one differs there
SHAPE_MIN_KM = 3.0  # differing stretches shorter than this get no shaping point
GOOGLE_MAX_WAYPOINTS = 8  # Maps URLs: up to 9 (3 in mobile browsers); keep one spare
CACHE_SIZE = 32
CACHE_TTL = 600.0  # seconds
NOTE = (
    "Road routes from OpenStreetMap (GraphHopper), times without traffic. Exposure = the "
    "mode's in-vehicle factor x estimated outdoor PM2.5 at the time you pass x time. "
    "PM2.5: the station forecast where it covers that time, else the newest daily "
    "estimate with the typical daily cycle; none outside AP."
)


class TripPointError(LookupError):
    """No road near one of the trip's points (`point` is its index)."""

    def __init__(self, point: int, message: str):
        super().__init__(message)
        self.point = point


@dataclass
class LegPath:
    """One road path of a leg, cut into runs of segments inside one grid cell."""

    coords: np.ndarray  # (n, 2) lon, lat
    run_start: np.ndarray  # (r,) first segment of each run
    run_cell: np.ndarray  # (r,) grid row, -1 outside the grid
    run_mid_s: np.ndarray  # (r,) seconds from the leg's start to the run's middle
    run_s: np.ndarray  # (r,) seconds spent in the run
    run_km: np.ndarray  # (r,)
    minutes: float
    km: float
    run_ratio: np.ndarray | None = None  # (r,) city / state estimate (time-weighted)
    run_busy_s: np.ndarray | None = None  # (r,) seconds on busy roads
    run_busy_km: np.ndarray | None = None  # (r,)
    busy: list | None = None  # [start, end] point ranges on busy roads
    profile: str = ""


@dataclass
class Choice:
    """A trip: one path per leg and when each leg starts (epoch seconds)."""

    paths: list[LegPath]
    starts: list[float]
    exposures: list[float]

    @property
    def exposure(self) -> float:
        return float(sum(self.exposures))

    @property
    def minutes(self) -> float:
        return float(sum(p.minutes for p in self.paths))

    @property
    def km(self) -> float:
        return float(sum(p.km for p in self.paths))


def segment_seconds(path: dict, seg_km: np.ndarray) -> np.ndarray:
    """GraphHopper's time details ([from, to, ms] over point indices) per segment, each
    detail spread over its segments by length."""
    seg_ms = np.zeros(len(seg_km))
    for a, b, ms in path.get("details", {}).get("time", []):
        span = seg_km[a:b]
        if len(span):
            seg_ms[a:b] = ms * span / span.sum() if span.sum() > 0 else ms / len(span)
    if seg_ms.sum() == 0 and seg_km.sum() > 0:  # no details: spread the total by length
        seg_ms = path["time"] * seg_km / seg_km.sum()
    return seg_ms / 1000


def busy_segments(path: dict, n_seg: int) -> np.ndarray:
    """Per segment: on a busy road class (GraphHopper's road_class details)."""
    busy = np.zeros(n_seg, dtype=bool)
    for a, b, cls in path.get("details", {}).get("road_class", []):
        if str(cls).lower() in BUSY_CLASSES:
            busy[a:b] = True
    return busy


def leg_path(path: dict, field: PM25Field, city=None, profile: str = "") -> LegPath:
    """`city(lat, lon)` -> city / state factor per point (None: 1 everywhere)."""
    coords = np.asarray(path["points"]["coordinates"], dtype=float)[:, :2]
    lon, lat = coords[:, 0], coords[:, 1]
    seg_km = haversine_km(lat[:-1], lon[:-1], lat[1:], lon[1:])
    seg_s = segment_seconds(path, seg_km)
    mid_lat, mid_lon = (lat[:-1] + lat[1:]) / 2, (lon[:-1] + lon[1:]) / 2
    cell = field.cells_of(mid_lat, mid_lon)
    if len(cell) == 0:
        empty = np.empty(0)
        starts = cells = np.empty(0, dtype=np.int64)
        return LegPath(
            coords,
            starts,
            cells,
            empty,
            empty,
            empty,
            0.0,
            0.0,
            empty,
            empty,
            empty,
            [],
            profile,
        )
    busy = busy_segments(path, len(cell))
    ratio = city(mid_lat, mid_lon) if city is not None else np.ones(len(cell))
    starts = np.r_[0, np.flatnonzero(np.diff(cell) != 0) + 1]
    ends = np.r_[starts[1:], len(cell)]
    cum = np.r_[0.0, np.cumsum(seg_s)]
    run_s = cum[ends] - cum[starts]
    w = np.add.reduceat(seg_s * ratio, starts)
    run_ratio = np.where(
        run_s > 0,
        w / np.where(run_s > 0, run_s, 1),
        np.add.reduceat(ratio, starts) / (ends - starts),
    )
    edges = np.flatnonzero(np.diff(np.r_[0, busy.astype(int), 0]))
    return LegPath(
        coords=coords,
        run_start=starts,
        run_cell=cell[starts],
        run_mid_s=cum[starts] + run_s / 2,
        run_s=run_s,
        run_km=np.add.reduceat(seg_km, starts),
        minutes=path["time"] / 60000,
        km=path["distance"] / 1000,
        run_ratio=run_ratio,
        run_busy_s=np.add.reduceat(seg_s * busy, starts),
        run_busy_km=np.add.reduceat(seg_km * busy, starts),
        busy=[[int(a), int(b)] for a, b in zip(edges[::2], edges[1::2])],
        profile=profile,
    )


def distinct_paths(paths: list[LegPath]) -> list[LegPath]:
    """Drop near-duplicates (distance and time within SAME_PATH) and slow detours."""
    fastest = min(p.minutes for p in paths)
    out: list[LegPath] = []
    for p in sorted(paths, key=lambda p: p.minutes):
        if p.minutes > MAX_TIME_FACTOR * fastest + 0.5:  # +30 s: tiny legs keep options
            continue
        if any(
            abs(p.km - o.km) <= SAME_PATH * max(o.km, 0.01)
            and abs(p.minutes - o.minutes) <= SAME_PATH * max(o.minutes, 0.01)
            for o in out
        ):
            continue
        out.append(p)
    return out


def run_multiplier(path: LegPath, factor) -> np.ndarray:
    """Per run: city factor x breathing factor (`factor`: a number, or (busy, quiet))."""
    busy_f, quiet_f = factor if isinstance(factor, tuple) else (factor, factor)
    ratio = path.run_ratio if path.run_ratio is not None else np.ones(len(path.run_s))
    if path.run_busy_s is None or busy_f == quiet_f:
        return ratio * busy_f
    s = np.where(path.run_s > 0, path.run_s, 1)
    share = np.clip(path.run_busy_s / s, 0, 1)
    return ratio * (share * busy_f + (1 - share) * quiet_f)


def exposure(path: LegPath, field: PM25Field, start: float, factor) -> float:
    """µg/m³·h breathed on `path` when it starts at `start` (epoch seconds)."""
    if len(path.run_s) == 0:
        return 0.0
    value, _ = field.sample(path.run_cell, start + path.run_mid_s)
    return float((value * path.run_s * run_multiplier(path, factor)).sum()) / 3600


def choose(legs, field, depart, factor, kind, lam=0.5, norms=(1.0, 1.0)) -> Choice:
    """One trip for `kind`, leg by leg (each leg starts when the previous one ends)."""
    t = depart
    paths, starts, exps = [], [], []
    for cands in legs:
        if kind == "fastest":
            best = min(cands, key=lambda c: c.minutes)
            e = exposure(best, field, t, factor)
        elif kind == "quiet":  # least busy road within the detour cap; equal: quicker
            quick = min(c.minutes for c in cands)
            cap = max(quick * (1 + QUIET_MAX_EXTRA), quick + QUIET_MIN_EXTRA_MIN)
            ok = [c for c in cands if c.minutes <= cap]
            best = min(ok, key=lambda c: (round(busy_km_of(c), 2), c.minutes))
            fastest = min(cands, key=lambda c: c.minutes)
            if busy_km_of(fastest) - busy_km_of(best) < QUIET_MIN_AVOID_KM:
                best = fastest  # not worth a different route
            e = exposure(best, field, t, factor)
        else:
            es = [exposure(c, field, t, factor) for c in cands]
            if kind == "cleanest":  # equal exposure: the quicker one
                i = min(range(len(cands)), key=lambda k: (es[k], cands[k].minutes))
            else:
                i = min(
                    range(len(cands)),
                    key=lambda k: (
                        (1 - lam) * cands[k].minutes / norms[0] + lam * es[k] / norms[1]
                    ),
                )
            best, e = cands[i], es[i]
        paths.append(best)
        starts.append(t)
        exps.append(e)
        t += best.minutes * 60
    return Choice(paths, starts, exps)


def busy_km_of(path: LegPath) -> float:
    return float(path.run_busy_km.sum()) if path.run_busy_km is not None else 0.0


def plan_choices(legs, field, depart, factor, lam) -> dict[str, Choice]:
    fastest = choose(legs, field, depart, factor, "fastest")
    cleanest = choose(legs, field, depart, factor, "cleanest")
    norms = (max(fastest.minutes, 1e-9), max(cleanest.exposure, 1e-9))
    balanced = choose(legs, field, depart, factor, "balanced", lam, norms)
    return {"fastest": fastest, "balanced": balanced, "cleanest": cleanest}


def resample(coords: np.ndarray, step_km: float) -> tuple[np.ndarray, np.ndarray]:
    """Points every `step_km` along a [lon, lat] polyline, and their distance from the
    start (km)."""
    seg = haversine_km(coords[:-1, 1], coords[:-1, 0], coords[1:, 1], coords[1:, 0])
    cum = np.r_[0.0, np.cumsum(seg)]
    if cum[-1] == 0:
        return coords[:1], np.zeros(1)
    at = np.arange(0, cum[-1] + 1e-9, step_km)
    pts = np.c_[np.interp(at, cum, coords[:, 0]), np.interp(at, cum, coords[:, 1])]
    return pts, at


def shaping_points(route: np.ndarray, fastest: np.ndarray, room: int) -> list[tuple]:
    """Up to `room` (distance along `route` km, lat, lon) points in the middle of the
    stretches where `route` runs more than SHAPE_APART_KM away from `fastest`, so that
    Google Maps follows the same roads; the longest stretches first."""
    if room <= 0 or len(route) < 2 or len(fastest) < 2:
        return []
    r, at = resample(route, SHAPE_STEP_KM)
    f, _ = resample(fastest, SHAPE_STEP_KM / 2)
    kx = np.cos(np.radians(r[:, 1].mean())) * np.pi * EARTH_KM / 180
    ky = np.pi * EARTH_KM / 180
    near = np.empty(len(r))
    for i in range(0, len(r), 500):  # nearest point of the fastest route, in chunks
        d = np.hypot(
            (r[i : i + 500, None, 0] - f[None, :, 0]) * kx,
            (r[i : i + 500, None, 1] - f[None, :, 1]) * ky,
        )
        near[i : i + 500] = d.min(axis=1)
    apart = near > SHAPE_APART_KM
    edges = np.flatnonzero(np.diff(np.r_[0, apart.astype(int), 0]))
    stretches = [
        (b - a, (a + b - 1) // 2)
        for a, b in zip(edges[::2], edges[1::2])
        if (b - a) * SHAPE_STEP_KM >= SHAPE_MIN_KM
    ]
    stretches = sorted(stretches, reverse=True)[:room]
    return [(at[m], r[m, 1], r[m, 0]) for _, m in sorted(stretches, key=lambda s: s[1])]


def runs_of(
    choice: Choice, field: PM25Field
) -> tuple[list, list, np.ndarray, np.ndarray]:
    """The trip's polyline, its runs, and per run: seconds and km (for the totals)."""
    poly: list[list[float]] = []
    runs: list[TripRun] = []
    seconds, kms, values, sources = [], [], [], []
    for path, start in zip(choice.paths, choice.starts):
        pts = path.coords.tolist()
        if poly and np.allclose(poly[-1], pts[0], atol=1e-7):
            pts = pts[1:]
            base = len(poly) - 1
        else:
            base = len(poly)
        poly.extend(pts)
        if len(path.run_s) == 0:
            continue
        v, src = field.sample(path.run_cell, start + path.run_mid_s)
        if path.run_ratio is not None:
            v = v * path.run_ratio  # the street-scale city estimate, where there is one
        ends = np.r_[path.run_start[1:], len(path.coords) - 1]
        for k in range(len(path.run_s)):
            runs.append(
                TripRun(
                    start=int(base + path.run_start[k]),
                    end=int(base + ends[k]),
                    pm25=None if src[k] == NONE else round(float(v[k]), 1),
                    source=("typical", "forecast", "none")[int(src[k])],
                )
            )
        seconds.append(path.run_s)
        kms.append(path.run_km)
        values.append(v)
        sources.append(src)
    if not seconds:
        return poly, runs, np.zeros((3, 0)), np.zeros(0, dtype=int)
    stats = np.vstack(
        [np.concatenate(seconds), np.concatenate(kms), np.concatenate(values)]
    )
    return poly, runs, stats, np.concatenate(sources)


def to_trip_route(
    choice: Choice, field: PM25Field, mode, waypoints: list[list[float]], factors=None
) -> TripRoute:
    """`mode`: a Mode (or a plain factor); `factors` the (busy, quiet) factors used."""
    factor = mode.factor if isinstance(mode, Mode) else float(mode)
    poly, runs, (secs, kms, vals), src = runs_of(choice, field)
    total_s = float(secs.sum())
    mean = float((vals * secs).sum() / total_s) if total_s > 0 else 0.0
    arrive, legs = choice.starts[0], []
    for path, start, e in zip(choice.paths, choice.starts, choice.exposures):
        arrive = start + path.minutes * 60
        legs.append(
            TripLeg(
                time_minutes=round(path.minutes, 1),
                distance_km=round(path.km, 2),
                exposure=round(e, 2),
                arrive_utc=datetime.fromtimestamp(round(arrive), UTC),
            )
        )
    share = lambda mask: round(float(secs[mask].sum() / total_s), 3) if total_s else 0.0
    # Busy-road stretches as polyline index ranges, and the km on busy roads / city grids.
    busy, busy_km, city_km, n, prev = [], 0.0, 0.0, 0, None
    for path in choice.paths:
        # The same joining rule as runs_of: a leg's first point repeats the previous end.
        if (
            n
            and prev is not None
            and len(path.coords)
            and np.allclose(prev, path.coords[0], atol=1e-7)
        ):
            base, n = n - 1, n + len(path.coords) - 1
        else:
            base, n = n, n + len(path.coords)
        prev = path.coords[-1] if len(path.coords) else prev
        busy += [[a + base, b + base] for a, b in (path.busy or [])]
        if path.run_busy_km is not None:
            busy_km += float(path.run_busy_km.sum())
        if path.run_ratio is not None:
            city_km += float(path.run_km[np.abs(path.run_ratio - 1) > 1e-6].sum())
    low = high = None
    if isinstance(mode, Mode) and mode.street_level:
        low = sum(
            exposure(p, field, t, mode.factors(0.0))
            for p, t in zip(choice.paths, choice.starts)
        )
        high = sum(
            exposure(p, field, t, mode.factors(1.0))
            for p, t in zip(choice.paths, choice.starts)
        )
    hours = choice.minutes / 60
    breathed = choice.exposure / hours if hours > 0 and factors else mean * factor
    return TripRoute(
        time_minutes=round(choice.minutes, 1),
        distance_km=round(choice.km, 2),
        exposure=round(choice.exposure, 2),
        mean_pm25=round(mean, 1),
        breathed_pm25=round(breathed, 1),
        no_estimate_km=round(float(kms[src == NONE].sum()), 1),
        no_estimate_share=share(src == NONE),
        forecast_share=share(src == FORECAST),
        arrive_utc=datetime.fromtimestamp(round(arrive), UTC),
        legs=legs,
        polyline=[[round(lo, 5), round(la, 5)] for lo, la in poly],
        runs=runs,
        google_waypoints=waypoints,
        busy_km=round(busy_km, 2),
        busy=busy,
        city_km=round(city_km, 2),
        exposure_low=None if low is None else round(low, 2),
        exposure_high=None if high is None else round(high, 2),
    )


def google_waypoints(
    choice: Choice, fastest: Choice, stops: list[tuple[float, float]]
) -> list[list[float]]:
    """The user's stops plus shaping points where this trip leaves the fastest one, in
    travel order, at most GOOGLE_MAX_WAYPOINTS."""
    if choice is fastest or [id(p) for p in choice.paths] == [
        id(p) for p in fastest.paths
    ]:
        return [[round(a, 6), round(b, 6)] for a, b in stops]
    route = np.vstack([p.coords for p in choice.paths])
    shapes = shaping_points(
        route,
        np.vstack([p.coords for p in fastest.paths]),
        GOOGLE_MAX_WAYPOINTS - len(stops),
    )
    # The stops' places along the route: the end of each leg but the last.
    ends = np.cumsum([p.km for p in choice.paths])[:-1]
    route_km = resample(route, SHAPE_STEP_KM)[1][-1] if len(route) > 1 else 0.0
    scale = route_km / max(choice.km, 1e-9)  # GraphHopper km vs the resampled length
    pts = [(e * scale, a, b) for e, (a, b) in zip(ends, stops)] + shapes
    return [[round(a, 6), round(b, 6)] for _, a, b in sorted(pts, key=lambda p: p[0])]


def same_roads(a: Choice, b: Choice) -> bool:
    return [id(p) for p in a.paths] == [id(p) for p in b.paths]


class TripService:
    def __init__(self, router, grid, pm25_time, city=None):
        self.router = router
        self.grid = grid
        self.pm25 = pm25_time
        self.city = city  # CitySurfaceRepository, or None
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------- candidates

    def _satellite_day(self, day):
        """The newest satellite day the estimate of `day` used (None: stations only)."""
        get = getattr(self.grid, "satellite_day", None)
        return get(day) if get else None

    def _weather_forecast(self, day) -> bool:
        """True when the estimate of `day` used archived forecast weather."""
        get = getattr(self.grid, "weather_forecast", None)
        return bool(get(day)) if get else False

    def _on_land(self, field: PM25Field, la: float, lo: float) -> bool:
        return bool(field.cells_of(np.array([la]), np.array([lo]))[0] >= 0)

    def _city_factor(self, field: PM25Field):
        """lat, lon -> city / state estimate (None without city surfaces)."""
        if self.city is None:
            return None

        def state(la, lo):
            idx = field.cells_of(la, lo)
            return np.where(idx >= 0, field.base[np.maximum(idx, 0)], np.nan)

        return lambda la, lo: self.city.factor(la, lo, state, field.base_day)

    def _leg_paths(
        self, i: int, a, b, profile: str, field: PM25Field, quiet: str | None = None
    ) -> list[LegPath]:
        try:
            paths = [
                (profile, p)
                for p in self.router.route([a, b], profile, alternatives=True)
            ]
        except RouteNotFound as exc:
            raise point_error(str(exc), i) from exc
        if quiet:  # quiet-street candidates; skipped if the router has no such profile
            try:
                paths += [
                    (quiet, p)
                    for p in self.router.route([a, b], quiet, alternatives=True)
                ]
            except RouteNotFound:
                pass
        if haversine_km(a[0], a[1], b[0], b[1]) >= MIN_VIA_KM:
            for v in via_points(a, b):
                if not self._on_land(field, *v):  # sea or another state
                    continue
                try:
                    paths += [
                        (profile, p) for p in self.router.route([a, v, b], profile)
                    ]
                except RouteNotFound:  # no road near the via point
                    continue
        city = self._city_factor(field)
        return distinct_paths([leg_path(p, field, city, prof) for prof, p in paths])

    def legs(
        self, points, profile: str, field: PM25Field, quiet: str | None = None
    ) -> list[list[LegPath]]:
        """Candidates for every leg (cached a few minutes; legs fetched in parallel)."""
        key = (
            profile,
            quiet,
            tuple((round(a, 5), round(b, 5)) for a, b in points),
            id(field),
        )
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < CACHE_TTL:
                self._cache.move_to_end(key)
                return hit[1]
        pairs = list(pairwise(points))
        with ThreadPoolExecutor(max_workers=min(6, len(pairs))) as pool:
            jobs = [
                pool.submit(self._leg_paths, i, a, b, profile, field, quiet)
                for i, (a, b) in enumerate(pairs)
            ]
            legs = [j.result() for j in jobs]
        with self._lock:
            self._cache[key] = (now, legs)
            self._cache.move_to_end(key)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return legs

    # ------------------------------------------------------------------- the plan

    @staticmethod
    def depart_time(depart: datetime | None) -> datetime:
        now = datetime.now(UTC).replace(microsecond=0)
        if depart is None:
            return now
        depart = depart.replace(tzinfo=UTC) if depart.tzinfo is None else depart
        if depart < now - timedelta(hours=1) or depart > now + MAX_DEPART_AHEAD:
            raise ValueError("the departure must be between now and 7 days ahead")
        return depart.astimezone(UTC)

    def plan(self, points, mode: str, lam: float, depart: datetime | None) -> TripPlan:
        """TripPointError, RouteNotFound, RouterUnavailable, GridUnavailable, ValueError."""
        m = MODES[mode]
        when = self.depart_time(depart)
        field = self.pm25.field()
        legs = self.legs(points, m.profile, field, m.quiet_profile)
        factors = m.factors(QUIET_SHARE)
        choices = plan_choices(legs, field, when.timestamp(), factors, lam)
        stops = list(points[1:-1])
        routes = {}
        for kind in KINDS:
            c = choices[kind]
            wp = google_waypoints(c, choices["fastest"], stops)
            routes[kind] = to_trip_route(c, field, m, wp, factors)
        quiet = None
        if m.street_level:  # walk / cycle: the quiet-street route, scored the same way
            q = choose(legs, field, when.timestamp(), factors, "quiet")
            quiet = to_trip_route(
                q, field, m, google_waypoints(q, choices["fastest"], stops), factors
            )
            for other in KINDS:
                if same_roads(q, choices[other]):
                    quiet.same_as = other
                    break
        for kind in ("balanced", "cleanest"):
            for other in ("fastest", "balanced"):
                if other != kind and same_roads(choices[kind], choices[other]):
                    routes[kind].same_as = other
                    break
        return TripPlan(
            mode=mode,
            mode_factor=m.factor,
            lam=lam,
            depart_utc=when,
            base_date=field.base_day,
            satellite_day=self._satellite_day(field.base_day),
            weather_forecast=self._weather_forecast(field.base_day),
            typical_cycle=field.has_cycle,
            forecast_issued_utc=field.issued,
            forecast_until_utc=field.forecast_until,
            candidates=sum(len(c) for c in legs),
            street_level=m.street_level,
            quiet=quiet,
            quiet_factor=round(factors[1], 3) if m.street_level else None,
            note=NOTE,
            **routes,
        )

    def best_times(
        self, points, mode, lam, start, hours: int = 24, step_minutes: int = 30
    ) -> BestTimes:
        """Timing advice rests on the station forecast only (the typical daily cycle is too rough
        to time a trip by), so a departure counts only if the forecast covers the whole trip, and
        with fewer than two such departures there is no advice (docs/routing_v2.md)."""
        m = MODES[mode]
        first = self.depart_time(start)
        field = self.pm25.field()
        legs = self.legs(points, m.profile, field, m.quiet_profile)
        factors = m.factors(QUIET_SHARE)
        # The first time, then every step on round clock times (now, 00:00, 00:30, ...).
        step = step_minutes * 60
        mark = -(-first.timestamp() // step) * step  # the next step boundary
        times = [first.timestamp()] + [
            mark + i * step
            for i in range(hours * 3600 // step + 1)
            if first.timestamp() < mark + i * step <= first.timestamp() + hours * 3600
        ]
        options = []
        for ts in times:
            t = datetime.fromtimestamp(ts, UTC)
            c = plan_choices(legs, field, ts, factors, lam)
            if not field.forecast_covers(ts, ts + 60 * max(c[k].minutes for k in KINDS)):
                break  # later departures arrive later still
            share = forecast_share(c["fastest"], field)
            options.append(
                DepartureScore(
                    depart_utc=t,
                    **{k: round(c[k].exposure, 3) for k in KINDS},
                    forecast_share=share,
                )
            )
        advice = len(options) >= 2
        reason = None
        if not advice:
            until = field.forecast_until
            if until is None or until.timestamp() <= first.timestamp():
                reason = "no_forecast"
            else:
                reason = "trip_too_long" if not options else "too_few_departures"
            options = []
        best = []
        for kind in KINDS if advice else ():
            values = [getattr(o, kind) for o in options]
            j = int(np.argmin(values))  # the earliest of equal minima
            now = values[0]
            best.append(
                BestDeparture(
                    kind=kind,
                    depart_utc=options[j].depart_utc,
                    exposure=values[j],
                    saving_pct=round(100 * (now - values[j]) / now, 1)
                    if now > 0
                    else 0.0,
                )
            )
        top = [
            BestDeparture(kind=kind, depart_utc=options[j].depart_utc,
                          exposure=getattr(options[j], kind), saving_pct=pct)
            for kind in (KINDS if advice else ())
            for j, pct in top_departures([getattr(o, kind) for o in options],
                                         [o.depart_utc for o in options])
        ]  # fmt: skip
        return BestTimes(
            mode=mode,
            lam=lam,
            start_utc=first,
            step_minutes=step_minutes,
            advice_available=advice,
            no_advice_reason=reason,
            options=options,
            best=best,
            top=top,
            base_date=field.base_day,
            satellite_day=self._satellite_day(field.base_day),
            weather_forecast=self._weather_forecast(field.base_day),
            forecast_until_utc=field.forecast_until,
        )


TOP_N = 2
TOP_GAP_H = 3.0  # the 2nd best time is at least this far from the 1st
TOP_MIN_SAVING = 5.0  # %, against leaving at the first time


def top_departures(
    values: list[float], times: list[datetime], n: int = TOP_N,
    gap_h: float = TOP_GAP_H, min_saving: float = TOP_MIN_SAVING,
) -> list[tuple[int, float]]:  # fmt: skip
    """Up to n (index, saving %) of the lowest-exposure departures, each at least gap_h
    from those already picked and saving >= min_saving % against values[0] (leaving now).
    Ties: the earlier time. Empty: leaving now is fine."""
    now = values[0]
    if now <= 0:
        return []
    picked: list[tuple[int, float]] = []
    for j in sorted(range(len(values)), key=lambda k: (values[k], k)):
        saving = 100 * (now - values[j]) / now
        if saving < min_saving or len(picked) == n:
            break
        if all(abs((times[j] - times[k]).total_seconds()) >= gap_h * 3600 for k, _ in picked):
            picked.append((j, round(saving, 1)))
    return picked


def forecast_share(choice: Choice, field: PM25Field) -> float:
    total = sum(float(p.run_s.sum()) for p in choice.paths)
    if total == 0:
        return 0.0
    used = 0.0
    for p, start in zip(choice.paths, choice.starts):
        if len(p.run_s):
            _, src = field.sample(p.run_cell, start + p.run_mid_s)
            used += float(p.run_s[src == FORECAST].sum())
    return round(used / total, 3)


def point_error(message: str, leg: int) -> Exception:
    """GraphHopper's 'Cannot find point 0|1' for a leg -> the trip's point index."""
    m = re.search(r"Cannot find point (\d+)", message)
    if m:
        k = leg + int(m.group(1))
        return TripPointError(k, f"no road near point {k + 1}")
    return RouteNotFound(message)
