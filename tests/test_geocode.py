"""Tests for the address search proxy (backend/services/geocode.py), Photon mocked.

Run: .venv/bin/python -m pytest tests/test_geocode.py
"""

import httpx
import pytest

from backend.services import geocode as gc


def feature(lon, lat, **props):
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {"countrycode": "IN", **props},
    }


VIJAYAWADA = feature(80.648, 16.5062, name="Vijayawada", osm_value="city",
                     county="NTR", state="Andhra Pradesh", type="city")  # fmt: skip
STATION_ROAD = feature(80.62, 16.51, name="Railway Station", street="Station Road",
                       housenumber="12", city="Vijayawada", state="Andhra Pradesh",
                       osm_value="station")  # fmt: skip
COLOMBO = feature(79.86, 6.93, name="Colombo", countrycode="LK", osm_value="city")


def fake_photon(answers):
    """A Photon stand-in: records each request, answers by path."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = answers.get(request.url.path)
        if isinstance(body, int):
            return httpx.Response(body)
        return httpx.Response(200, json={"type": "FeatureCollection", "features": body})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(gc, "MIN_INTERVAL", 0.0)


def test_place_names_and_detail_lines():
    city = gc.place_from_feature(VIJAYAWADA)
    assert (city.name, city.detail, city.kind) == (
        "Vijayawada",
        "NTR, Andhra Pradesh",
        "city",
    )
    assert (city.lat, city.lon) == (16.5062, 80.648)
    poi = gc.place_from_feature(STATION_ROAD)
    assert poi.name == "Railway Station"
    assert poi.detail == "12 Station Road, Vijayawada, Andhra Pradesh"
    street_only = gc.place_from_feature(
        feature(80.6, 16.5, street="MG Road", city="Guntur")
    )
    assert (street_only.name, street_only.detail) == ("MG Road", "Guntur")
    assert gc.place_from_feature(feature(80.6, 16.5)) is None  # nothing to call it


def test_search_is_biased_bounded_filtered_and_cached():
    client, seen = fake_photon(
        {"/api": [VIJAYAWADA, COLOMBO, VIJAYAWADA, STATION_ROAD]}
    )
    geo = gc.GeocodeService("https://photon.test", client)
    places = geo.search("  vijaya  ", limit=6)
    assert [p.name for p in places] == [
        "Vijayawada",
        "Railway Station",
    ]  # LK and dupe gone
    q = seen[0].url.params
    assert q["q"] == "vijaya" and q["lang"] == "en"
    assert (float(q["lat"]), float(q["lon"]), int(q["zoom"])) == (
        *gc.AP_CENTER,
        gc.AP_ZOOM,
    )
    assert q["bbox"] == "72.1,6.7,94.0,22.3"
    assert seen[0].headers["User-Agent"] == gc.USER_AGENT
    assert (
        geo.search("Vijaya", limit=6) == places
    )  # same text, any case: from the cache
    assert geo.requests == 1
    geo.search("vijaya", lat=17.68, lon=83.21, zoom=12, limit=6)  # map centre: new bias
    q = seen[1].url.params
    assert (q["lat"], q["lon"], q["zoom"]) == ("17.7", "83.2", "12")


def test_requests_are_spaced(monkeypatch):
    monkeypatch.setattr(gc, "MIN_INTERVAL", 10.0)
    slept = []
    monkeypatch.setattr(gc.time, "sleep", slept.append)
    client, _ = fake_photon({"/api": [VIJAYAWADA]})
    geo = gc.GeocodeService("https://photon.test", client)
    geo.search("guntur")
    geo.search("kurnool")
    assert len(slept) == 1 and 9 < slept[0] <= 10


def test_reverse_and_its_cache():
    client, seen = fake_photon({"/reverse": [STATION_ROAD]})
    geo = gc.GeocodeService("https://photon.test", client)
    place = geo.reverse(16.51001, 80.62001)
    assert place.name == "Railway Station"
    assert seen[0].url.params["radius"] == str(gc.REVERSE_RADIUS_KM)
    assert (
        geo.reverse(16.51002, 80.62002) == place and geo.requests == 1
    )  # ~10 m: cached
    empty, _ = fake_photon({"/reverse": []})
    nothing = gc.GeocodeService("https://photon.test", empty)
    assert nothing.reverse(15.0, 87.0) is None and nothing.reverse(15.0, 87.0) is None
    assert nothing.requests == 1  # "nothing here" is cached too


def test_photon_errors():
    client, _ = fake_photon({"/api": 429})
    with pytest.raises(gc.GeocodeUnavailable, match="429"):
        gc.GeocodeService("https://photon.test", client).search("nellore")

    def down(request):
        raise httpx.ConnectError("no route to host")

    geo = gc.GeocodeService(
        "https://photon.test", httpx.Client(transport=httpx.MockTransport(down))
    )
    with pytest.raises(gc.GeocodeUnavailable, match="not reachable"):
        geo.reverse(16.5, 80.6)


def test_geocode_api(tmp_path):
    from fastapi.testclient import TestClient

    from backend.config import Settings
    from backend.main import create_app
    from tests.test_api import aqi_rows, hourly_rows, station_rows

    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    app = create_app(Settings(data_dir=tmp_path))
    client, _ = fake_photon({"/api": [VIJAYAWADA], "/reverse": []})
    app.state.geocode = gc.GeocodeService("https://photon.test", client)
    api = TestClient(app)
    found = api.get("/api/v1/geocode/search", params={"q": "vijay"}).json()
    assert found == [{"name": "Vijayawada", "detail": "NTR, Andhra Pradesh",
                      "lat": 16.5062, "lon": 80.648, "kind": "city"}]  # fmt: skip
    assert api.get("/api/v1/geocode/search", params={"q": "vi"}).status_code == 422
    assert (
        api.get("/api/v1/geocode/search", params={"q": "   ab   "}).status_code == 422
    )
    assert (
        api.get("/api/v1/geocode/reverse", params={"lat": 15, "lon": 87}).json() is None
    )
    failing, _ = fake_photon({"/api": 503})
    app.state.geocode = gc.GeocodeService("https://photon.test", failing)
    assert api.get("/api/v1/geocode/search", params={"q": "ongole"}).status_code == 503
