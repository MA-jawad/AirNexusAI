"""Rate-limit-aware OpenAQ v3 HTTP client, shared by all OpenAQ jobs.

OpenAQ limits: 60 requests/minute and 2,000/hour; repeated 429s can get a key banned.
So we never rely on 429 as the signal. Instead we wait BEFORE hitting the limit:

* per-minute: every response carries x-ratelimit-remaining and x-ratelimit-reset
  (seconds until the window resets). When remaining <= MIN_REMAINING we sleep until reset.
* per-hour: the headers only describe the minute window, so we count our own requests in a
  rolling hour and pause when we reach HOURLY_BUDGET (kept below the real 2,000).
* a 429 that still gets through is treated as a warning: wait out the reset, retry once,
  and give up (raise) on a second consecutive 429 instead of hammering the API.
"""

import os
import time
from collections import deque
from collections.abc import Callable
from typing import Self

import httpx

BASE_URL = "https://api.openaq.org/v3"
MIN_REMAINING = 2  # keep this many requests spare in the minute window
HOURLY_BUDGET = 1900  # real limit is 2,000/hour
DEFAULT_RESET_S = 60.0  # used if the reset header is missing
MAX_RETRIES = 5


class RateLimitError(RuntimeError):
    pass


class OpenAQClient:
    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._client = httpx.Client(
            base_url=BASE_URL,
            headers={"X-API-Key": api_key},
            timeout=30,
            transport=transport,
        )
        self._sleep = sleep
        self._clock = clock
        self._remaining: int | None = None  # from the last response
        self._reset_at: float = 0.0  # clock time when the minute window resets
        self._hour: deque[float] = deque()  # request times in the last hour

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- waiting before we hit a limit -------------------------------------------------
    def _wait_for_budget(self) -> None:
        now = self._clock()
        while self._hour and now - self._hour[0] >= 3600:
            self._hour.popleft()
        if len(self._hour) >= HOURLY_BUDGET:
            wait = 3600 - (now - self._hour[0]) + 1
            print(f"  hourly budget ({HOURLY_BUDGET}) used; pausing {wait:.0f}s")
            self._sleep(wait)
            now = self._clock()
        if (
            self._remaining is not None
            and self._remaining <= MIN_REMAINING
            and now < self._reset_at
        ):
            wait = self._reset_at - now + 1
            print(f"  {self._remaining} requests left this minute; waiting {wait:.0f}s")
            self._sleep(wait)
            self._remaining = None

    def _record(self, resp: httpx.Response) -> None:
        now = self._clock()
        self._hour.append(now)
        h = resp.headers
        try:
            self._remaining = int(h["x-ratelimit-remaining"])
        except (KeyError, ValueError):
            self._remaining = None
        try:
            reset = float(h["x-ratelimit-reset"])
        except (KeyError, ValueError):
            reset = DEFAULT_RESET_S
        self._reset_at = now + reset

    # --- public ------------------------------------------------------------------------
    def get(self, path: str, params: dict | None = None) -> dict:
        """GET BASE_URL + path and return the JSON body."""
        got_429 = False
        for attempt in range(1, MAX_RETRIES + 1):
            self._wait_for_budget()
            try:
                resp = self._client.get(path, params=params)
            except httpx.TransportError as exc:
                wait = 2**attempt
                print(
                    f"  network error ({exc!r}); retry {attempt}/{MAX_RETRIES} in {wait}s"
                )
                self._sleep(wait)
                continue
            self._record(resp)
            if resp.status_code == 429:
                if got_429:
                    raise RateLimitError(
                        "Second consecutive 429; stopping to protect the key"
                    )
                got_429 = True
                wait = max(self._reset_at - self._clock(), 1) + 1
                print(
                    f"  HTTP 429 despite throttling; waiting {wait:.0f}s then retrying once"
                )
                self._sleep(wait)
                self._remaining = None
                continue
            got_429 = False
            if resp.status_code >= 500:
                wait = 2**attempt
                print(
                    f"  HTTP {resp.status_code}; retry {attempt}/{MAX_RETRIES} in {wait}s"
                )
                self._sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json()
        raise RuntimeError(f"OpenAQ GET {path} failed after {MAX_RETRIES} attempts")


def client_from_env() -> OpenAQClient:
    key = os.environ.get("OPENAQ_API_KEY", "")
    if not key or key.startswith("your-"):
        raise SystemExit(
            "OPENAQ_API_KEY is missing: copy .env.example to .env and set it."
        )
    return OpenAQClient(key)
