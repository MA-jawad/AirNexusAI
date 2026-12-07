"""Tests for the News & Updates page: pipeline/news.py and backend/services/news.py.

Run: .venv/bin/python -m pytest tests/test_news.py
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
from defusedxml import EntitiesForbidden

from backend.services import news as ns
from pipeline import news as pn

PLACES = pd.DataFrame([
    {"name": "Visakhapatnam", "name_te": "విశాఖపట్నం", "kind": "city", "lat": 17.69, "lon": 83.22, "district": "Visakhapatnam"},
    {"name": "Rajamahendravaram", "name_te": "రాజమహేంద్రవరం", "kind": "city", "lat": 17.0, "lon": 81.8, "district": "East Godavari"},
    {"name": "Nellore", "name_te": "నెల్లూరు", "kind": "town", "lat": 14.44, "lon": 79.99, "district": "Sri Potti Sriramulu Nellore"},
    {"name": "Krishna", "name_te": "కృష్ణా", "kind": "district", "lat": 16.3, "lon": 81.0, "district": "Krishna"},
])  # fmt: skip

RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Air pollution rises in Vizag industrial area</title><link>https://example.org/a</link>
<pubDate>Fri, 16 Oct 2026 08:00:00 +0530</pubDate></item>
<item><title>SEC stresses fair, free local body polls</title><link>https://example.org/b</link></item>
<item><title>నెల్లూరులో వాయు కాలుష్యం పెరుగుతోంది</title><link>https://example.org/c</link></item>
<item><title>Smog chokes Delhi again</title><link>https://example.org/d</link></item>
</channel></rss>"""


def test_parse_rss_and_refuse_entity_bombs():
    items = pn.parse_rss(RSS, "Test")
    assert len(items) == 4 and items[0]["published_utc"] == datetime(
        2026, 10, 16, 2, 30, tzinfo=UTC
    )
    bomb = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><rss><item><title>&b;</title></item></rss>'
    with pytest.raises(EntitiesForbidden):
        pn.parse_rss(bomb, "Bad")


def test_relevance_in_english_and_telugu():
    assert pn.relevant_terms("Air pollution rises in Vizag") == [
        "air pollution",
        "pollution",
    ]
    assert (
        pn.relevant_terms("SEC stresses fair, free local body polls") == []
    )  # "fair" is not "air"
    assert "కాలుష్య" in pn.relevant_terms("నెల్లూరులో వాయు కాలుష్యం")
    assert pn.relevant_terms("AQI 'Poor' in Guntur") == ["aqi"]


def test_place_matching_aliases_telugu_and_specific_first():
    m = pn.PlaceMatcher(PLACES)
    assert m.match("Air pollution in Vizag")["place"] == "Visakhapatnam"  # alias
    assert m.match("Smog over Rajahmundry")["district"] == "East Godavari"  # alias
    assert (
        m.match("నెల్లూరులో వాయు కాలుష్యం")["place"] == "Nellore"
    )  # Telugu name inside a word
    assert (
        m.match("Krishna district: Nellore residents complain")["place"] == "Nellore"
    )  # town before district
    assert m.match("Smog chokes Delhi again") is None


def test_select_keeps_relevant_ap_items_and_merge_dedupes(tmp_path):
    now = datetime(2026, 10, 17, tzinfo=UTC)
    items = pn.parse_rss(RSS, "Test")
    kept = pn.select(items, False, pn.PlaceMatcher(PLACES), now)
    assert [k["link"] for k in kept] == [
        "https://example.org/a",
        "https://example.org/c",
    ]  # Delhi and polls out
    assert (
        kept[1]["lang"] == "te" and kept[1]["published_utc"] == now
    )  # no date: the fetch time
    ap_feed = pn.select(items, True, pn.PlaceMatcher(PLACES), now)
    assert "https://example.org/d" in [
        k["link"] for k in ap_feed
    ]  # an AP-only feed keeps unplaced items
    out = tmp_path / "news.parquet"
    pn.merge(kept, out)
    again = [dict(kept[0], link="https://mirror.example/a")]  # same headline elsewhere
    df = pn.merge(again, out)
    assert len(df) == 2 and set(df["link"]) == {
        "https://example.org/a",
        "https://example.org/c",
    }
    assert len(pn.merge([], out)) == 2


def test_fetch_reports_each_feed_ok_or_failed(tmp_path, monkeypatch):
    import httpx

    monkeypatch.setattr(pn, "RAW", tmp_path)
    monkeypatch.setattr(pn, "GDELT_GAP", 0)
    monkeypatch.setattr(pn, "FEEDS", {"Good": ("https://good.test/rss", True),
                                      "Down": ("https://down.test/rss", True)})  # fmt: skip

    def reply(req):
        if req.url.host == "good.test":
            return httpx.Response(200, text=RSS)
        if req.url.host == "down.test":
            return httpx.Response(503)
        return httpx.Response(429, text="Please limit requests")  # GDELT

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        found, status = pn.fetch(client, pn.PlaceMatcher(PLACES))
    assert (
        status["Good"] == (4, len(found)) and len(found) == 3
    )  # AP-only feed: Delhi kept too
    assert "503" in status["Down"] and status["GDELT (English)"] == "HTTP 429"
    line = pn.summary(status)
    assert line.startswith("feeds ok 1/4;") and "Good: 4 headlines, 3 relevant" in line
    assert "GDELT (English): FAILED (HTTP 429)" in line


def station(i, lat, lon, status="active", first=None, last=None):
    return SimpleNamespace(id=i, lat=lat, lon=lon, city=f"City{i}", station=f"Site{i}", status=status,
                           first_hour_utc=first, last_reading_utc=last)  # fmt: skip


def test_updates_from_our_data(tmp_path):
    now = datetime(2026, 10, 17, 12, tzinfo=UTC)
    newest = now - timedelta(hours=10)
    PLACES.to_parquet(tmp_path / "news_places.parquet")
    t = pd.date_range(newest - timedelta(hours=5), newest, freq="h")
    pd.DataFrame({"station_id": 1, "time_utc": t, "aqi": [150, 180, 210, 230, 190, 205],
                  "category": "Poor", "prominent": "PM2.5"}).to_parquet(tmp_path / "aqi_hourly.parquet")  # fmt: skip
    pd.DataFrame({"date": [pd.Timestamp("2026-10-15")] * 120, "acq_utc": pd.Timestamp("2026-10-15 08:00", tz="UTC"),
                  "lat": 17.0, "lon": 81.8, "in_ap": True}).to_parquet(tmp_path / "fires.parquet")  # fmt: skip
    pd.DataFrame({"station_id": [2], "horizon_h": [6], "issued_utc": [now], "valid_utc": [now + timedelta(hours=6)],
                  "pm25_forecast": [95.0]}).to_parquet(tmp_path / "forecast_stations.parquet")  # fmt: skip
    stations = [station(1, 17.69, 83.22, first=now - timedelta(days=400), last=newest),
                station(2, 14.44, 79.99, first=now - timedelta(days=5), last=newest),
                station(3, 17.0, 81.8, status="stale", first=now - timedelta(days=400), last=newest - timedelta(days=2))]  # fmt: skip
    status = SimpleNamespace(
        latest_data_utc=newest,
        feed_delayed=True,
        latest_data_age_hours=10.0,
        stations_active=2,
    )
    svc = SimpleNamespace(
        stations=lambda: SimpleNamespace(stations=stations),
        status=lambda now=None: status,
    )
    cams = SimpleNamespace(now=lambda when: None)
    out = ns.NewsService(svc, tmp_path, cams).items(None, None, now)
    cats = [i.category for i in out.items]
    titles = " | ".join(i.title for i in out.items)
    assert "Live station data paused" in titles and "CAMS model estimate" in next(
        i.detail for i in out.items if i.category == "feed"
    )
    assert (
        cats.count("aqi") == 2
    )  # two episodes above 200 (210 and 205), not one per hour
    assert (
        "New station: City2 · Site2" in titles
        and "Station silent: City3 · Site3" in titles
    )
    assert any(i.category == "fire" and "120 detections" in i.title for i in out.items)
    assert any(
        i.category == "forecast" and i.district == "Sri Potti Sriramulu Nellore"
        for i in out.items
    )
    # The website renders updates in English or Telugu from these templates and values.
    by = {i.template: i for i in out.items}
    assert set(by) == {"paused", "poor", "new", "silent", "fire", "forecast"}
    assert by["paused"].params == {
        "when_utc": newest.isoformat(),
        "hours": "10",
        "cams": "1",
    }
    assert by["new"].params["name"] == "City2 · Site2"
    assert by["fire"].params == {"n": "120", "day_date": "2026-10-15"}
    assert by["forecast"].params["v"] == "95" and by["forecast"].params["h"] == "6"
    assert all(isinstance(v, str) for i in out.items for v in i.params.values())
    only = ns.NewsService(svc, tmp_path, cams).items("update", "Visakhapatnam", now)
    assert only.items and all(i.district == "Visakhapatnam" for i in only.items)
    assert "Krishna" in only.districts


def test_news_api(tmp_path):
    from fastapi.testclient import TestClient

    from backend.config import Settings
    from backend.main import create_app
    from tests.test_api import aqi_rows, hourly_rows, station_rows

    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    now = datetime.now(UTC)
    pn.merge(
        pn.select(pn.parse_rss(RSS, "Test"), False, pn.PlaceMatcher(PLACES), now),
        tmp_path / "news.parquet",
    )
    api = TestClient(create_app(Settings(data_dir=tmp_path)))
    body = api.get("/api/v1/news", params={"type": "news"}).json()
    assert {i["type"] for i in body["items"]} == {"news"} and len(body["items"]) == 2
    assert all(set(i) >= {"title", "source", "time_utc", "link"} for i in body["items"])
    assert api.get("/api/v1/news", params={"type": "rumour"}).status_code == 422
