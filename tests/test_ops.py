"""Tests for the watchdog (backend/ops.py, docs/operations.md) with fake checks: restart once,
alert when still down, no repeat within 6 h, "fixed" on recovery, pause.

Run: .venv/bin/python -m pytest tests/test_ops.py
"""

from datetime import UTC, datetime, timedelta

import pytest

from backend import ops

T0 = datetime(2026, 10, 18, 3, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(ops, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(ops, "PAUSE", tmp_path / "watchdog.pause")
    monkeypatch.setattr(ops, "PAIR", tmp_path / "pair.json")
    return tmp_path


class World:
    """Which pieces are down, what was restarted and sent."""

    def __init__(self, down=(), fixed_by_restart=()):
        self.down, self.fixed_by_restart = set(down), set(fixed_by_restart)
        self.restarts, self.sent = [], []

    def check(self, name, now):
        return ops.Result(
            name, name not in self.down, "down" if name in self.down else "fine"
        )

    def restart(self, name):
        self.restarts.append(name)
        if name in self.fixed_by_restart:
            self.down.discard(name)

    def send(self, text):
        self.sent.append(text)
        return True

    def round(self, now):
        return ops.watchdog(
            now,
            self.check,
            self.restart,
            self.send,
            sleep=lambda s: None,
            clock=lambda: now,
        )


def test_down_piece_is_restarted_once_and_the_fix_is_reported(monkeypatch):
    monkeypatch.setattr(ops, "WAIT", {k: 0 for k in ops.WAIT})
    w = World(down={"llm"}, fixed_by_restart={"llm"})
    state = w.round(T0)
    assert w.restarts == ["llm"] and state["problems"] == {}
    assert len(w.sent) == 1 and w.sent[0].startswith("♻️") and "llm" in w.sent[0]


def test_still_down_alerts_once_then_again_after_6_hours_and_fixed(monkeypatch):
    monkeypatch.setattr(ops, "WAIT", {k: 0 for k in ops.WAIT})
    w = World(down={"router"})
    w.round(T0)
    assert (
        w.restarts == ["router"]
        and len(w.sent) == 1
        and w.sent[0].startswith("⚠️ AP Air: router")
    )
    for minutes in (10, 20, 300):  # no repeat, no new restart within 6 h
        w.round(T0 + timedelta(minutes=minutes))
    assert w.restarts == ["router"] and len(w.sent) == 1
    w.round(T0 + timedelta(hours=6))  # 6 h later: one more restart, one more alert
    assert w.restarts == ["router", "router"] and len(w.sent) == 2
    w.down.clear()
    state = w.round(T0 + timedelta(hours=6, minutes=10))
    assert (
        w.sent[-1].startswith("✅ AP Air: router (8020) works again")
        and state["problems"] == {}
    )


def test_old_station_data_alerts_then_reminds_daily_at_9_ist_and_says_when_back():
    w = World(down={"data"})
    start = T0 + timedelta(hours=2)  # 18 Oct, 10:30 IST: the first alert at once
    w.round(start)
    w.round(start + timedelta(hours=1))
    assert w.restarts == [] and len(w.sent) == 1 and "station data" in w.sent[0]
    assert "nothing to restart" in w.sent[0]
    nine = datetime(2026, 10, 19, 3, 30, tzinfo=UTC)  # 19 Oct, 09:00 IST
    for t in (
        start + timedelta(hours=6),
        start + timedelta(hours=12),
        nine - timedelta(minutes=10),
    ):
        w.round(t)  # no reminder every 6 h, none before 9:00 IST
    assert len(w.sent) == 1
    w.round(nine)
    w.round(nine + timedelta(minutes=10))
    assert len(w.sent) == 2 and w.sent[1].startswith("⚠️ AP Air: station data")
    w.down.clear()
    w.round(nine + timedelta(minutes=20))
    assert w.sent[-1].startswith("✅ AP Air: station data is back")
    assert ops.next_alert("data", datetime(2026, 10, 18, 2, 0, tzinfo=UTC)) == datetime(
        2026, 10, 18, 3, 30, tzinfo=UTC
    )
    assert ops.next_alert("api", T0) == T0 + timedelta(hours=6)


def test_unsent_alert_is_tried_again(monkeypatch):
    monkeypatch.setattr(ops, "WAIT", {k: 0 for k in ops.WAIT})
    w = World(down={"data"})
    w.send = lambda text: False  # no ADMIN_CHAT_ID yet, or Telegram unreachable
    w.round(T0)
    sent = []
    w.send = lambda text: sent.append(text) or True
    w.round(T0 + timedelta(minutes=10))
    assert len(sent) == 1


def test_pause_does_nothing(paths):
    (paths / "watchdog.pause").touch()
    w = World(down={"api", "data"})
    w.round(T0)
    assert w.restarts == [] and w.sent == []


def test_live_loop_last_good_run(tmp_path):
    log = tmp_path / "loop.log"
    log.write_text("=== 2026-10-18 02:20:01 IST run start\n=== 2026-10-18 02:21:07 IST run end: ok\n"
                   "=== 2026-10-18 03:20:01 IST run start\n=== 2026-10-18 03:20:30 IST run end: failed (exit 1)\n")  # fmt: skip
    assert ops.last_good_live_run(log) == datetime(2026, 10, 17, 20, 51, 7, tzinfo=UTC)
    assert ops.last_good_live_run(tmp_path / "missing.log") is None
    assert (
        ops.age_text(timedelta(minutes=30)) == "30 min"
        and ops.age_text(timedelta(days=4)) == "4.0 days"
    )


def test_pair_code_is_private_and_one_time(paths):
    code = ops.pair()
    assert len(code) == 8 and (paths / "pair.json").stat().st_mode & 0o077 == 0
