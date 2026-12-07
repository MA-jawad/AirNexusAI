"""Air-pollution news about Andhra Pradesh: headlines only, matched to AP places.

Sources (terms checked 17 Oct 2026, docs/news.md):
- The Hindu, Andhra Pradesh section RSS; The Hans India, Andhra Pradesh RSS; Sakshi (Telugu)
  RSS: publishers' own feeds, meant for showing headlines that link back. robots.txt allows
  them. We keep and show only the headline, source, time and link: never article text.
- GDELT DOC 2.0 API (free for any use with a citation and link to gdeltproject.org): an
  English query and one for Telugu-language sources. GDELT asks for at most one request
  every 5 s; we send at most GDELT_PER_RUN a run, GDELT_GAP apart, and skip on HTTP 429.
- Not used: Google News RSS. Its feed says "solely for ... a personal feed reader for
  personal, non-commercial use. Any other use ... is expressly prohibited", and
  news.google.com/robots.txt disallows /rss.

Steps: raw answer saved (data/raw/news/<source>/<UTC stamp>.<xml|json>) -> items -> relevance
filter (an air-pollution term in English or Telugu) -> AP filter (an AP place or district in
the headline, or an AP-only feed) -> place match (data/processed/news_places.parquet, from
pipeline.gazetteer) -> de-duplication (same normalised headline or same link) -> merged into
data/processed/news.parquet.

News never feeds routing or any model: the website only lists it.

Run from the project root (the hourly loop runs it; at most every MIN_GAP):
    .venv/bin/python -m pipeline.news [--force]
"""

import argparse
import hashlib
import json
import logging
import re
import sys
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
import pandas as pd
from defusedxml import ElementTree

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "news"
OUT = ROOT / "data" / "processed" / "news.parquet"
PLACES = ROOT / "data" / "processed" / "news_places.parquet"
STAMP = RAW / "last_fetch.txt"
USER_AGENT = (
    "ap-air-quality/0.2 (open-source student project: AP air quality map; headlines only)"
)
MIN_GAP = timedelta(minutes=55)
GDELT = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_GAP = 10  # seconds between GDELT requests (it asks for >= 5)
FEEDS = {  # source name -> (url, AP-only feed?)
    "The Hindu": (
        "https://www.thehindu.com/news/national/andhra-pradesh/feeder/default.rss",
        True,
    ),
    "The Hans India": ("https://www.thehansindia.com/andhra-pradesh/feed", True),
    "Sakshi": ("https://www.sakshi.com/rss.xml", False),
}
GDELT_QUERIES = {
    "GDELT (English)": '("air pollution" OR "air quality" OR smog OR AQI) "Andhra Pradesh"',
    "GDELT (Telugu sources)": '(pollution OR smog OR "air quality") sourcelang:telugu',
}
TERMS_EN = [
    "air pollution", "air quality", "aqi", "pm2.5", "pm 2.5", "pm10", "smog", "haze",
    "dust pollution", "emission", "polluted", "pollution", "toxic fumes", "fumes", "gas leak",
    "stubble burning", "crop burning", "waste burning", "garbage burning", "forest fire",
    "factory smoke", "fly ash", "pcb",
]  # fmt: skip
TERMS_TE = [
    "కాలుష్య",
    "వాయు కాలుష్యం",
    "గాలి నాణ్యత",
    "పొగమంచు",
    "పొగ",
    "దుమ్ము",
    "ఉద్గార",
    "విషవాయు",
    "గ్యాస్ లీక్",
]
# Spellings in the news that OSM names differently.
ALIASES = {
    "vizag": "Visakhapatnam", "visakhapatnam": "Visakhapatnam", "rajahmundry": "Rajamahendravaram",
    "tirupathi": "Tirupati", "kadapa": "Kadapa", "cuddapah": "Kadapa", "nellore": "Nellore",
    "bezawada": "Vijayawada", "anantapur": "Anantapuramu", "ananthapur": "Anantapuramu",
    "amaravati": "Amaravati", "ongole": "Ongole", "machilipatnam": "Machilipatnam",
}  # fmt: skip
RANK = {"city": 0, "town": 1, "suburb": 2, "district": 3}  # most specific first
COLUMNS = ["id", "title", "source", "link", "published_utc", "lang", "place", "district",
           "lat", "lon", "terms", "fetched_utc"]  # fmt: skip

log = logging.getLogger("news")


def save_raw(source: str, text: str, ext: str) -> Path:
    d = RAW / re.sub(r"[^a-z0-9]+", "_", source.lower()).strip("_")
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}.{ext}"
    f.write_text(text)
    return f


def parse_rss(text: str, source: str) -> list[dict]:
    root = ElementTree.fromstring(text.encode())
    items = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        when = it.findtext("pubDate")
        try:
            t = parsedate_to_datetime(when).astimezone(UTC) if when else None
        except (TypeError, ValueError):
            t = None
        if title and link:
            items.append(
                {"title": title, "link": link, "source": source, "published_utc": t}
            )
    return items


def parse_gdelt(body: dict, source: str) -> list[dict]:
    items = []
    for a in body.get("articles", []):
        try:
            t = datetime.strptime(a.get("seendate", ""), "%Y%m%dT%H%M%SZ").replace(
                tzinfo=UTC
            )
        except ValueError:
            t = None
        if a.get("title") and a.get("url"):
            items.append({"title": a["title"].strip(), "link": a["url"], "published_utc": t,
                          "source": f"{a.get('domain', '')} (via GDELT)" if a.get("domain") else source})  # fmt: skip
    return items


def relevant_terms(title: str) -> list[str]:
    low = title.lower()
    found = [
        t for t in TERMS_EN if re.search(rf"(?<![a-z]){re.escape(t)}(?![a-z])", low)
    ]
    found += [t for t in TERMS_TE if t in title]
    return found


class PlaceMatcher:
    """Finds AP places (English or Telugu names, aliases) in a headline; the most specific
    match wins (a town over its district)."""

    def __init__(self, places: pd.DataFrame):
        self.places = places
        self.by_name: dict[str, list[int]] = {}
        for i, r in places.iterrows():
            for n in (r["name"], r["name_te"]):
                if n and len(n) >= 4:
                    self.by_name.setdefault(n.lower(), []).append(i)

    def match(self, title: str) -> dict | None:
        low = title.lower()
        hits = []
        for alias, name in ALIASES.items():
            if re.search(rf"(?<![a-z]){alias}(?![a-z])", low):
                hits += self.by_name.get(name.lower(), [])
        for name, idx in self.by_name.items():
            ascii_name = name.isascii()
            pattern = (
                rf"(?<![a-z]){re.escape(name)}(?![a-z])"
                if ascii_name
                else re.escape(name)
            )
            if re.search(pattern, low if ascii_name else title):
                hits += idx
        if not hits:
            return None
        r = self.places.loc[
            min(set(hits), key=lambda i: RANK[self.places.at[i, "kind"]])
        ]
        return {
            "place": r["name"],
            "district": r["district"],
            "lat": float(r["lat"]),
            "lon": float(r["lon"]),
        }


def norm(title: str) -> str:
    return re.sub(r"\W+", " ", title.lower()).strip()


def select(
    items: list[dict], ap_only: bool, matcher: PlaceMatcher, now: datetime
) -> list[dict]:
    """Relevant AP items with their place (if any)."""
    out = []
    for it in items:
        terms = relevant_terms(it["title"])
        if not terms:
            continue
        place = matcher.match(it["title"])
        mentions_ap = "andhra" in it["title"].lower() or "ఆంధ్ర" in it["title"]
        if place is None and not (ap_only or mentions_ap):
            continue
        out.append({
            **it, **(place or {"place": None, "district": None, "lat": None, "lon": None}),
            "id": hashlib.sha1(norm(it["title"]).encode()).hexdigest()[:16],
            "lang": "te" if re.search("[ఀ-౿]", it["title"]) else "en",
            "terms": ", ".join(terms), "fetched_utc": now,
            "published_utc": it["published_utc"] or now,
        })  # fmt: skip
    return out


def merge(new: list[dict], out: Path = OUT) -> pd.DataFrame:
    """Add to the table; one row per headline (normalised) and per link, the earliest kept."""
    old = pd.read_parquet(out) if out.exists() else pd.DataFrame(columns=COLUMNS)
    df = pd.concat([old, pd.DataFrame(new, columns=COLUMNS)], ignore_index=True)
    df["published_utc"] = pd.to_datetime(df["published_utc"], utc=True)
    df["fetched_utc"] = pd.to_datetime(df["fetched_utc"], utc=True)
    df = df.sort_values("published_utc").drop_duplicates("id").drop_duplicates("link")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    df.to_parquet(tmp, index=False)
    tmp.replace(out)
    return df


def summary(status: dict[str, tuple[int, int] | str]) -> str:
    """One line for the log: each feed's headline count and relevant count, or why it failed."""
    parts = [
        f"{src}: FAILED ({st})" if isinstance(st, str) else f"{src}: {st[0]} headlines, {st[1]} relevant"
        for src, st in status.items()
    ]  # fmt: skip
    failed = sum(isinstance(st, str) for st in status.values())
    return f"feeds ok {len(status) - failed}/{len(status)}; " + "; ".join(parts)


def fetch(
    client: httpx.Client, matcher: PlaceMatcher
) -> tuple[list[dict], dict[str, tuple[int, int] | str]]:
    """Relevant items, and per source (headlines fetched, relevant) or the failure reason."""
    now = datetime.now(UTC)
    found = []
    status: dict[str, tuple[int, int] | str] = {}
    for source, (url, ap_only) in FEEDS.items():
        try:
            r = client.get(url)
            r.raise_for_status()
        except httpx.HTTPError as exc:
            log.warning("%s: feed failed: %s", source, exc)
            status[source] = str(exc)[:80]
            continue
        save_raw(source, r.text, "xml")
        try:
            items = parse_rss(r.text, source)
        except ElementTree.ParseError as exc:
            log.warning("%s: feed failed: not valid RSS (%s)", source, exc)
            status[source] = "not valid RSS"
            continue
        kept = select(items, ap_only, matcher, now)
        log.info("%s: fetched %d headlines, %d relevant", source, len(items), len(kept))
        status[source] = (len(items), len(kept))
        found += kept
    for k, (source, query) in enumerate(GDELT_QUERIES.items()):
        if k:
            time.sleep(GDELT_GAP)
        params = {"query": query, "mode": "artlist", "format": "json", "maxrecords": 75,
                  "timespan": "3d", "sort": "datedesc"}  # fmt: skip
        try:
            r = client.get(GDELT, params=params)
        except httpx.HTTPError as exc:
            log.warning("%s: feed failed: %s", source, exc)
            status[source] = str(exc)[:80]
            continue
        save_raw(
            source,
            json.dumps({"params": params, "status": r.status_code, "text": r.text}),
            "json",
        )
        if r.status_code != 200:
            log.warning(
                "%s: feed failed: HTTP %d (%s); next run",
                source,
                r.status_code,
                r.text[:80],
            )
            status[source] = f"HTTP {r.status_code}"
            continue
        try:
            items = parse_gdelt(r.json(), source)
        except ValueError:
            log.warning("%s: feed failed: no JSON (%s)", source, r.text[:80])
            status[source] = "no JSON"
            continue
        kept = select(items, False, matcher, now)
        log.info("%s: fetched %d headlines, %d relevant", source, len(items), len(kept))
        status[source] = (len(items), len(kept))
        found += kept
    return found, status


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--force", action="store_true", help="fetch even if fetched < 55 min ago"
    )
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if STAMP.exists() and not args.force:
        last = datetime.fromisoformat(STAMP.read_text().strip())
        if datetime.now(UTC) - last < MIN_GAP:
            log.info(
                "news fetched %s ago: nothing to do",
                str(datetime.now(UTC) - last).split(".")[0],
            )
            return
    if not PLACES.exists():
        raise SystemExit("no place names: run pipeline.gazetteer first")
    matcher = PlaceMatcher(pd.read_parquet(PLACES))
    with httpx.Client(
        headers={"User-Agent": USER_AGENT}, timeout=40, follow_redirects=True
    ) as client:
        found, status = fetch(client, matcher)
    df = merge(found)
    RAW.mkdir(parents=True, exist_ok=True)
    STAMP.write_text(datetime.now(UTC).isoformat())
    log.info(
        "news run: %s; %d relevant new this run; table: %d headlines",
        summary(status),
        len(found),
        len(df),
    )


if __name__ == "__main__":
    sys.exit(main())
