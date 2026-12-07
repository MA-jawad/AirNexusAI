"""Tests for the Telegram bot (backend/bots/telegram.py, docs/telegram.md) against a fake
Telegram server (httpx MockTransport): no network, no GPU. The assistant is scripted and the
tools use the fake services of tests/test_assistant.py.

Run: .venv/bin/python -m pytest tests/test_telegram.py
"""

import json
from datetime import timedelta
from types import SimpleNamespace as NS

import httpx
import pytest

from backend.bots import telegram as tg
from backend.config import public_url
from backend.services.assistant import chat as ch
from backend.services.assistant import llm as lm
from backend.services.assistant import texts
from backend.services.assistant.tools import Tools
from tests.test_assistant import NOW, FakeCams, FakeGeocode, FakeKB, FakeService, call

TOKEN = "123456:SECRET-test-token"


class FakeTelegram:
    """The Bot API methods the bot uses; records what it sends."""

    def __init__(self):
        self.updates: list[dict] = []
        self.sent: list[dict] = []
        self.actions: list[dict] = []
        self.fail = False
        self.next_id = 100

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith(f"/bot{TOKEN}/")
        method = request.url.path.rsplit("/", 1)[1]
        body = json.loads(request.content or b"{}")
        if self.fail:
            return httpx.Response(
                401, json={"ok": False, "description": f"Unauthorized bot{TOKEN}"}
            )
        if method == "getUpdates":
            out = [u for u in self.updates if u["update_id"] >= body.get("offset", 0)]
            return httpx.Response(200, json={"ok": True, "result": out})
        if method == "sendMessage":
            self.sent.append(body)
        elif method == "sendChatAction":
            self.actions.append(body)
        return httpx.Response(200, json={"ok": True, "result": True})

    def message(
        self, text=None, user=7, location=None, age=timedelta(0), chat_type="private"
    ):
        m = {"message_id": len(self.updates) + 1, "date": int((NOW - age).timestamp()),
             "chat": {"id": user, "type": chat_type}, "from": {"id": user}}  # fmt: skip
        if text is not None:
            m["text"] = text
        if location:
            m["location"] = {"latitude": location[0], "longitude": location[1]}
        self.updates.append({"update_id": self.next_id, "message": m})
        self.next_id += 1

    def texts(self) -> list[str]:
        return [m["text"] for m in self.sent]


def route(minutes, km, breathed, exposure, same_as=None):
    return NS(time_minutes=minutes, distance_km=km, mean_pm25=breathed - 3, breathed_pm25=breathed,
              exposure=exposure, busy_km=0.0, same_as=same_as, google_waypoints=[(16.4, 80.5)])  # fmt: skip


class FakeTrips:
    def plan(self, points, mode, lam, when):
        return NS(fastest=route(52.2, 34.12, 44.2, 100.0), cleanest=route(55.4, 35.0, 43.1, 92.0), quiet=None,
                  street_level=False, depart_utc=NOW, base_date="2026-10-13", typical_cycle=True)  # fmt: skip


PLACES = [NS(name="Guntur", detail="Guntur district", lat=16.31, lon=80.44),
          NS(name="Gudivada", detail="Krishna district", lat=16.43, lon=80.99),
          NS(name="Gudivada", detail="Visakhapatnam district", lat=17.60, lon=83.10)]  # fmt: skip


def tools(location, lang):
    return Tools(FakeService(96), FakeCams(), None, FakeTrips(), FakeGeocode(PLACES), None, FakeKB(),
                 location=location, lang=lang, now=lambda: NOW)  # fmt: skip


class ScriptedOllama(lm.ScriptedLLM):
    def __init__(self, replies, loaded=True):
        super().__init__(replies)
        self.is_loaded = loaded

    def loaded(self):
        return self.is_loaded


def make_bot(replies=(), loaded=True, public=None, log_path=None, assistant=True):
    fake = FakeTelegram()
    api = tg.TelegramAPI(
        TOKEN,
        base="http://fake-telegram",
        client=httpx.Client(transport=httpx.MockTransport(fake.handler)),
    )
    svc = (
        ch.ChatService(ScriptedOllama(list(replies), loaded), tools, now=lambda: NOW)
        if assistant
        else None
    )
    clock = {"now": NOW}
    bot = tg.Bot(
        api, svc, tools, public, tg.MessageLog(log_path), now=lambda: clock["now"]
    )
    return bot, fake, clock


def step(bot):
    bot.poll_once(timeout=0)
    bot.drain()


# ------------------------------------------------------------------ commands


def test_start_help_and_unknown_commands():
    bot, fake, _ = make_bot()
    fake.message("/start")
    fake.message("/help")
    fake.message("/weather")
    step(bot)
    assert "Ask AP Air" in fake.texts()[0] and "not medical advice" in fake.texts()[0]
    button = fake.sent[0]["reply_markup"]["keyboard"][0][0]
    assert button["request_location"] is True
    assert fake.texts()[1] == tg.HELP and fake.texts()[2] == tg.HELP
    assert bot.offset == 103  # every update is taken only once
    step(bot)
    assert len(fake.sent) == 3


def test_air_command_uses_the_tools_and_says_the_data_is_old():
    bot, fake, _ = make_bot()
    fake.message("/air Vijayawada")
    step(bot)
    text = fake.texts()[-1]
    assert text.startswith(
        "Vijayawada: Satisfactory (CAMS model estimate, not a measurement)"
    )
    assert (
        "37.4 µg/m³" in text
        and "paused" in text
        and "Last measured AQI there: 80" in text
    )
    assert texts.text("health.disclaimer") in text
    assert "http" not in text  # no public site yet: no map link
    assert fake.actions[0]["action"] == "typing"


def test_map_links_only_with_a_public_url():
    bot, fake, _ = make_bot(public="https://air.example.org")
    fake.message("/air Vijayawada")
    step(bot)
    assert "Our map: https://air.example.org/map?station=1" in fake.texts()[-1]
    assert (
        public_url("http://127.0.0.1:5180") is None
        and public_url("http://localhost:8010") is None
    )
    assert (
        public_url("https://air.example.org/") == "https://air.example.org"
        and public_url("") is None
    )


def test_ambiguous_unknown_and_missing_places():
    bot, fake, _ = make_bot()
    fake.message("/air Gudivada")
    fake.message("/air Atlantis")
    fake.message("/air")
    step(bot)
    c, a, b = fake.texts()  # the instant reply comes before the queued answers
    assert (
        "several places called Gudivada" in a
        and "Krishna district" in a
        and "Visakhapatnam district" in a
    )
    assert "could not find 'Atlantis'" in b
    assert c == tg.NO_PLACE


def test_route_command_short_text_with_a_google_maps_link():
    bot, fake, _ = make_bot()
    fake.message("/route Guntur to Vijayawada by bike")
    fake.message("/route Guntur")
    step(bot)
    usage, text = fake.texts()  # the instant reply comes first
    assert text.startswith("Guntur → Vijayawada by two-wheeler")
    assert "Fastest: 52 min, 34.1 km, PM2.5 breathed about 44.2 µg/m³" in text
    assert "8.0 % less PM2.5" in text and "paused" in text
    assert (
        "Google Maps: https://www.google.com/maps/dir/?" in text
        and "travelmode=two-wheeler" in text
    )
    assert "Our map" not in text and "127.0.0.1" not in text
    assert usage == tg.ROUTE_USAGE
    assert tg.parse_route("from Kurnool to Tirupati") == ("Kurnool", "Tirupati", "car")
    assert tg.parse_route("A to B by plane") is None


def test_shared_location_gives_the_air_near_me_and_is_used_in_questions():
    seen = {}

    def reply(system, messages):
        seen["system"] = system
        return lm.Reply(content="Near you the air is Satisfactory (CAMS model).")

    bot, fake, _ = make_bot([reply])
    fake.message(location=(16.52, 80.63))
    step(bot)
    assert fake.texts()[-1].startswith("your location: Satisfactory")
    fake.message("Is the air ok near me?")
    step(bot)
    assert "16.5200, 80.6300" in seen["system"]
    fake.message("/forget")
    step(bot)
    assert bot.chats[7].location is None and bot.chats[7].history == []


# ------------------------------------------------------------------ free questions


def test_question_goes_to_the_assistant_with_its_rules_and_history():
    bot, fake, _ = make_bot([call("air_now", place="Vijayawada"), call("health_advice", category="Satisfactory"),
                             lm.Reply(content="Jogging is fine for most people (CAMS model estimate)."),
                             lm.Reply(content="Tomorrow, sorry, I have no forecast numbers."),
                             lm.Reply(content="Tomorrow, sorry, I have no forecast numbers.")])  # fmt: skip  (2nd: after the data-tool reminder)
    fake.message("Is it safe to jog now in Vijayawada?")
    step(bot)
    text = fake.texts()[-1]
    assert "Jogging is fine" in text and texts.text("health.disclaimer") in text
    assert "/map?station" not in text  # map links only with PUBLIC_URL
    fake.message("And tomorrow?")
    step(bot)
    assert [m["role"] for m in bot.chats[7].history] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]


def test_telugu_question_gets_english_with_one_line():
    bot, fake, _ = make_bot([lm.Reply(content="PM2.5 means fine particles [faq.md].")])
    fake.message("PM2.5 అంటే ఏమిటి?")
    step(bot)
    text = fake.texts()[-1]
    assert (
        text.startswith(texts.text("assistant.englishOnly"))
        and "Sources: faq.md" in text
    )


def test_one_moment_when_the_model_is_loading_and_busy_when_the_gpu_is_full():
    def busy(*a):
        raise lm.AssistantBusy("no room")

    bot, fake, _ = make_bot([busy], loaded=False)
    fake.message("Air in Guntur?")
    step(bot)
    assert fake.texts() == [tg.ONE_MOMENT, texts.text("assistant.busy")]
    assert bot.chats[7].history == []  # unanswered: not kept

    bot, fake, _ = make_bot([lm.Reply(content="Fine.")] * 9)
    for i in range(tg.MAX_WAITING + 1):
        fake.message(f"Question {i}?", user=100 + i)
    bot.poll_once(timeout=0)  # all arrive before the worker runs
    assert fake.texts().count(tg.ONE_MOMENT) == tg.MAX_WAITING - 1
    assert fake.texts()[-1] == texts.text("assistant.busy")


def test_assistant_off_and_errors_are_polite():
    bot, fake, _ = make_bot(assistant=False)
    fake.message("Air in Guntur?")
    step(bot)
    assert fake.texts() == [texts.text("assistant.off")]

    def boom(*a):
        raise KeyError("x")

    bot, fake, _ = make_bot([boom])
    fake.message("Air in Guntur?")
    step(bot)
    assert fake.texts()[-1] == texts.text("chat.error")


def test_groups_old_messages_and_stickers():
    bot, fake, _ = make_bot()
    fake.message("/help", chat_type="group")
    fake.message("/help", age=timedelta(hours=2))
    fake.message(None)
    step(bot)
    assert fake.texts() == [tg.OFFLINE, tg.NOT_TEXT]


# ------------------------------------------------------------------ limits, privacy, token


def test_rate_limit_per_user_said_once():
    bot, fake, clock = make_bot()
    for _ in range(tg.PER_MINUTE + 3):
        fake.message("/help")
    fake.message("/help", user=8)  # another user is not limited
    step(bot)
    assert (
        fake.texts().count(tg.HELP) == tg.PER_MINUTE + 1
        and fake.texts().count(tg.SLOW_DOWN) == 1
    )
    clock["now"] = NOW + timedelta(minutes=2)
    fake.updates = []
    fake.message("/help", age=timedelta(minutes=-2))
    step(bot)
    assert fake.texts()[-1] == tg.HELP


def test_message_log_keeps_7_days_without_ids_or_locations(tmp_path):
    path = tmp_path / "telegram_messages.jsonl"
    bot, fake, _ = make_bot(
        [lm.Reply(content="Fine particles [faq.md].")], log_path=path
    )
    fake.message("What is PM2.5?", user=4242)
    fake.message(location=(16.52, 80.63), user=4242)
    step(bot)
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    assert [r["kind"] for r in rows] == ["question", "location"]
    assert rows[0]["text"] == "What is PM2.5?" and "Fine particles" in rows[0]["answer"]
    raw = path.read_text()
    assert "4242" not in raw and "16.52" not in raw and len(rows[0]["user"]) == 12
    log = tg.MessageLog(path)
    assert log.prune(NOW + timedelta(days=6)) == 0
    assert log.prune(NOW + timedelta(days=8)) == 2 and path.read_text() == ""


def test_the_token_never_shows_in_errors_or_logs(caplog):
    bot, fake, _ = make_bot()
    fake.fail = True
    with pytest.raises(tg.TelegramError) as err:
        bot.poll_once(timeout=0)
    assert TOKEN not in str(err.value) and "<token>" in str(err.value)
    broken = tg.TelegramAPI(TOKEN, base="http://fake", client=httpx.Client(transport=httpx.MockTransport(
        lambda r: (_ for _ in ()).throw(httpx.ConnectError(f"cannot reach {r.url}")))))  # fmt: skip
    with pytest.raises(tg.TelegramError) as err:
        broken.call("getMe")
    assert TOKEN not in str(err.value)
    f = tg.RedactToken(TOKEN)
    import logging

    rec = logging.LogRecord(
        "x",
        logging.INFO,
        "",
        0,
        "url %s",
        (f"https://api.telegram.org/bot{TOKEN}/getMe",),
        None,
    )
    f.filter(rec)
    assert TOKEN not in rec.getMessage()


# ------------------------------------------------------------------ admin: /admin <code>, /status


def test_admin_pairing_saves_the_chat_id_and_only_the_admin_gets_status(tmp_path):
    import time as _time

    bot, fake, _ = make_bot()
    pair, env = tmp_path / "pair.json", tmp_path / ".env"
    env.write_text("TELEGRAM_BOT_TOKEN=x\n")
    pair.write_text(
        json.dumps(
            {"code": "c0ffee12", "expires": (NOW + timedelta(minutes=30)).isoformat()}
        )
    )
    bot.pair_file, bot.env_file, bot.status_report = (
        pair,
        env,
        lambda: "AP Air status: all fine",
    )
    fake.message("/status", user=7)  # nobody is admin yet: just the help
    fake.message("/admin wrong", user=8)
    fake.message("/admin c0ffee12", user=7)
    fake.message("/admin c0ffee12", user=8)  # the code works once
    step(bot)
    assert fake.texts() == [tg.HELP, tg.HELP, fake.texts()[2], tg.HELP]
    assert fake.texts()[2].startswith("Saved: this chat gets the watchdog alerts")
    assert bot.admin_id == 7 and not pair.exists()
    assert env.read_text().splitlines() == ["TELEGRAM_BOT_TOKEN=x", "ADMIN_CHAT_ID=7"]
    fake.message("/status", user=8)
    fake.message("/status", user=7)
    step(bot)
    for _ in range(50):  # /status answers from a thread
        if fake.texts()[-1] == "AP Air status: all fine":
            break
        _time.sleep(0.02)
    assert fake.texts()[-2:] == [tg.HELP, "AP Air status: all fine"]


def test_expired_pairing_code_is_refused(tmp_path):
    bot, fake, _ = make_bot()
    pair = tmp_path / "pair.json"
    pair.write_text(
        json.dumps(
            {"code": "c0ffee12", "expires": (NOW - timedelta(minutes=1)).isoformat()}
        )
    )
    bot.pair_file, bot.env_file = pair, tmp_path / ".env"
    fake.message("/admin c0ffee12")
    step(bot)
    assert fake.texts() == [tg.HELP] and bot.admin_id is None
