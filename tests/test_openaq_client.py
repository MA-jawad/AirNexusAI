"""Offline tests for the rate-limit logic (no network). Run: .venv/bin/python -m tests.test_openaq_client"""

import httpx

from pipeline.openaq_client import HOURLY_BUDGET, OpenAQClient, RateLimitError


class FakeTime:
    def __init__(self):
        self.t = 1000.0
        self.sleeps: list[float] = []

    def clock(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def make(handler):
    ft = FakeTime()
    c = OpenAQClient(
        "k", transport=httpx.MockTransport(handler), sleep=ft.sleep, clock=ft.clock
    )
    return c, ft


def hdr(remaining, reset=30):
    return {"x-ratelimit-remaining": str(remaining), "x-ratelimit-reset": str(reset)}


def test_waits_before_limit():
    calls = []

    def handler(req):
        calls.append(1)
        # first response says only 1 request left in this minute
        return httpx.Response(
            200, json={"n": len(calls)}, headers=hdr(1 if len(calls) == 1 else 50)
        )

    c, ft = make(handler)
    c.get("/x")
    assert ft.sleeps == []
    c.get("/x")  # must wait for reset (30s + 1) BEFORE sending
    assert len(ft.sleeps) == 1 and 30 <= ft.sleeps[0] <= 32, ft.sleeps
    assert len(calls) == 2


def test_no_wait_when_plenty_left():
    c, ft = make(lambda r: httpx.Response(200, json={}, headers=hdr(50)))
    for _ in range(5):
        c.get("/x")
    assert ft.sleeps == []


def test_single_429_retries_once():
    seq = iter([429, 200])
    c, ft = make(
        lambda r: httpx.Response(next(seq), json={"ok": 1}, headers=hdr(0, 20))
    )
    assert c.get("/x") == {"ok": 1}
    assert len(ft.sleeps) == 1 and ft.sleeps[0] >= 20


def test_second_429_raises():
    c, _ = make(lambda r: httpx.Response(429, json={}, headers=hdr(0, 5)))
    try:
        c.get("/x")
    except RateLimitError:
        pass
    else:
        raise AssertionError("expected RateLimitError")


def test_hourly_budget_pause():
    c, ft = make(lambda r: httpx.Response(200, json={}, headers=hdr(50)))
    for _ in range(HOURLY_BUDGET):
        c.get("/x")
        ft.t += 1  # 1 s per request
    assert ft.sleeps == []
    c.get("/x")  # budget reached: must pause until the oldest request is >1 h old
    assert len(ft.sleeps) == 1 and ft.sleeps[0] > 1000, ft.sleeps


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
