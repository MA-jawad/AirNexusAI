"""API settings. Every value can be overridden by an environment variable (AIRQ_...)."""

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HOST = "127.0.0.1"  # the API is only reachable from this PC (Vite proxies /api to it)
PORT = 8010


@dataclass(frozen=True)
class Settings:
    data_dir: Path = ROOT / "data" / "processed"
    repository: str = "parquet"  # later: "postgis"
    # A station is "stale" when its newest reading is this much older than the newest reading
    # of any station (not the clock: during a feed outage the banner says so instead). The
    # same limit decides whether its newest AQI still counts as current (services/air_quality.py).
    stale_after_hours: int = 24
    # status.feed_delayed when the newest reading is older than this (wall clock).
    feed_delayed_after_hours: int = 3
    max_days: int = 31  # longest time range one request may ask for
    notice: str | None = None  # optional extra text for the banner
    graphhopper_url: str = "http://127.0.0.1:8020"  # routing server (scripts/router.sh)
    photon_url: str = "https://photon.komoot.io"  # address search (services/geocode.py)
    # "Ask AP Air" (docs/assistant.md): "ollama" (our own server, scripts/llm.sh), "anthropic"
    # (Claude API, key ANTHROPIC_API_KEY in .env; off unless chosen) or "off".
    assistant_provider: str = "ollama"
    assistant_model: str = "qwen3:8b"
    # Questions without data intent (general, health, small talk) go to this model when set
    # (docs/assistant.md, 27 Oct 2026); empty: the one model answers everything.
    assistant_model_general: str = ""
    ollama_url: str = (
        "http://127.0.0.1:11435"  # never 11434: the system Ollama is not ours
    )
    anthropic_model: str = "claude-haiku-5-5"
    # The website's public address (e.g. https://air.example.org). Unset while the site is
    # not public: the Telegram bot then sends no links to our map, only Google Maps links.
    public_url: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        return cls(
            data_dir=Path(env.get("AIRQ_DATA_DIR", cls.data_dir)),
            repository=env.get("AIRQ_REPOSITORY", cls.repository),
            stale_after_hours=int(
                env.get("AIRQ_STALE_AFTER_HOURS", cls.stale_after_hours)
            ),
            feed_delayed_after_hours=int(
                env.get("AIRQ_FEED_DELAYED_AFTER_HOURS", cls.feed_delayed_after_hours)
            ),
            notice=env.get("AIRQ_NOTICE") or None,
            graphhopper_url=env.get("AIRQ_GRAPHHOPPER_URL", cls.graphhopper_url),
            photon_url=env.get("AIRQ_PHOTON_URL", cls.photon_url),
            assistant_provider=env.get(
                "AIRQ_ASSISTANT_PROVIDER", cls.assistant_provider
            ),
            assistant_model=env.get("AIRQ_ASSISTANT_MODEL", cls.assistant_model),
            assistant_model_general=env.get(
                "AIRQ_ASSISTANT_MODEL_GENERAL", cls.assistant_model_general
            ),
            ollama_url=env.get("AIRQ_OLLAMA_URL", cls.ollama_url),
            anthropic_model=env.get("AIRQ_ANTHROPIC_MODEL", cls.anthropic_model),
            public_url=public_url(env.get("AIRQ_PUBLIC_URL") or env.get("PUBLIC_URL")),
        )


def public_url(value: str | None) -> str | None:
    """The public site address, or None when unset or local (127.0.0.1/localhost links are
    useless on someone's phone)."""
    if not value or not value.strip():
        return None
    from urllib.parse import urlparse

    url = value.strip().rstrip("/")
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    if u.hostname in ("localhost", "0.0.0.0", "::1") or u.hostname.startswith("127."):
        return None
    return url
