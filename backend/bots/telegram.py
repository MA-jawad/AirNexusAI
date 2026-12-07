""" "Ask AP Air" on Telegram (docs/telegram.md): the same assistant as the website, through
Telegram's Bot API with long polling (no public server needed).

- /air <place> and /route <from> to <to> call the assistant's tools directly (fast, no model);
  a shared location gives the air near you; any other text goes to the chat assistant
  (backend/services/assistant/chat.py) with its rules: numbers only from tools, health =
  general guidance, old data said plainly.
- One worker answers one question at a time (the GPU is shared). If the model must load first
  or others are waiting, the bot says "One moment…" first; if the GPU has no room, "busy, try
  again in a minute".
- Per-user rate limit. What is stored and for how long: docs/telegram.md (in memory: the last
  messages of a chat for 30 min; on disk: data/logs/telegram_messages.jsonl, 7 days).
- The token comes from TELEGRAM_BOT_TOKEN (environment or .env) and is never printed: it is
  removed from every log line and error.

Run (tmux window "telegram", restarted on crash):  scripts/telegram.sh
"""

import hashlib
import hmac
import json
import logging
import os
import queue
import re
import secrets
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from backend.services.assistant import texts
from backend.services.assistant.llm import AssistantBusy, AssistantUnavailable

ROOT = Path(__file__).resolve().parent.parent.parent
API = "https://api.telegram.org"
LOG_DIR = ROOT / "data" / "logs"

POLL_SECONDS = 50  # long polling: Telegram holds the request until a message comes
PER_MINUTE = 5  # messages per user
PER_DAY = 100
MAX_WAITING = 4  # questions waiting for the model; more: "busy"
HISTORY = 6  # messages of a chat the assistant sees (3 questions + answers)
FORGET_AFTER = timedelta(minutes=30)  # chat history and shared location, in memory
LOG_DAYS = 7  # the message log on disk
TOO_OLD = timedelta(minutes=10)  # messages sent while the bot was off
MAX_TEXT = 4000  # Telegram's limit is 4096 characters

MODES = {"car": "car", "bike": "two_wheeler", "two-wheeler": "two_wheeler", "two_wheeler": "two_wheeler",
         "scooter": "two_wheeler", "motorbike": "two_wheeler", "bus": "bus", "cycle": "cycle",
         "bicycle": "cycle", "walk": "walk", "foot": "walk", "walking": "walk"}  # fmt: skip
MODE_NAME = {
    "car": "car (AC)",
    "two_wheeler": "two-wheeler",
    "bus": "bus",
    "cycle": "cycle",
    "walk": "walking",
}

WELCOME = (
    "Hello! I'm Ask AP Air, the air-quality assistant of the AP Air Quality project (Andhra Pradesh).\n\n"
    "Ask me in English, for example:\n"
    "• Is it safe to jog now in Vijayawada?\n"
    "• /air Guntur\n"
    "• /route Guntur to Vijayawada by bike\n"
    '• or tap "Share my location" for the air near you.\n\n'
    "Answers use our data; health tips are general guidance, not medical advice. /help lists everything."
)
HELP = (
    "What I can do:\n"
    "/air <place>: the air now (e.g. /air Tirupati)\n"
    "/route <from> to <to> [by car / bike / bus / cycle / walk]: the fastest and the cleanest route\n"
    'Share your location (📎 → Location): the air near you, and "near me" in questions\n'
    "Any question in English: forecasts, health, best time to leave, news, stations, what PM2.5 means\n"
    "/forget: forget this chat and your location\n\n"
    "I work in English for now. Messages are kept for 7 days for debugging, then deleted (/privacy)."
)
PRIVACY = (
    "What this bot keeps:\n"
    "• In memory: your last few messages and a shared location, for 30 minutes (so follow-up questions work). "
    "/forget clears them now.\n"
    "• On disk: your messages and the answers, with a scrambled user number (not your name or Telegram id), "
    "for 7 days, to fix mistakes; then they are deleted. Shared locations are not written to disk.\n"
    "• Telegram itself keeps the chat as with any bot."
)
SLOW_DOWN = "You're sending messages quickly. Please wait a minute and try again."
DAILY_LIMIT = "You've reached today's limit of questions. Please try again tomorrow."
ONE_MOMENT = "One moment… (the assistant is starting up or answering someone else)"
NOT_TEXT = "I can read text messages and shared locations only."
OFFLINE = "Sorry, I was offline when you sent this. Please ask again."
NO_PLACE = (
    "Which place? For example: /air Vijayawada, or share your location (📎 → Location)."
)
ROUTE_USAGE = "Please write it like this: /route Guntur to Vijayawada (optionally: by bike / car / bus / cycle / walk)."

log = logging.getLogger("telegram")


class TelegramError(RuntimeError):
    pass


class TelegramAPI:
    """The few Bot API methods we use. Errors never contain the token (it is in the URL)."""

    def __init__(self, token: str, base: str = API, client: httpx.Client | None = None):
        self._url = f"{base}/bot{token}"
        self._token = token
        self.client = client or httpx.Client(timeout=POLL_SECONDS + 15)

    def call(self, method: str, **params) -> object:
        try:
            r = self.client.post(f"{self._url}/{method}", json=params)
            body = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TelegramError(f"{method}: {exc.__class__.__name__}") from None
        if not body.get("ok"):
            desc = str(body.get("description", r.status_code)).replace(
                self._token, "<token>"
            )
            raise TelegramError(f"{method}: {desc}")
        return body["result"]


class RedactToken(logging.Filter):
    def __init__(self, token: str):
        super().__init__()
        self.token = token

    def filter(self, record: logging.LogRecord) -> bool:
        if self.token:
            record.msg = str(record.getMessage()).replace(self.token, "<token>")
            record.args = ()
        return True


@dataclass
class Chat:
    """What the bot keeps about one chat, in memory only."""

    history: list[dict] = field(default_factory=list)
    location: dict | None = None
    seen: datetime | None = None
    sent: deque = field(default_factory=deque)  # message times, for the rate limit
    warned: datetime | None = None


class MessageLog:
    """Debug log on disk: questions, answers, tools, seconds; a keyed hash instead of the
    Telegram user id; no locations. Lines older than LOG_DAYS are deleted."""

    def __init__(self, path: Path | None, days: int = LOG_DAYS):
        self.path, self.days = path, days
        self.key = b""
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            salt = path.with_name("telegram_salt")
            if not salt.exists():
                salt.write_text(secrets.token_hex(16))
                salt.chmod(0o600)
            self.key = salt.read_text().strip().encode()

    def user(self, user_id: int) -> str:
        return hmac.new(self.key, str(user_id).encode(), hashlib.sha256).hexdigest()[
            :12
        ]

    def write(self, now: datetime, user_id: int, **row) -> None:
        if not self.path:
            return
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": now.isoformat(timespec="seconds"), "user": self.user(user_id), **row},
                               ensure_ascii=False) + "\n")  # fmt: skip

    def prune(self, now: datetime) -> int:
        if not self.path or not self.path.exists():
            return 0
        keep, dropped = [], 0
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                t = datetime.fromisoformat(json.loads(line)["time"])
            except (ValueError, KeyError, TypeError):
                t = None
            if t and now - t < timedelta(days=self.days):
                keep.append(line)
            else:
                dropped += 1
        if dropped:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text("".join(x + "\n" for x in keep), encoding="utf-8")
            tmp.replace(self.path)
        return dropped


def plain(text: str) -> str:
    """Telegram gets plain text (no Markdown parsing): drop the model's ** and # marks."""
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"^#+\s*", "", text, flags=re.MULTILINE)
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…"


class Bot:
    def __init__(self, api: TelegramAPI, chat_service, tools_factory: Callable, public_url: str | None = None,
                 message_log: MessageLog | None = None, now: Callable[[], datetime] = lambda: datetime.now(UTC),
                 admin_id: int | None = None, status_report: Callable[[], str] | None = None,
                 pair_file: Path | None = None, env_file: Path = ROOT / ".env"):  # fmt: skip
        """`chat_service`: the assistant (ChatService) or None when it is off;
        `tools_factory(location, lang)`: its tools, for /air and /route;
        `admin_id`: the developer's chat (ADMIN_CHAT_ID), the only one allowed /status;
        `pair_file`: the one-time code of `python -m backend.ops pair` for "/admin <code>"."""
        self.api, self.assistant, self.tools_factory = api, chat_service, tools_factory
        self.public_url, self.now = public_url, now
        self.admin_id, self.status_report = admin_id, status_report
        self.pair_file, self.env_file = pair_file, env_file
        self.log = message_log or MessageLog(None)
        self.chats: dict[int, Chat] = {}
        self.jobs: queue.Queue = queue.Queue()
        self.offset = 0

    # ------------------------------------------------------------------ sending

    def send(self, chat_id: int, text: str, **extra) -> None:
        try:
            self.api.call(
                "sendMessage",
                chat_id=chat_id,
                text=plain(text),
                disable_web_page_preview=True,
                **extra,
            )
        except TelegramError as exc:
            log.warning("send failed: %s", exc)

    def typing(self, chat_id: int) -> None:
        try:
            self.api.call("sendChatAction", chat_id=chat_id, action="typing")
        except TelegramError:
            pass

    def link(self, path: str | None) -> str | None:
        """Our website link, only when the site is public (PUBLIC_URL)."""
        return f"{self.public_url}{path}" if self.public_url and path else None

    # ------------------------------------------------------------------ polling

    def poll_once(self, timeout: int = POLL_SECONDS) -> int:
        updates = self.api.call(
            "getUpdates",
            offset=self.offset,
            timeout=timeout,
            allowed_updates=["message"],
        )
        for u in updates:
            self.offset = max(self.offset, u["update_id"] + 1)
            try:
                self.handle(u)
            except Exception as exc:  # one bad message must not stop the bot
                log.exception("update failed: %s", exc.__class__.__name__)
        return len(updates)

    def worker(self) -> None:
        while True:
            self.run_job(self.jobs.get())

    def drain(self) -> None:
        """Run the waiting jobs now (tests)."""
        while not self.jobs.empty():
            self.run_job(self.jobs.get_nowait())

    def run_job(self, job) -> None:
        chat_id, user_id, fn, kind, text = job
        t0 = time.time()
        outcome, answer, tools = "ok", "", []
        try:
            answer, tools = fn()
        except AssistantBusy:
            outcome, answer = "busy", texts.text("assistant.busy")
        except AssistantUnavailable:
            outcome, answer = "off", texts.text("assistant.off")
        except Exception as exc:  # the user gets a polite message, the log the type
            log.exception("job failed: %s", exc.__class__.__name__)
            outcome, answer = "error", texts.text("chat.error")
        self.send(chat_id, answer)
        seconds = round(time.time() - t0, 1)
        log.info("%s %s %s %.1f s", self.log.user(user_id), kind, outcome, seconds)
        self.log.write(self.now(), user_id, kind=kind, text=text, answer=answer, tools=tools, outcome=outcome,
                       seconds=seconds)  # fmt: skip

    # ------------------------------------------------------------------ messages

    def chat(self, chat_id: int) -> Chat:
        c = self.chats.setdefault(chat_id, Chat())
        now = self.now()
        if c.seen and now - c.seen > FORGET_AFTER:
            c.history, c.location = [], None
        c.seen = now
        return c

    def limited(self, c: Chat, chat_id: int) -> bool:
        now = self.now()
        while c.sent and now - c.sent[0] > timedelta(days=1):
            c.sent.popleft()
        last_minute = sum(now - t < timedelta(minutes=1) for t in c.sent)
        message = (
            DAILY_LIMIT
            if len(c.sent) >= PER_DAY
            else SLOW_DOWN
            if last_minute >= PER_MINUTE
            else None
        )
        if message is None:
            c.sent.append(now)
            return False
        if not c.warned or now - c.warned > timedelta(
            minutes=1
        ):  # say it once, not to every message
            c.warned = now
            self.send(chat_id, message)
        return True

    def handle(self, update: dict) -> None:
        m = update.get("message")
        if not m or m.get("chat", {}).get("type") != "private":
            return  # private chats only (no groups)
        chat_id, user_id = m["chat"]["id"], m.get("from", {}).get("id", m["chat"]["id"])
        sent = datetime.fromtimestamp(m.get("date", 0), UTC)
        if self.now() - sent > TOO_OLD:
            self.send(chat_id, OFFLINE)
            return
        c = self.chat(chat_id)
        if self.limited(c, chat_id):
            return
        if "location" in m:
            c.location = {
                "lat": m["location"]["latitude"],
                "lon": m["location"]["longitude"],
                "label": "your location",
            }
            self.queue(
                chat_id,
                user_id,
                lambda: self.air(c, "my location"),
                "location",
                "(location shared)",
            )
            return
        text = (m.get("text") or "").strip()
        if not text:
            self.send(chat_id, NOT_TEXT)
            return
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower() if cmd.startswith("/") else ""
        arg = arg.strip()
        if cmd == "/start":
            keyboard = {"keyboard": [[{"text": "📍 Share my location", "request_location": True}]],
                        "resize_keyboard": True, "is_persistent": False}  # fmt: skip
            self.send(chat_id, WELCOME, reply_markup=keyboard)
        elif cmd == "/help":
            self.send(chat_id, HELP)
        elif cmd == "/privacy":
            self.send(chat_id, PRIVACY)
        elif (
            cmd == "/status" and self.admin_id is not None and chat_id == self.admin_id
        ):
            self.typing(chat_id)
            report = self.status_report or (lambda: "no status report configured")
            threading.Thread(
                target=lambda: self.send(chat_id, report()), daemon=True
            ).start()
        elif cmd == "/admin" and self.claim_admin(chat_id, arg):
            self.send(
                chat_id,
                "Saved: this chat gets the watchdog alerts and may use /status.",
            )
        elif cmd == "/forget":
            c.history, c.location = [], None
            self.send(chat_id, "Done: I forgot this chat and your location.")
        elif cmd == "/air":
            if not arg and not c.location:
                self.send(chat_id, NO_PLACE)
            else:
                self.queue(
                    chat_id,
                    user_id,
                    lambda: self.air(c, arg or "my location"),
                    "air",
                    text,
                )
        elif cmd == "/route":
            parsed = parse_route(arg)
            if not parsed:
                self.send(chat_id, ROUTE_USAGE)
            else:
                self.queue(
                    chat_id, user_id, lambda: self.route(c, *parsed), "route", text
                )
        elif cmd:
            self.send(chat_id, HELP)
        else:
            self.ask(chat_id, user_id, c, text)

    def claim_admin(self, chat_id: int, code: str) -> bool:
        """'/admin <code>' with the valid one-time code: this chat becomes ADMIN_CHAT_ID (.env)."""
        if not self.pair_file or not code or not self.pair_file.exists():
            return False
        try:
            pair = json.loads(self.pair_file.read_text())
            valid = datetime.fromisoformat(pair["expires"]) > self.now()
        except (OSError, ValueError, KeyError):
            return False
        if not valid or not hmac.compare_digest(str(pair["code"]), code.strip()):
            return False
        from dotenv import set_key

        set_key(self.env_file, "ADMIN_CHAT_ID", str(chat_id), quote_mode="never")
        self.pair_file.unlink(missing_ok=True)  # one use only
        self.admin_id = chat_id
        log.info("admin chat saved to .env (ADMIN_CHAT_ID)")
        return True

    def queue(self, chat_id, user_id, fn, kind, text) -> None:
        self.typing(chat_id)
        self.jobs.put((chat_id, user_id, fn, kind, text))

    def ask(self, chat_id: int, user_id: int, c: Chat, text: str) -> None:
        if self.assistant is None:
            self.send(chat_id, texts.text("assistant.off"))
            return
        if self.jobs.qsize() >= MAX_WAITING:
            self.send(chat_id, texts.text("assistant.busy"))
            return
        ready = getattr(self.assistant.llm, "loaded", lambda: True)
        if self.jobs.qsize() > 0 or not ready():
            self.send(chat_id, ONE_MOMENT)
        self.queue(chat_id, user_id, lambda: self.answer(c, text), "question", text)

    # ------------------------------------------------------------------ answers

    def answer(self, c: Chat, text: str) -> tuple[str, list[str]]:
        question = {"role": "user", "content": text}
        out = self.assistant.answer(
            [*c.history, question][-HISTORY:], lang="en", location=c.location
        )
        # Only answered questions join the conversation.
        c.history = [
            *c.history,
            question,
            {"role": "assistant", "content": out["answer"]},
        ][-HISTORY:]
        lines = [out["answer"]]
        for card in out["cards"]:
            if card.get("google_link"):
                lines.append(f"Google Maps: {card['google_link']}")
            if self.link(card.get("map_link")):
                lines.append(f"Our map: {self.link(card['map_link'])}")
        # The answer ends with a readable "Source:" line (since 27 Oct 2026); file names only without it.
        if out["sources"] and "\nSource: " not in out["answer"]:
            lines.append("Sources: " + ", ".join(out["sources"]))
        return "\n\n".join(lines), [t["name"] for t in out["tool_calls"]]

    def air(self, c: Chat, place: str) -> tuple[str, list[str]]:
        tools = self.tools_factory(c.location, "en")
        r = tools.tool_air_now(place)
        problem = place_problem(r, place)
        if problem:
            return problem, ["air_now"]
        if "error" in r:
            lines = [f"{r['place']}: no current air data, sorry."]
            if r.get("last_measured"):
                lines.append(
                    f"Last measured AQI: {r['last_measured']['aqi']} ({r['last_measured']['time']})."
                )
            if r.get("data_note"):
                lines.append(r["data_note"])
            return "\n".join(lines), ["air_now"]
        if "pm25_model" in r:
            lines = [f"{r['place']}: {r['category']} (CAMS model estimate, not a measurement)",
                     (f"PM2.5 about {r['pm25_model']} µg/m³ at {r['time']}, for the station {r['station']} "
                      f"({r['station_km']} km away).")]  # fmt: skip
            if r.get("last_measured"):
                lines.append(
                    f"Last measured AQI there: {r['last_measured']['aqi']} ({r['last_measured']['time']})."
                )
            if r.get("data_note"):
                lines.append(r["data_note"])
        else:
            pm = (
                f", PM2.5 last hour {r['pm25_last_hour']} µg/m³"
                if r.get("pm25_last_hour") is not None
                else ""
            )
            lines = [f"{r['place']}: {r['category']}, AQI {r['aqi']}",
                     f"Station {r['station']} ({r['station_km']} km away){pm}, at {r['time']}."]  # fmt: skip
        if r.get("far_note"):
            lines.append(r["far_note"])
        h = texts.health(r["category"], "en")
        lines.append(
            f"\nHealth: {h['advice_everyone']} Sensitive groups: {h['advice_sensitive_groups']}"
        )
        lines.append(h["disclaimer"])
        card = tools.cards[-1] if tools.cards else {}
        if self.link(card.get("map_link")):
            lines.append(f"\nOur map: {self.link(card['map_link'])}")
        return "\n".join(lines), ["air_now"]

    def route(
        self, c: Chat, origin: str, destination: str, mode: str
    ) -> tuple[str, list[str]]:
        tools = self.tools_factory(c.location, "en")
        r = tools.tool_plan_route(origin, destination, mode=mode)
        problem = place_problem(r, r.get("for", origin))
        if problem:
            return problem, ["plan_route"]
        if "error" in r:
            return (
                f"Sorry, I could not find a route: {r['error'].removeprefix('no route: ')}",
                ["plan_route"],
            )

        def leg(name, d):
            same = " (same roads as the fastest)" if d.get("same_roads_as") else ""
            return (f"{name}: {d['minutes']} min, {d['km']} km, PM2.5 breathed about "
                    f"{d['pm25_breathed_mean']} µg/m³{same}")  # fmt: skip

        lines = [f"{r['from']} → {r['to']} by {MODE_NAME[r['mode']]}, leaving {r['depart']}",
                 leg("Fastest", r["routes"]["fastest"]), leg("Cleanest", r["routes"]["cleanest"])]  # fmt: skip
        if "quiet_streets" in r["routes"]:
            lines.append(leg("Quiet streets", r["routes"]["quiet_streets"]))
        if r.get("estimate_inputs", "stations") != "stations":
            lines.append(f"Estimate uses {r['estimate_inputs']}.")
        if r["cleanest_saves_percent"] > 0:
            lines.append(f"The cleanest route means {r['cleanest_saves_percent']} % less PM2.5 breathed for "
                         f"{r['cleanest_extra_minutes']} extra minutes.")  # fmt: skip
        if r.get("data_note"):
            lines.append(r["data_note"])
        card = tools.cards[-1] if tools.cards else {}
        if card.get("google_link"):
            lines.append(f"\nGoogle Maps: {card['google_link']}")
        if self.link(card.get("map_link")):
            lines.append(f"Our map: {self.link(card['map_link'])}")
        return "\n".join(lines), ["plan_route"]


def parse_route(arg: str) -> tuple[str, str, str] | None:
    """'Guntur to Vijayawada by bike' -> ('Guntur', 'Vijayawada', 'two_wheeler')."""
    arg = re.sub(r"^from\s+", "", arg.strip(), flags=re.IGNORECASE)
    m = re.match(
        r"(.+?)\s+to\s+(.+?)(?:\s+by\s+([\w-]+))?\s*$", arg, flags=re.IGNORECASE
    )
    if not m:
        return None
    mode = MODES.get((m.group(3) or "car").lower())
    if mode is None:
        return None
    return m.group(1).strip(), m.group(2).strip(), mode


def place_problem(r: dict, place: str) -> str | None:
    if r.get("status") == "ambiguous":
        return (
            f"There are several places called {place}. Which one? Try again with one of these:\n• "
            + "\n• ".join(r["options"])
        )
    if r.get("status") == "not_found":
        if place.casefold() in ("my location", "here", "near me", ""):
            return NO_PLACE
        return f"I could not find {place!r} in Andhra Pradesh. Please try another name (in English letters)."
    return None


def token_from_env() -> str | None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        from dotenv import dotenv_values

        token = dotenv_values(ROOT / ".env").get("TELEGRAM_BOT_TOKEN")
    return token or None


def main() -> None:
    token = token_from_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("httpx").setLevel(
        logging.WARNING
    )  # httpx logs URLs, which hold the token
    for h in logging.getLogger().handlers:
        h.addFilter(RedactToken(token or ""))
    if not token:
        log.error("no TELEGRAM_BOT_TOKEN in the environment or .env")
        sys.exit(2)

    from backend.config import Settings
    from backend.main import create_app

    settings = Settings.from_env()
    app = create_app(settings)
    api = TelegramAPI(token)
    try:
        me = api.call("getMe")
    except TelegramError as exc:
        if "Unauthorized" in str(exc) or "Not Found" in str(exc):
            log.error(
                "Telegram refused the token (%s): check TELEGRAM_BOT_TOKEN in .env", exc
            )
            sys.exit(2)  # scripts/telegram.sh does not restart a bad token
        raise
    log.info("bot @%s started; assistant %s; public url %s", me.get("username"), getattr(
        app.state.assistant, "llm", None) and app.state.assistant.llm.name, settings.public_url or "not set (no map links)")  # fmt: skip
    if api.call("getWebhookInfo").get("url"):
        api.call("deleteWebhook")  # long polling and a webhook cannot both be on
        log.info("webhook removed (this bot uses long polling)")
    msg_log = MessageLog(LOG_DIR / "telegram_messages.jsonl")
    from backend import ops

    admin = ops.env("ADMIN_CHAT_ID")
    bot = Bot(api, app.state.assistant, app.state.tools, settings.public_url, msg_log,
              admin_id=int(admin) if admin else None, status_report=ops.report, pair_file=ops.PAIR)  # fmt: skip
    log.info(
        "admin chat %s", "set" if admin else "not set (python -m backend.ops pair)"
    )
    ops.HEARTBEAT.touch()  # the watchdog's sign of life
    threading.Thread(target=bot.worker, daemon=True).start()
    pruned_at, wait = 0.0, 5
    while True:
        if time.time() - pruned_at > 3600:
            n = msg_log.prune(datetime.now(UTC))
            pruned_at = time.time()
            if n:
                log.info(
                    "message log: %d lines older than %d days deleted", n, LOG_DAYS
                )
        try:
            bot.poll_once()
            ops.HEARTBEAT.touch()
            wait = 5
        except TelegramError as exc:
            log.warning("polling failed: %s; retry in %d s", exc, wait)
            time.sleep(wait)
            wait = min(wait * 2, 300)


if __name__ == "__main__":
    main()
