"""Texts the assistant shares with the website: CPCB categories, CPCB's health-impact
wording and our simple advice, in English and Telugu.

One source of truth: they are read from the website's frontend/src/i18n/strings.ts (keys
cat.*, impact.*, health.s.*, health.e.*, health.disclaimer, health.source), so a correction
there reaches the assistant too.
"""

import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
STRINGS = ROOT / "frontend" / "src" / "i18n" / "strings.ts"
_LINE = re.compile(
    r'^\s*"(?P<key>[^"]+)": \{ en: "(?P<en>(?:[^"\\]|\\.)*)", te: "(?P<te>(?:[^"\\]|\\.)*)"'
)
IST = timezone(timedelta(hours=5, minutes=30))

# CPCB National AQI categories: AQI top and the PM2.5 (24-h, µg/m³) sub-index top.
CATEGORIES = [
    ("Good", 50, 30),
    ("Satisfactory", 100, 60),
    ("Moderate", 200, 90),
    ("Poor", 300, 120),
    ("Very Poor", 400, 250),
    ("Severe", float("inf"), float("inf")),
]
CATEGORY_NAMES = [c[0] for c in CATEGORIES]


@lru_cache(maxsize=1)
def strings(path: Path = STRINGS) -> dict[str, dict[str, str]]:
    """key -> {"en": ..., "te": ...} for every one-line entry of strings.ts."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _LINE.match(line)
        if m:
            unescape = lambda s: s.replace('\\"', '"').replace("\\\\", "\\")
            out[m["key"]] = {"en": unescape(m["en"]), "te": unescape(m["te"])}
    return out


def text(key: str, lang: str = "en") -> str:
    entry = strings()[key]
    return entry.get(lang) or entry["en"]


def category_for_aqi(aqi: float) -> str:
    return next(name for name, top, _ in CATEGORIES if aqi <= top)


def category_for_pm25(pm25: float) -> str:
    return next(name for name, _, top in CATEGORIES if round(pm25) <= top)


def health(category: str, lang: str = "en") -> dict:
    """CPCB's possible health impact, our advice for sensitive groups and for everyone."""
    if category not in CATEGORY_NAMES:
        raise ValueError(f"unknown category {category!r}")
    return {
        "category": category,
        "category_name": text(f"cat.{category}", lang),
        "cpcb_health_impact": text(f"impact.{category}", lang),
        "advice_sensitive_groups": text(f"health.s.{category}", lang),
        "advice_everyone": text(f"health.e.{category}", lang),
        "disclaimer": text("health.disclaimer", lang),
        "source": text("health.source", lang),
    }


def ist(t: datetime | str) -> str:
    """'18 Oct 2026, 08:00 IST' (the assistant copies times as written)."""
    if isinstance(t, str):
        t = datetime.fromisoformat(t.replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(IST).strftime("%-d %b %Y, %H:%M IST")


def is_telugu(text: str, share: float = 0.3) -> bool:
    """True when at least `share` of the letters are Telugu script."""
    letters = [c for c in text if c.isalpha()]
    return (
        bool(letters)
        and sum("\u0c00" <= c <= "\u0c7f" for c in letters) / len(letters) >= share
    )
