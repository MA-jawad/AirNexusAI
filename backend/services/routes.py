"""Healthy routes on real roads: GraphHopper (OpenStreetMap) paths, scored by PM2.5.

GraphHopper runs on this PC (scripts/router.sh, 127.0.0.1:8020; docs/routing.md). One trip:
1. Candidates:
   - GraphHopper's alternative routes (up to ALT_PATHS);
   - routes through a via point pushed sideways from the middle of the trip (VIA_OFFSETS
     x the straight-line distance, only via points on AP's land cells), so corridors on
     both sides are tried.
   Near-duplicates and paths slower than MAX_TIME_FACTOR x the fastest are dropped.
2. Pollution along each path: the estimated daily PM2.5 (pipeline/grid_pm25.py) of the H3
   cell under the middle of every segment; outside the grid, the day's mean.
   - exposure_index = sum(PM2.5 x segment length) / total length (µg/m³): the
     distance-weighted mean concentration along the route;
   - mean_pm25 = the time-weighted mean (GraphHopper's time per segment): the mean
     concentration breathed over the trip, which weighs slow city stretches more.
3. fastest = least time; cleanest = least exposure_index; balanced = least
   (1 - λ) x time / fastest time + λ x exposure / cleanest exposure.
"""

from dataclasses import dataclass
from datetime import date

import h3
import httpx
import numpy as np

from backend.models.schemas import Route, RouteSet
from backend.services.grid import GridRepository
from backend.services.repository import AirQualityRepository

PROFILES = {
    "car": "car",
    "bike": "bike",
    "walk": "foot",
}  # our mode -> GraphHopper profile
ALT_PATHS = 3
VIA_OFFSETS = [-0.3, -0.15, 0.15, 0.3]
MAX_TIME_FACTOR = 1.5  # candidates slower than this x the fastest are not offered
SAME_PATH = 0.005  # distance and time within 0.5 %: the same route
EARTH_KM = 6371.0088
NOTE = (
    "Road routes from OpenStreetMap (GraphHopper). Exposure is PM2.5 averaged over the "
    "route's length; mean PM2.5 is averaged over the travel time. PM2.5: the estimated "
    "daily surface of the day shown."
)


class RouterUnavailable(RuntimeError):
    """GraphHopper is not running or not answering."""


class RouteNotFound(LookupError):
    """GraphHopper found no route (e.g. a point far from any road)."""


class GraphHopperClient:
    def __init__(self, base_url: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def route(
        self,
        points: list[tuple[float, float]],
        profile: str,
        alternatives: bool = False,
    ) -> list[dict]:
        """GraphHopper paths for lat/lon `points` (GeoJSON coordinates, time details)."""
        params = [("point", f"{la:.6f},{lo:.6f}") for la, lo in points] + [
            ("profile", profile),
            ("points_encoded", "false"),
            ("instructions", "false"),
            ("details", "time"),
            ("details", "road_class"),
        ]
        if alternatives:
            params += [
                ("algorithm", "alternative_route"),
                ("alternative_route.max_paths", str(ALT_PATHS)),
            ]
        try:
            resp = httpx.get(
                f"{self.base_url}/route", params=params, timeout=self.timeout
            )
        except httpx.HTTPError as exc:
            raise RouterUnavailable(
                f"GraphHopper not reachable at {self.base_url}"
            ) from exc
        if resp.status_code == 400:
            raise RouteNotFound(resp.json().get("message", "no route"))
        if resp.status_code != 200:
            raise RouterUnavailable(f"GraphHopper answered HTTP {resp.status_code}")
        return resp.json()["paths"]


def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    x = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_KM * np.arcsin(np.sqrt(x))


@dataclass
class Candidate:
    coords: np.ndarray  # (n, 2) lon, lat
    km: float  # GraphHopper's road distance
    minutes: float
    exposure: float
    mean_pm25: float


def score(path: dict, pm25_at) -> Candidate:
    """Exposure and time-weighted PM2.5 of one GraphHopper path."""
    coords = np.asarray(path["points"]["coordinates"], dtype=float)[:, :2]
    lon, lat = coords[:, 0], coords[:, 1]
    seg_km = haversine_km(lat[:-1], lon[:-1], lat[1:], lon[1:])
    mid_lat, mid_lon = (lat[:-1] + lat[1:]) / 2, (lon[:-1] + lon[1:]) / 2
    conc = np.array([pm25_at(a, b) for a, b in zip(mid_lat, mid_lon)])
    if len(conc) == 0 or seg_km.sum() == 0:  # start = end
        value = pm25_at(lat[0], lon[0])
        return Candidate(coords, 0.0, 0.0, value, value)
    exposure = float((conc * seg_km).sum() / seg_km.sum())
    # Time per segment: each time detail [from, to, ms] spread over its segments by length.
    seg_ms = np.zeros(len(seg_km))
    for a, b, ms in path.get("details", {}).get("time", []):
        span = seg_km[a:b]
        if len(span):
            seg_ms[a:b] = ms * span / span.sum() if span.sum() > 0 else ms / len(span)
    mean_pm25 = (
        float((conc * seg_ms).sum() / seg_ms.sum()) if seg_ms.sum() else exposure
    )
    return Candidate(
        coords, path["distance"] / 1000, path["time"] / 60000, exposure, mean_pm25
    )


def distinct(cands: list[Candidate]) -> list[Candidate]:
    """Drop near-duplicates (same distance and time within SAME_PATH) and slow detours."""
    fastest = min(c.minutes for c in cands)
    out: list[Candidate] = []
    for c in sorted(cands, key=lambda c: c.minutes):
        if c.minutes > MAX_TIME_FACTOR * fastest:
            continue
        if any(
            abs(c.km - o.km) <= SAME_PATH * o.km
            and abs(c.minutes - o.minutes) <= SAME_PATH * o.minutes
            for o in out
        ):
            continue
        out.append(c)
    return out


def pick(cands: list[Candidate], lam: float) -> tuple[Candidate, Candidate, Candidate]:
    fastest = min(cands, key=lambda c: c.minutes)
    cleanest = min(cands, key=lambda c: c.exposure)
    balanced = min(
        cands,
        key=lambda c: (
            (1 - lam) * c.minutes / max(fastest.minutes, 1e-9)
            + lam * c.exposure / max(cleanest.exposure, 1e-9)
        ),
    )
    return fastest, cleanest, balanced


def via_points(
    a: tuple[float, float], b: tuple[float, float]
) -> list[tuple[float, float]]:
    """Points beside the middle of a-b, VIA_OFFSETS x the a-b distance (lat/lon degrees)."""
    a_, b_ = np.asarray(a, float), np.asarray(b, float)
    mid, d = (a_ + b_) / 2, b_ - a_
    normal = np.array([-d[1], d[0]])
    return [tuple(mid + k * normal) for k in VIA_OFFSETS]


def to_route(c: Candidate) -> Route:
    return Route(
        time_minutes=round(c.minutes, 1),
        exposure_index=round(c.exposure, 1),
        distance_km=round(c.km, 1),
        mean_pm25=round(c.mean_pm25, 1),
        polyline=[[round(lo, 5), round(la, 5)] for lo, la in c.coords],
    )


class RouteService:
    def __init__(
        self,
        repo: AirQualityRepository,
        grid: GridRepository,
        router: GraphHopperClient,
    ):
        self.repo = repo
        self.grid = grid
        self.router = router

    def pm25_lookup(self, day: date | None):
        """(day used, function lat, lon -> PM2.5): the grid day's cell value, or the day's
        mean outside the grid. A day without an estimate falls back to the newest day.
        GridUnavailable if there is no grid."""
        _, last = self.grid.date_range()
        df = self.grid.days(day, day) if day else None
        if (
            df is None or df.empty
        ):  # no estimate that day (too few stations): the newest
            day = last
            df = self.grid.days(day, day)
        cells = self.grid.cells()
        value = dict(zip((cells.h3[i] for i in df["cell"]), df["pm25"].astype(float)))
        mean = float(df["pm25"].mean())
        res = cells.h3_resolution
        return day, lambda la, lo: value.get(h3.latlng_to_cell(la, lo, res), mean)

    def on_land(self, la: float, lo: float) -> bool:
        cells = self.grid.cells()
        return h3.latlng_to_cell(la, lo, cells.h3_resolution) in set(cells.h3)

    def candidates(self, a, b, profile: str) -> list[dict]:
        paths = self.router.route([a, b], profile, alternatives=True)
        for v in via_points(a, b):
            if not self.on_land(*v):  # sea or another state
                continue
            try:
                paths += self.router.route([a, v, b], profile)
            except RouteNotFound:  # no road near the via point
                continue
        return paths

    def plan_points(self, a, b, mode: str, lam: float, day: date | None):
        """Between two (lat, lon) points: (day used, (fastest, cleanest, balanced), number
        of distinct candidates). RouterUnavailable, RouteNotFound from routing."""
        day, pm25_at = self.pm25_lookup(day)
        paths = self.candidates(a, b, PROFILES[mode])
        cands = distinct([score(p, pm25_at) for p in paths])
        return day, pick(cands, lam), len(cands)

    def plan(
        self, origin: int, destination: int, mode: str, lam: float, day: date | None
    ) -> RouteSet:
        """KeyError for an unknown station; RouterUnavailable, RouteNotFound from routing."""
        stations = {s.id: s for s in self.repo.stations()}
        a, b = stations[origin], stations[destination]
        day, (fastest, cleanest, balanced), _ = self.plan_points(
            (a.lat, a.lon), (b.lat, b.lon), mode, lam, day
        )
        return RouteSet(
            origin=origin,
            destination=destination,
            mode=mode,
            lam=lam,
            date=day,
            note=NOTE,
            fastest=to_route(fastest),
            cleanest=to_route(cleanest),
            balanced=to_route(balanced),
        )
