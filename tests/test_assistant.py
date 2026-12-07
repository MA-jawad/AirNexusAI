"""Tests for "Ask AP Air" (backend/services/assistant/, docs/assistant.md) with a scripted model
and fake services: no GPU, no network.

Run: .venv/bin/python -m pytest tests/test_assistant.py
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pandas as pd
import pytest

from backend.services.assistant import chat as ch
from backend.services.assistant import llm as lm
from backend.services.assistant import texts
from backend.services.assistant.tools import Tools

NOW = datetime(2026, 10, 17, 12, 0, tzinfo=UTC)
LAST = datetime(2026, 10, 13, 18, 0, tzinfo=UTC)  # feed paused 4 days


def station(i, city, name, lat, lon, aqi=80, last=LAST, status="active"):
    latest = NS(aqi=aqi, until_utc=last, time_utc=last - timedelta(hours=1))
    return NS(id=i, city=city, station=name, lat=lat, lon=lon, status=status, aqi_current=status == "active", latest=latest,
              last_reading_utc=last, first_hour_utc=datetime(2025, 2, 1, tzinfo=UTC))  # fmt: skip


STATIONS = [station(1, "Vijayawada", "HB Colony", 16.52, 80.63), station(2, "Visakhapatnam", "GVM", 17.72, 83.30),
            station(3, "Vijayawada", "PWD Grounds", 16.51, 80.62, last=datetime(2020, 11, 20, tzinfo=UTC),
                    status="stale")]  # fmt: skip


class FakeService:
    def __init__(self, age_hours):
        self.age = age_hours

    def stations(self):
        return NS(stations=STATIONS)

    def status(self, now=None):
        return NS(
            latest_data_utc=NOW - timedelta(hours=self.age),
            latest_data_age_hours=self.age,
        )

    def series(self, sid, end, days):
        return NS(values={"pm25": [30.0, None, 34.4]})


class FakeCams:
    def now(self, when=None):
        return NS(
            time_utc=when or NOW,
            stations=[NS(station_id=1, pm25=37.4), NS(station_id=2, pm25=52.0)],
        )


class FakeGeocode:
    def __init__(self, places):
        self.places = places

    def search(self, q, limit=6):
        return [
            p
            for p in self.places
            if p.name.casefold() == q.split(",")[0].strip().casefold()
        ]


class FakeKB:
    def search(self, q, k=4):
        return [
            {
                "doc": "faq.md",
                "title": "What is PM2.5?",
                "text": "PM2.5 means particles smaller than 2.5 micrometres.",
            }
        ]


GUDIVADA = [NS(name="Gudivada", detail="Krishna district", lat=16.43, lon=80.99),
            NS(name="Gudivada", detail="Visakhapatnam district", lat=17.60, lon=83.10)]  # fmt: skip
GAZETTEER = pd.DataFrame({"name": ["Vijayawada"], "name_te": ["విజయవాడ"]})


def tools(age=96, places=(), location=None, lang="en", trips=None):
    return Tools(FakeService(age), FakeCams(), None, trips, FakeGeocode(list(places)), None, FakeKB(),
                 location=location, lang=lang, now=lambda: NOW, gazetteer=GAZETTEER)  # fmt: skip


# ------------------------------------------------------------------ texts and numbers


def test_health_texts_come_from_the_website_strings():
    h = texts.health("Poor", "te")
    assert h["category_name"] == texts.strings()["cat.Poor"]["te"]
    assert h["disclaimer"] == texts.strings()["health.disclaimer"]["te"]
    assert (
        texts.category_for_pm25(60.4) == "Satisfactory"
        and texts.category_for_aqi(101) == "Moderate"
    )
    with pytest.raises(ValueError):
        texts.health("Fine")


def test_number_check_accepts_tool_numbers_and_rounding_only():
    src = ['{"pm25_model": 37.4, "time": "13 Oct 2026, 23:30 IST"}']
    assert (
        ch.ungrounded(
            "PM2.5 is about 37 µg/m³ (PM10 not measured), data from 23:30.", src
        )
        == []
    )
    assert ch.ungrounded("PM2.5 is 37.4 here and 120 in Delhi.", src) == ["120"]
    assert (
        ch.ungrounded("Take 2 breaks [faq.md], use an N95 mask.", src) == []
    )  # small, names


# ------------------------------------------------------------------ tools


def test_air_now_uses_cams_while_the_feed_is_old_and_says_so():
    t = tools(age=96)
    r = t.tool_air_now("Vijayawada")
    assert r["source"].startswith("CAMS model estimate") and r["pm25_model"] == 37.4
    assert r["category"] == "Satisfactory" and "paused" in r["data_note"]
    assert r["station"] == "Vijayawada · HB Colony"  # not the closed PWD Grounds
    card = t.cards[-1]
    assert (
        card["type"] == "aqi" and card["model"] and card["map_link"] == "/map?station=1"
    )


def test_air_now_uses_the_station_when_the_feed_is_live():
    r = tools(age=1).tool_air_now("Vijayawada")
    assert (
        r["aqi"] == 80
        and r["pm25_last_hour"] == 34.4
        and r["source"] == "station measurement"
    )


def test_ambiguous_and_telugu_places():
    t = tools(places=GUDIVADA)
    r = t.tool_find_place("Gudivada")
    assert r["status"] == "ambiguous" and len(r["options"]) == 2
    town = [NS(name="Gudivada", detail="Krishna", lat=16.43, lon=80.99, kind="town"),
            NS(name="Gudivada", detail="village", lat=17.60, lon=83.10, kind="village")]  # fmt: skip
    assert (
        tools(places=town).tool_find_place("Gudivada")["status"] == "ok"
    )  # the town wins
    assert (
        t.tool_find_place("విజయవాడలో")["name"] == "Vijayawada"
    )  # Telugu, with a case ending
    assert t.tool_find_place("my location")["status"] == "not_found"
    here = tools(location={"lat": 16.5, "lon": 80.6, "label": "Home"}).tool_find_place(
        "here"
    )
    assert here["status"] == "ok" and here["name"] == "Home"


def test_unknown_tool_and_bad_arguments_do_not_crash():
    t = tools()
    assert "error" in t.run("send_email", {}) and "error" in t.run(
        "air_now", {"city": "X"}
    )
    assert t.run("health_advice", {"category": "Fine"})["error"].startswith("category")


# ------------------------------------------------------------------ the chat loop


def call(name, **args):
    return lm.Reply(tool_calls=[{"id": "c1", "name": name, "arguments": args}])


def service(replies, **kw):
    return ch.ChatService(
        lm.ScriptedLLM(replies),
        lambda loc, lang: tools(lang=lang, **kw),
        now=lambda: NOW,
    )


def test_tool_loop_cards_disclaimer_and_old_data_note():
    s = service([call("air_now", place="Vijayawada"), call("health_advice", category="Satisfactory"),
                 lm.Reply(content="Air in Vijayawada is Satisfactory, PM2.5 about 37 µg/m³. Jogging is fine.")])  # fmt: skip
    out = s.answer(
        [{"role": "user", "content": "Is it safe to jog now in Vijayawada?"}]
    )
    assert [c["name"] for c in out["tool_calls"]] == ["air_now", "health_advice"]
    assert out["cards"][0]["type"] == "aqi" and out["numbers_checked"]
    assert (
        texts.text("health.disclaimer") in out["answer"]
    )  # added: the model left it out
    assert (
        texts.text("assistant.dataOld") in out["answer"]
    )  # old feed, not mentioned by the model


def test_invented_numbers_are_retried_then_removed():
    s = service([call("air_now", place="Vijayawada"),
                 lm.Reply(content="AQI is 155 and PM2.5 is 37.4 (CAMS)."),
                 lm.Reply(content="AQI is 155 (CAMS model).")])  # fmt: skip
    out = s.answer([{"role": "user", "content": "Air in Vijayawada?"}])
    assert "155" not in out["answer"] and not out["numbers_checked"]
    assert texts.text("assistant.numbersRemoved") in out["answer"]


def test_knowledge_excerpts_are_given_and_citations_checked():
    seen = {}

    def reply(system, messages):
        seen["system"] = system
        return lm.Reply(
            content="Particles smaller than 2.5 micrometres [faq.md] [made_up.md]."
        )

    out = service([reply]).answer(
        [{"role": "user", "content": "What is PM2.5?"}], lang="te"
    )
    assert (
        "[faq.md] What is PM2.5?" in seen["system"]
        and "Answer in English" in seen["system"]
    )
    assert (
        out["sources"] == ["faq.md"]
        and "made_up.md" not in out["answer"]
        and out["numbers_checked"]
    )
    assert texts.text("assistant.englishOnly") not in out["answer"]  # asked in English


def test_telugu_question_gets_an_english_answer_with_one_line_saying_so():
    s = service([call("air_now", place="Vijayawada"), call("health_advice", category="Satisfactory"),
                 lm.Reply(content="The air in Vijayawada is Satisfactory (CAMS model estimate).")])  # fmt: skip
    out = s.answer(
        [{"role": "user", "content": "విజయవాడలో ఇప్పుడు జాగింగ్ చేయడం సురక్షితమేనా?"}], lang="te"
    )
    assert out["answer"].startswith(texts.text("assistant.englishOnly"))
    assert (
        texts.text("health.disclaimer", "en") in out["answer"]
    )  # English texts, not Telugu
    assert texts.text("health.disclaimer", "te") not in out["answer"]
    assert texts.is_telugu("విజయవాడలో గాలి?") and not texts.is_telugu("Air in Vijayawada?")


# ------------------------------------------------------------------ models


def test_json_protocol_and_the_system_ollama_guard():
    r = lm.parse_json_reply(
        '<think>x</think>{"tool_calls": [{"name": "air_now", "arguments": {"place": "Guntur"}}]}'
    )
    assert r.tool_calls[0]["name"] == "air_now" and r.tool_calls[0]["arguments"] == {
        "place": "Guntur"
    }
    assert lm.parse_json_reply('{"answer": "Hello"}').content == "Hello"
    assert lm.parse_json_reply("plain text").content == "plain text"
    with pytest.raises(ValueError):
        lm.OllamaLLM("http://127.0.0.1:11434", "qwen3:8b")


def test_busy_when_the_gpu_has_no_room(monkeypatch):
    llm = lm.OllamaLLM("http://127.0.0.1:11435", "qwen3:8b")

    def get(url, timeout):
        body = (
            {"models": []}
            if url.endswith("/api/ps")
            else {"models": [{"name": "qwen3:8b", "size": 5 * 2**30}]}
        )
        return NS(json=lambda: body)

    monkeypatch.setattr(lm.httpx, "get", get)
    monkeypatch.setattr(lm, "gpu_free_mb", lambda: 3000)
    with pytest.raises(lm.AssistantBusy):
        llm.ensure_room()
    monkeypatch.setattr(lm, "gpu_free_mb", lambda: 12000)
    llm.ensure_room()  # enough room: no error


def test_api_answers_and_says_busy(tmp_path):
    from fastapi.testclient import TestClient

    from backend.config import Settings
    from backend.main import create_app
    from tests.test_api import aqi_rows, hourly_rows, station_rows

    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    app = create_app(Settings(data_dir=tmp_path, assistant_provider="off"))
    api = TestClient(app)
    body = {"messages": [{"role": "user", "content": "What is PM2.5?"}], "lang": "te"}
    r = api.post("/api/v1/assistant/chat", json=body)
    assert r.status_code == 503 and r.json()["detail"]["message"] == texts.text(
        "assistant.off", "te"
    )
    app.state.assistant = service([lm.Reply(content="Fine particles [faq.md].")])
    r = api.post("/api/v1/assistant/chat", json=body)
    assert r.status_code == 200 and r.json()["sources"] == ["faq.md"]

    def busy(*a):
        raise lm.AssistantBusy("no room")

    app.state.assistant = service([busy])
    r = api.post("/api/v1/assistant/chat", json=body)
    assert r.status_code == 503 and r.json()["detail"]["busy"] is True


def test_excerpt_numbers_count_only_where_the_answer_uses_the_excerpt():
    # Since 27 Oct 2026 an excerpt counts when cited or when the answer clearly draws on it
    # (ml: small models leave citations out); a number that only happens to be in an
    # unrelated excerpt still does not count.
    used = service(
        [lm.Reply(content="PM2.5 particles are smaller than 2.5 micrometres.")]
    )
    assert used.answer([{"role": "user", "content": "What is it?"}])["numbers_checked"]
    other = service(
        [
            lm.Reply(content="The bridge is 2.5 km long."),
            lm.Reply(content="The bridge is 2.5 km long."),
        ]
    )
    assert not other.answer([{"role": "user", "content": "How long is the bridge?"}])[
        "numbers_checked"
    ]


def test_json_protocol_merges_turns_for_strict_templates():
    llm = lm.OllamaLLM("http://127.0.0.1:11435", "x")
    msgs = [{"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "a", "arguments": {}},
                                                                 {"id": "2", "name": "b", "arguments": {}}]},
            {"role": "tool", "content": "r1", "name": "a"}, {"role": "tool", "content": "r2", "name": "b"}]  # fmt: skip
    roles = [m["role"] for m in llm._messages("sys", msgs, native=False)]
    assert roles == ["system", "user", "assistant", "user"]


def test_json_answer_with_line_breaks_is_unwrapped():
    r = lm.parse_json_reply('{"answer": "line one\nline two"}')
    assert r.content == "line one\nline two"


def test_best_time_gives_no_time_and_no_card_without_a_forecast():
    bt = NS(advice_available=False, best=[], top=[], options=[])
    places = [
        NS(name="Guntur", detail="Guntur", lat=16.3, lon=80.4),
        NS(name="Eluru", detail="Eluru", lat=16.7, lon=81.1),
    ]
    t = tools(places=places, trips=NS(best_times=lambda *a, **k: bt))
    out = t.tool_best_time("Guntur", "Eluru")
    assert (
        out["no_timing_advice"] is True
        and "best_departure" not in out
        and "good_departures" not in out
    )
    assert "leaving_now_is_fine" not in out and t.cards == []
