"""Operations (docs/operations.md): health checks of every piece, the watchdog, and Telegram
alerts to the developer (ADMIN_CHAT_ID).

    .venv/bin/python -m backend.ops check       print the health report (no restarts, no alerts)
    .venv/bin/python -m backend.ops watchdog    check, restart what is down (once), alert
    .venv/bin/python -m backend.ops needed weather|cams   exit 0 if that backfill still has work
    .venv/bin/python -m backend.ops pair        a one-time code: send "/admin <code>" to the bot

The watchdog runs every 10 minutes from the user crontab (scripts/watchdog.sh):
- a piece that is down (API, website, router, llm, Telegram bot, live loop) is restarted once
  (scripts/start_all.sh --restart <piece>); if it works again the developer gets a short
  "restarted" note, if not an alert;
- satellite data (pipeline.gee --daily) older than SATELLITE_MAX_DAYS, or the Earth Engine
  login expired: an alert, reminded like the station data (daily at 9:00 IST);
- station data older than DATA_MAX_HOURS: an alert (nothing to restart: the feed is CPCB's),
  then one reminder a day at DATA_REMIND_HOUR IST while it stays old, and "✅ station data is
  back" as soon as new data arrives;
- any other problem is not alerted again within REPEAT (and its restart is tried again then);
- when an alerted problem is gone: a short "fixed" message.
- `scripts/stop_all.sh` pauses it (data/logs/watchdog.pause); `scripts/start_all.sh` resumes.

The token and the chat id come from .env and are never printed.
"""

import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

from backend.services.assistant.texts import IST, ist

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "data" / "logs"
STATE = LOGS / "watchdog_state.json"
PAUSE = LOGS / "watchdog.pause"
HEARTBEAT = LOGS / "telegram_heartbeat"  # touched by the bot after every poll
PAIR = LOGS / "telegram_pair.json"
LIVE_LOG = LOGS / "openaq_latest.loop.log"

API = "http://127.0.0.1:8010"
WEB = "http://127.0.0.1:5180"
ROUTER = "http://127.0.0.1:8020"
LLM = "http://127.0.0.1:11435"  # ours; never the system Ollama on 11434

DATA_MAX_HOURS = 6
SATELLITE_MAX_DAYS = 5
SATELLITE_PRODUCTS = ("aod", "no2", "co")  # the ones the map's model uses
GEE_STATUS = LOGS / "gee_status.json"
REMIND_DAILY = (
    "data",
    "satellite",
)  # problems on someone else's side: one reminder a day
LIVE_MAX = timedelta(hours=2, minutes=30)  # the loop runs hourly at minute 20 IST
HEARTBEAT_MAX = timedelta(minutes=5)  # the bot polls at least every ~65 s
REPEAT = timedelta(hours=6)
DATA_REMIND_HOUR = 9  # IST: the daily reminder while the station data stays old
RESTARTABLE = ["api", "web", "router", "llm", "telegram", "live"]
NAMES = {"api": "API (8010)", "web": "website (5180)", "router": "router (8020)", "llm": "llm (Ollama 11435)",
         "telegram": "Telegram bot", "live": "hourly live loop", "data": "station data",
         "satellite": "satellite data"}  # fmt: skip
# Seconds to wait for a restarted piece (the router loads its graph; the live loop does a run).
WAIT = {"api": 60, "web": 40, "router": 300, "llm": 40, "telegram": 120, "live": 420}

log = logging.getLogger("watchdog")


@dataclass
class Result:
    name: str
    ok: bool
    detail: str


def _get(url: str, timeout: float = 8) -> httpx.Response | None:
    try:
        return httpx.get(url, timeout=timeout)
    except httpx.HTTPError:
        return None


def check_http(name: str, url: str) -> Result:
    r = _get(url)
    if r is None:
        return Result(name, False, "not answering")
    return Result(name, r.status_code == 200, f"HTTP {r.status_code}")


def age_text(d: timedelta) -> str:
    h = d.total_seconds() / 3600
    return (
        f"{h * 60:.0f} min"
        if h < 1
        else f"{h:.1f} h"
        if h < 48
        else f"{h / 24:.1f} days"
    )


def check_telegram(now: datetime) -> Result:
    if not HEARTBEAT.exists():
        return Result("telegram", False, "no heartbeat yet")
    age = now - datetime.fromtimestamp(HEARTBEAT.stat().st_mtime, UTC)
    return Result("telegram", age < HEARTBEAT_MAX, f"last poll {age_text(age)} ago")


def last_good_live_run(path: Path = LIVE_LOG) -> datetime | None:
    """Time of the newest '=== <IST time> run end: ok' line of the live loop's log."""
    if not path.exists():
        return None
    with path.open("rb") as f:
        f.seek(max(0, path.stat().st_size - 400_000))
        lines = f.read().decode("utf-8", "replace").splitlines()
    for line in reversed(lines):
        m = re.match(r"=== (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) IST run end: ok", line)
        if m:
            return datetime.fromisoformat(m.group(1) + "+05:30").astimezone(UTC)
    return None


def check_live(now: datetime) -> Result:
    if not tmux_window("live"):
        return Result("live", False, "tmux window 'live' not running")
    t = last_good_live_run()
    if t is None:
        return Result("live", False, "no good run in the log")
    return Result(
        "live", now - t < LIVE_MAX, f"last good run {ist(t)} ({age_text(now - t)} ago)"
    )


def check_satellite(now: datetime) -> Result:
    """The newest satellite day of the map's products (gee_status.json, else the table)."""
    status = {}
    if GEE_STATUS.exists():
        try:
            status = json.loads(GEE_STATUS.read_text())
        except ValueError:
            status = {}
    if status.get("error") == "login_expired":
        return Result(
            "satellite",
            False,
            "the Earth Engine login has expired: renew it (docs/gee.md)",
        )
    newest = status.get("newest") or {}
    if not newest:
        path = ROOT / "data" / "processed" / "satellite.parquet"
        if not path.exists():
            return Result("satellite", False, "no satellite data")
        import pandas as pd

        t = pd.read_parquet(path, columns=["date", "product"])
        newest = {
            p: str(pd.to_datetime(g).max().date())
            for p, g in t.groupby("product")["date"]
        }
    days = [
        datetime.fromisoformat(newest[p]).date()
        for p in SATELLITE_PRODUCTS
        if p in newest
    ]
    if not days:
        return Result("satellite", False, "no satellite data")
    age = (now.astimezone(IST).date() - max(days)).days
    return Result(
        "satellite",
        age <= SATELLITE_MAX_DAYS,
        f"newest day {max(days)} ({age} day{'' if age == 1 else 's'} old)",
    )


def check_data(now: datetime) -> Result:
    r = _get(f"{API}/api/v1/status")
    if r is None or r.status_code != 200:
        return Result("data", True, "unknown (API down)")  # the API alert covers it
    s = r.json()
    age = s.get("latest_data_age_hours")
    if age is None:
        return Result("data", False, "no station data")
    return Result("data", age <= DATA_MAX_HOURS,
                  f"newest reading {ist(s['latest_data_utc'])} ({age_text(timedelta(hours=age))} old)")  # fmt: skip


CHECKS: dict[str, Callable[[datetime], Result]] = {
    "api": lambda now: check_http("api", f"{API}/api/v1/status"),
    "web": lambda now: check_http("web", f"{WEB}/"),
    "router": lambda now: check_http("router", f"{ROUTER}/health"),
    "llm": lambda now: check_http("llm", f"{LLM}/api/version"),
    "telegram": check_telegram,
    "live": check_live,
    "data": check_data,
    "satellite": check_satellite,
}


def check_one(name: str, now: datetime) -> Result:
    return CHECKS[name](now)


def check_all(now: datetime | None = None) -> dict[str, Result]:
    now = now or datetime.now(UTC)
    return {name: check_one(name, now) for name in CHECKS}


def tmux_window(name: str, session: str = "airq") -> bool:
    try:
        out = subprocess.run(["tmux", "list-windows", "-t", session, "-F", "#W"], capture_output=True, text=True,
                             timeout=10, check=False)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False
    return name in out.stdout.split()


# ---------------------------------------------------------------------------- report


def gpu_free() -> str | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=False)  # fmt: skip
        return f"{int(out.stdout.split()[0]) / 1024:.1f} GB free"
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def report(
    now: datetime | None = None, results: dict[str, Result] | None = None
) -> str:
    """The short health report (/status in the bot, `backend.ops check`)."""
    now = now or datetime.now(UTC)
    results = results or check_all(now)
    lines = [f"AP Air status, {ist(now)}"]
    for k, r in results.items():
        lines.append(
            f"{'✅' if r.ok else '⚠️'} {NAMES[k]}: {'ok' if r.ok else 'PROBLEM'} ({r.detail})"
        )
    state = load_state()
    wd = "paused (scripts/stop_all.sh)" if PAUSE.exists() else "active"
    if state.get("last_run"):
        wd += f", last run {ist(state['last_run'])}"
    lines.append(f"Watchdog: {wd}")
    extra = []
    if g := gpu_free():
        extra.append(f"GPU {g}")
    extra.append(f"disk {shutil.disk_usage(ROOT).free / 2**30:.0f} GB free")
    lines.append(" · ".join(extra))
    return "\n".join(lines)


# ---------------------------------------------------------------------------- alerts


def env(key: str) -> str | None:
    value = os.environ.get(key)
    if not value:
        from dotenv import dotenv_values

        value = dotenv_values(ROOT / ".env").get(key)
    return value or None


def send_admin(text: str) -> bool:
    """Telegram message to the developer; False when not configured or not sent."""
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("ADMIN_CHAT_ID")
    if not token or not chat:
        log.warning(
            "alert not sent: TELEGRAM_BOT_TOKEN or ADMIN_CHAT_ID missing in .env"
        )
        return False
    try:
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage",
                       json={"chat_id": int(chat), "text": text}, timeout=30)  # fmt: skip
        ok = r.status_code == 200 and r.json().get("ok")
    except (httpx.HTTPError, ValueError):
        ok = False
    if not ok:
        log.warning("alert not sent: Telegram did not accept it")
    return bool(ok)


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(STATE)


def restart(piece: str) -> None:
    with (LOGS / "start_all.log").open("a") as out:
        subprocess.run([str(ROOT / "scripts" / "start_all.sh"), "--restart", piece], timeout=120,
                       stdout=out, stderr=subprocess.STDOUT, check=False)  # fmt: skip


def watchdog(now: datetime | None = None, check: Callable[[str, datetime], Result] | None = None,
             do_restart: Callable[[str], None] = restart, send: Callable[[str], bool] = send_admin,
             sleep: Callable[[float], None] = time.sleep, clock: Callable[[], datetime] | None = None) -> dict:  # fmt: skip
    """One watchdog round; returns the new state (also saved)."""
    clock = clock or (lambda: datetime.now(UTC))
    now = now or clock()
    state = load_state()
    if PAUSE.exists():
        log.info("paused (%s exists): nothing checked", PAUSE.name)
        return state
    check = check or check_one
    problems: dict = state.get("problems", {})
    results = {name: check(name, now) for name in CHECKS}

    for name, r in results.items():
        p = problems.get(name)
        if r.ok:
            if p:
                if p.get("alerted_at"):
                    down = now - datetime.fromisoformat(p["since"])
                    if name in REMIND_DAILY:
                        send(f"✅ AP Air: {NAMES[name]} is back: {r.detail}.")
                    else:
                        send(
                            f"✅ AP Air: {NAMES[name]} works again (problem for {age_text(down)}). {r.detail}"
                        )
                log.info("%s ok again", name)
                problems.pop(name)
            continue
        if p is None:
            p = problems[name] = {"since": now.isoformat(), "detail": r.detail}
        p["detail"] = r.detail
        due = not p.get("alerted_at") or now >= next_alert(
            name, datetime.fromisoformat(p["alerted_at"])
        )
        if name in RESTARTABLE and (
            not p.get("restarted_at") or (p.get("alerted_at") and due)
        ):
            log.info("%s down (%s): restarting", name, r.detail)
            do_restart(name)
            p["restarted_at"] = now.isoformat()
            r = wait_for(name, check, clock, sleep)
            if r.ok:
                log.info("%s works again after the restart", name)
                send(
                    f"♻️ AP Air: {NAMES[name]} was down ({p['detail']}); restarted it, works again."
                )
                problems.pop(name)
                continue
            p["detail"] = r.detail
        if due:
            what = (
                "restarted once, still down"
                if name in RESTARTABLE
                else "check the feed"
            )
            if name == "data":
                what = "the station feed is not delivering (nothing to restart on our side)"
            if name == "satellite":
                what = "check data/logs/gee.log (pipeline.gee --daily runs in the live loop)"
            sent = send(
                f"⚠️ AP Air: {NAMES[name]}: {r.detail}. {what[0].upper() + what[1:]}. Since {ist(p['since'])}."
            )
            if sent:
                p["alerted_at"] = now.isoformat()
            log.warning(
                "%s: %s (alert %s)", name, r.detail, "sent" if sent else "NOT sent"
            )
        else:
            log.info("%s: %s (alerted %s, not repeated before %s)", name, r.detail, ist(p["alerted_at"]),
                     ist(next_alert(name, datetime.fromisoformat(p["alerted_at"]))))  # fmt: skip
    state = {"problems": problems, "last_run": now.isoformat()}
    save_state(state)
    return state


def next_alert(name: str, alerted: datetime) -> datetime:
    """When an unsolved problem is alerted again: old station data the next DATA_REMIND_HOUR IST
    after the last alert, everything else REPEAT later."""
    if name not in REMIND_DAILY:
        return alerted + REPEAT
    local = alerted.astimezone(IST)
    remind = local.replace(hour=DATA_REMIND_HOUR, minute=0, second=0, microsecond=0)
    if remind <= local:
        remind += timedelta(days=1)
    return remind.astimezone(UTC)


def wait_for(name: str, check, clock, sleep) -> Result:
    deadline = time.monotonic() + WAIT[name]
    while True:
        r = check(name, clock())
        if r.ok or time.monotonic() >= deadline:
            return r
        sleep(10)


# ---------------------------------------------------------------------------- backfills, pairing


def needed(job: str) -> bool:
    """True while a history backfill still has chunks to fetch (start_all starts it only then)."""
    if job == "weather":
        from pipeline import openmeteo_weather as w

        last = datetime.now(UTC).date() - timedelta(days=w.ERA5_DELAY_DAYS)
        return any(
            not w.is_done(c, False)
            for s in ("stations", "grid")
            for c in w.chunks(s, w.SETS[s](), last)
        )
    if job == "cams":
        from pipeline import cams

        # The current year is refreshed by the hourly loop's forecast; past years must be complete.
        last = datetime.now(UTC).date() - timedelta(days=1)
        return any(not cams.is_done(c) and c["year"] < last.year
                   for c in cams.chunks("cams", cams.station_locations(), last))  # fmt: skip
    raise ValueError(job)


def pair(minutes: int = 30) -> str:
    """A one-time code; the bot saves the chat id of whoever sends "/admin <code>" as ADMIN_CHAT_ID."""
    code = secrets.token_hex(4)
    PAIR.parent.mkdir(parents=True, exist_ok=True)
    PAIR.write_text(
        json.dumps(
            {
                "code": code,
                "expires": (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat(),
            }
        )
    )
    PAIR.chmod(0o600)
    return code


def main(argv: list[str] | None = None) -> None:
    args = argv if argv is not None else sys.argv[1:]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    logging.getLogger("httpx").setLevel(
        logging.WARNING
    )  # httpx would log URLs, which hold the token
    cmd = args[0] if args else "check"
    if cmd == "check":
        print(report())
    elif cmd == "watchdog":
        watchdog()
    elif cmd == "needed":
        sys.exit(0 if needed(args[1]) else 1)
    elif cmd == "pair":
        print(f"Send this to the bot within 30 minutes:  /admin {pair()}")
    else:
        sys.exit(f"unknown command {cmd!r}: check, watchdog, needed <job>, pair")


if __name__ == "__main__":
    main()
