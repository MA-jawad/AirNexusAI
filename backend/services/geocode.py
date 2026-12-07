"""Address search and reverse geocoding for the route planner, through Photon.

Photon (https://photon.komoot.io: komoot's public instance, OpenStreetMap data) answers
search-as-you-type. Public Nominatim is not used: its usage policy forbids autocomplete.
Our API proxies Photon so that the website never calls it directly:
- one clear User-Agent on every request (USER_AGENT);
- answers cached in memory (CACHE_SIZE entries for CACHE_TTL), so the same text typed again,
  or by someone else, costs no new request;
- at most one request every MIN_INTERVAL seconds goes to Photon (the website also waits
  300 ms after the last key press and needs 3 characters);
- results only from India and inside the routing area (GraphHopper's South India extract,
  ROUTING_BBOX), so every place found can be routed; biased to Andhra Pradesh, or to the
  map's centre when the website sends it.

Photon's terms for the public instance: "You are welcome to use the API for your project as
long as the number of requests stay in a reasonable limit. Extensive usage will be throttled
or completely banned." For heavier use, run our own Photon and set AIRQ_PHOTON_URL.
Attribution on the website: "Search by Photon (komoot) · © OpenStreetMap contributors".
"""

import os
import threading
import time
from collections import OrderedDict

import httpx

from backend.models.schemas import Place

# Identify the app to Photon; AIRQ_USER_AGENT can add your own contact (e.g. a repository URL).
USER_AGENT = os.environ.get("AIRQ_USER_AGENT") or (
    "ap-air-quality/0.2 (open-source student project: Andhra Pradesh air quality map "
    "and healthy routes)"
)
# GraphHopper's graph (OSM South India extract), from its /info: west, south, east, north.
ROUTING_BBOX = (72.1, 6.7, 94.0, 22.3)
AP_CENTER = (16.0, 80.2)  # bias point when the map's centre is not given
AP_ZOOM = 7  # Photon's bias radius, roughly a map zoom: 7 ~ a state
# Photon's location_bias_scale: 0 = nearby wins, 1 = prominence counts as much (default 0.4).
LOCATION_BIAS_SCALE = 0.2
MIN_INTERVAL = 0.25  # seconds between requests to Photon (at most 4 a second)
CACHE_SIZE = 2000
CACHE_TTL = 24 * 3600  # seconds
REVERSE_RADIUS_KM = 2
TIMEOUT = 8.0


class GeocodeUnavailable(RuntimeError):
    """Photon is not reachable or refused the request."""


def place_from_feature(feature: dict) -> Place | None:
    """Our short place (name + detail line) from one Photon GeoJSON feature."""
    p = feature.get("properties", {})
    coords = feature.get("geometry", {}).get("coordinates") or []
    if len(coords) < 2:
        return None
    street = " ".join(x for x in (p.get("housenumber"), p.get("street")) if x)
    names = (p.get("name"), street, p.get("locality"), p.get("district"), p.get("city"))
    name = next((x for x in names if x), None)
    if not name:
        return None
    detail: list[str] = []
    for part in (
        street if p.get("name") else None,
        p.get("locality"),
        p.get("district"),
        p.get("city"),
        None if p.get("city") else p.get("county"),  # the mandal: noise next to a city
        p.get("state"),
    ):
        if part and part != name and part not in detail:
            detail.append(part)
    return Place(
        name=name,
        detail=", ".join(detail),
        lat=round(float(coords[1]), 6),
        lon=round(float(coords[0]), 6),
        kind=p.get("osm_value") or p.get("type"),
    )


class TTLCache:
    """A small least-recently-used cache whose entries expire after `ttl` seconds."""

    def __init__(self, size: int, ttl: float):
        self.size, self.ttl = size, ttl
        self._data: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            hit = self._data.get(key)
            if hit is None or time.monotonic() - hit[0] > self.ttl:
                self._data.pop(key, None)
                return None
            self._data.move_to_end(key)
            return hit[1]

    def put(self, key, value) -> None:
        with self._lock:
            self._data[key] = (time.monotonic(), value)
            self._data.move_to_end(key)
            while len(self._data) > self.size:
                self._data.popitem(last=False)


class GeocodeService:
    def __init__(self, base_url: str, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT
        )
        self._cache = TTLCache(CACHE_SIZE, CACHE_TTL)
        self._lock = threading.Lock()  # one request to Photon at a time
        self._last = 0.0
        self.requests = 0  # sent to Photon (for tests and the log)

    def _get(self, path: str, params: dict) -> dict:
        with self._lock:
            wait = self._last + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                resp = self._client.get(
                    f"{self.base_url}{path}",
                    params=params,
                    headers={"User-Agent": USER_AGENT},
                )
            except httpx.HTTPError as exc:
                raise GeocodeUnavailable("address search is not reachable") from exc
            finally:
                self._last = time.monotonic()
                self.requests += 1
        if resp.status_code != 200:
            raise GeocodeUnavailable(f"address search answered HTTP {resp.status_code}")
        return resp.json()

    @staticmethod
    def _places(body: dict, limit: int) -> list[Place]:
        out: list[Place] = []
        seen: set[tuple[str, str]] = set()
        for f in body.get("features", []):
            if f.get("properties", {}).get("countrycode", "IN").upper() != "IN":
                continue
            place = place_from_feature(f)
            if place is None or (place.name, place.detail) in seen:
                continue
            seen.add((place.name, place.detail))
            out.append(place)
            if len(out) == limit:
                break
        return out

    def search(
        self,
        q: str,
        lat: float | None = None,
        lon: float | None = None,
        zoom: int | None = None,
        limit: int = 6,
    ) -> list[Place]:
        """Places matching `q` (biased to `lat`/`lon`, else to AP), at most `limit`."""
        text = " ".join(q.split())
        if lat is None or lon is None:
            lat, lon = AP_CENTER
            zoom = AP_ZOOM
        # ~10 km steps: nearby map views share cached answers.
        lat, lon = round(lat, 1), round(lon, 1)
        zoom = max(AP_ZOOM, min(zoom or AP_ZOOM, 14))
        key = ("search", text.casefold(), lat, lon, zoom, limit)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        body = self._get(
            "/api",
            {
                "q": text,
                "lang": "en",
                "limit": limit + 4,  # some may be dropped (outside India, duplicates)
                "lat": lat,
                "lon": lon,
                "zoom": zoom,
                "location_bias_scale": LOCATION_BIAS_SCALE,
                "bbox": ",".join(str(x) for x in ROUTING_BBOX),
            },
        )
        places = self._places(body, limit)
        self._cache.put(key, places)
        return places

    def reverse(self, lat: float, lon: float) -> Place | None:
        """The nearest address or place within REVERSE_RADIUS_KM, or None."""
        key = ("reverse", round(lat, 4), round(lon, 4))  # ~10 m
        hit = self._cache.get(key)
        if hit is not None:
            return hit or None
        body = self._get(
            "/reverse",
            {
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "lang": "en",
                "limit": 1,
                "radius": REVERSE_RADIUS_KM,
            },
        )
        places = self._places(body, 1)
        place = places[0] if places else None
        self._cache.put(key, place or False)  # False: "nothing here", also cached
        return place
