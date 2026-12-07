# News & Updates page (17 Oct 2026)

The **News & Updates** tab (`/news`) lists two kinds of items, newest first, with filters by
type (All / Updates / News) and by AP district, and a small map with a numbered pin for each
item that has a place.

**News is only listed.** It never feeds routing, the forecasts or any other model.

## Updates: from our own data (`backend/services/news.py`)

Computed on each request; nothing is stored.

| Update | When |
|---|---|
| Live feed | Always one line. When the newest reading is over 3 h old: "Live station data paused", the age, and that the map and Home page show the CAMS model estimate (not a measurement) |
| AQI | A station's AQI rose above 200 (CPCB "Poor" or worse) in the newest 7 days of data: one item per episode, not per hour |
| Station | A station that started reporting in the last 30 days, or went silent (no reading for 24 h while others report) in the last 7 days |
| Fires | A day with at least 100 NASA FIRMS detections inside AP in the last 14 days, pinned at the fires' median position |
| Forecast | A station's PM2.5 forecast above 90 µg/m³ ("Poor") for an hour still ahead |

**District of an update:** the district of the nearest named AP place within 30 km.

## News (`pipeline/news.py`, hourly in the live loop)

**Sources and their terms** (checked 17 Oct 2026):

| Source | Terms | Used |
|---|---|---|
| The Hindu, Andhra Pradesh section RSS | The publisher's own feed (© THG Publishing). robots.txt allows the feeds (it lists them as sitemaps). We show the headline with a link back | Yes |
| The Hans India, Andhra Pradesh RSS | Publisher's feed; robots.txt allows it | Yes |
| Sakshi RSS (Telugu) | Publisher's feed; robots.txt allows it | Yes |
| GDELT DOC 2.0 API: an English query, and Telugu-language sources | Free for any use, including commercial, if GDELT is cited and linked (done under the list). Asks for at most 1 request every 5 s | Yes, at most 2 requests an hour, 10 s apart |
| Google News RSS | The feed itself says it is "solely for … a personal feed reader for personal, non-commercial use. Any other use … is expressly prohibited", and news.google.com/robots.txt disallows `/rss` | **No** |

**GDELT on 17 Oct:** it answered HTTP 429 ("limit requests to one every 5 seconds") even to a
single request after a long pause. The lab network probably shares its public address with
other GDELT users. The pipeline skips GDELT when refused and tries again next hour.

**Processing:**
1. **Raw answers** saved with their fetch time: `data/raw/news/<source>/<UTC stamp>.xml|json`.
2. **Parsing:** with `defusedxml`, since feeds are untrusted. Hostile XML (entity bombs) is
   refused.
3. **Relevance:** the headline must contain an air-pollution term. English, as whole words
   ("fair" is not "air"): air pollution, air quality, AQI, PM2.5/PM10, smog, haze, emission,
   pollution, fumes, gas leak, stubble/crop/waste burning, forest fire, fly ash, PCB.
   Telugu: కాలుష్య, వాయు కాలుష్యం, గాలి నాణ్యత, పొగమంచు, పొగ, దుమ్ము, ఉద్గార, విషవాయు,
   గ్యాస్ లీక్.
4. **AP only:**
   - the headline names an AP place or district, or says "Andhra" / "ఆంధ్ర";
   - or it comes from an AP-only feed (The Hindu AP, Hans India AP).
5. **Place:** matched against `data/processed/news_places.parquet`, from
   `pipeline/gazetteer.py`:
   - OSM cities, towns and suburbs inside AP (English and Telugu names), plus the 27
     districts;
   - aliases for common spellings (Vizag, Rajahmundry, Tirupathi, Cuddapah, Bezawada …);
   - the most specific match wins (a town over its district).
6. **De-duplication:** the same headline (lowercased, punctuation removed) or the same link
   counts once; the earliest is kept.
7. **Stored:** `data/processed/news.parquet` with the headline, source, link, time, language,
   place, district and matched terms. **Never the article text.** The page shows the
   headline (linking to the publisher), source and time, for the last 60 days.

**Politeness:**
- one run per hour at most (`MIN_GAP` 55 min);
- 3 feed requests and at most 2 GDELT requests per run;
- a clear User-Agent.

**First run, 17 Oct:** 130 feed headlines, none about air pollution in AP, so the news list
starts empty and fills as stories appear. The filter correctly passed over "free, fair …
polls".

## API and page

- `GET /api/v1/news?type=news|update&district=<name>`: the items and the district list.
- Page: `frontend/src/pages/NewsPage.tsx`. On phones the logo is now the Home link, so all
  seven tabs fit in one row.

## Run

```bash
.venv/bin/python -m pipeline.gazetteer     # once: AP places and districts from OSM (20 s)
.venv/bin/python -m pipeline.news --force  # fetch now (the live loop runs it hourly)
```

**Tests:** `tests/test_news.py`. Parsing, the entity-bomb refusal, English/Telugu relevance,
place matching, de-duplication, the updates and the API.
