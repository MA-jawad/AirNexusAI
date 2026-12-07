# Live station feed: diagnosis (8 Nov 2026) and fallback options

Task 14. Written before any change to code. Nothing here is implemented until the source is approved.

## 1. Diagnosis (checked 8 Nov 2026, 01:20-02:30 IST)

**The feed is not down now.** It works again since 27 Oct. Two things are broken, and only one of them is
on our side.

| Check | Result |
|---|---|
| Hourly loop (`airq:live`, `data/logs/openaq_latest*.log`) | Runs every hour, "run ok"; 220-360 new readings per run since 6 Nov |
| OpenAQ key | Authenticates (HTTP 200 on `/locations/{id}/latest`) |
| OpenAQ, last 48 h, 15 AP stations | Same reading count in OpenAQ and in our table for every station; newest 7 Nov 18:00 UTC (23:30 IST), ~2-3 h behind real time, as usual |
| App status (computed in-process, port 8010 not touched) | 15 stations active, 5 stale, data 2.8 h old, no "feed delayed" notice |

**What broke, by cause:**

1. **Upstream: CPCB data missing in OpenAQ for all of India, 23 Oct 22:00 - 27 Oct 07:00 IST (82 h).**
   - OpenAQ has no AP reading in that window for any of our 15 stations, today, after the fact.
   - Hyderabad Zoo Park (TSPCB, a CPCB feed) has data on 22-23 and 28-29 Oct and none on 24-26 Oct, so the
     gap is not limited to AP.
   - Whether CPCB or OpenAQ's import lost it cannot be told without a second live copy of CPCB data, and
     data.gov.in is down (below). The CPCB CCR portal (manual) can answer this: if it has 24-26 Oct, the hole
     is OpenAQ's.
   - Before this: from 7 to 27 Oct OpenAQ delivered AP data in multi-day batches (10, 13, 14, 18, 24 Oct),
     not hourly. Since 27 Oct it is hourly again.
   - A second, smaller hole: 3 Nov 13:00 - 4 Nov 07:00 IST (19 h), also absent in OpenAQ.
2. **Our side (in effect): Kurnool, Srikakulam and Kakinada have had no live data since 6 Oct.**
   - OpenAQ answers HTTP 500 for every sensor of these three locations (`/sensors/{id}`, `/measurements`,
     `/hours`; any time window), as noted on 16 Oct in `docs/data_pipeline.md`.
   - `/locations/{id}/latest` works for all three (12 sensors each, newest 7 Nov 18:00 UTC). Our loop
     already calls it every hour but throws the values away and asks `/measurements`, which fails.
   - So these stations could have had their newest reading every hour. That is the part we can fix.
   - On top of this, there were no loop runs on 5 Nov (the readings were caught up on 6 Nov), so nothing
     was lost.

## 2. Missing hours and what the app served

Window: 23 Oct 00:00 IST - 7 Nov 23:00 IST (384 hours), PM2.5, valid hours
(`data/processed/live_hourly.parquet`).

| | Hours |
|---|---|
| Hours with no AP station at all | 102 (82 h on 23-27 Oct, 19 h on 3-4 Nov, 1 h still open) |
| Station-hours expected (18 working stations) | 6,912 |
| Station-hours held | 3,442 |
| Missing | 3,470 (50 %) |
| ... of which the three HTTP-500 stations | 1,152 (all their hours) |
| ... of which the network-wide holes | ~1,530 (15 stations x 102 h) |
| ... the rest | single stations down or hours that failed the checks |

What the app showed:

- **During the holes:** the newest station readings, marked stale after 24 h per station.
  - The CAMS model estimate, labelled "Model estimate (CAMS), not a measurement", whenever the feed was more
    than 3 h old. CAMS was fetched normally throughout.
  - News & Updates said the station data was old.
- **Forecast:** v1 was not reissued ("no newer PM2.5 data"), so it stopped covering the next hours.
  - Best-time advice therefore used the typical daily cycle until 6 Nov. Since 6 Nov it would show no
    timing advice.
- **Daily map:** days with fewer than 6 stations get no new daily map; the newest earlier day was used.
- **Kurnool, Srikakulam, Kakinada:** stale since 6 Oct; the map interpolates over them from other stations.

## 3. Fallback options

| | A. OpenAQ `/latest` for the broken stations | B. data.gov.in CPCB real-time AQI | C. CPCB CCR portal | D. WAQI |
|---|---|---|---|---|
| **What it is** | The endpoint we already call each hour | CPCB's real-time station table on the Open Government Data platform (resource 3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69) | CPCB's own data portal, 15-min and hourly files | Aggregator of CPCB pages |
| **Access** | Existing OpenAQ key; no extra calls | API key (`DATAGOV_API_KEY` in `.env`; already set) | Manual download only: robots.txt forbids automated access; never scraped | Token |
| **Works today?** | Yes (3 stations, HTTP 200) | **No.** HTTP 502 after 60 s, with and without a key (8 Nov 02:20 IST). Never answered with data since 9 Oct | Yes, by hand | 4 AP stations, last update 23 Jun 2026 |
| **Latency** | As OpenAQ (~2-3 h) | Advertised hourly (`last_update` per station); unverified | Days (manual) | - |
| **Coverage** | Only the newest reading per sensor; a missed run is a lost hour; no backfill | All CPCB stations, so AP's included. It is the same CPCB origin as OpenAQ, so it helps only when OpenAQ's import fails, not when CPCB itself does | Full history incl. holes, if CPCB has them | Too sparse |
| **Values** | Concentrations (as now) | Per station and pollutant: min, max and average. Whether these are concentrations or sub-indices, and over which period, is unknown until we see a real answer | Concentrations | AQI sub-indices, not concentrations |
| **Terms** | OpenAQ terms (as now) | Government Open Data License - India (attribution); confirm on the dataset page | Allowed for manual use; not automatable | Restrictive; display only |
| **Fills the 1,152 h of the 3 stations** | Yes, from now on | Yes, once it works | Yes, after the fact | No |
| **Fills network-wide holes** | No | Only if OpenAQ, not CPCB, lost them | Yes, after the fact (history, not live) | No |

## 4. Proposal

1. **Now: A.** Keep each broken station's newest `/latest` reading as a live reading (`source =
   "openaq_latest"`, one reading per sensor per run). This brings Kurnool, Srikakulam and Kakinada back on the
   map at once, with no new source and no extra requests. An hour built from a single 15-min reading would be
   flagged as such. A parser test would show that it fills hours `/measurements` lacks and never overwrites a
   full hour.
2. **Second live source: B, once its API answers.** The key is already in `.env` as `DATAGOV_API_KEY` (if
   you renew it, replace that line's value; never paste it into chat). Because no request has ever returned
   data, its units and averaging period are unknown. So the parser and its test can be written now against
   the documented fields, but it should not feed the map until one real answer has been checked against
   OpenAQ for the same hours. `python -m pipeline.datagov_check` retries it.
3. **Holes 23-27 Oct and 3-4 Nov: C, by hand.** Download those days from the CPCB CCR portal for the AP
   stations into `data/raw/cpcb/` as before (`docs/cpcb_downloads.md`); `pipeline.cpcb_manual` merges them
   into the history. This also tells us whether CPCB or OpenAQ lost the data.

D is not useful for AP.

## 5. Implemented (task 15, 8 Nov 2026): A only, plus a weekly check of B

**A. `/latest` fallback** (`pipeline/openaq_latest.py`):
- **When it applies:** after each hourly run, every location still in `openaq_failing.json` (its
  `/measurements` failed) gets the `/latest` value of each AQI sensor stored as a reading with
  `kind = "latest"`.
- **It fills, never overwrites:**
  - a value is added only to an IST hour of that sensor that holds no `/measurements` reading
    (complete or not);
  - measured readings that arrive later drop it;
  - so an hour is either all measured or all `/latest`, never mixed.
- **Marked in the data:** such hours get `source = "openaq_latest"` in `live_hourly.parquet`
  (`pipeline.clean_openaq.LATEST_ONLY_SOURCE`), with `n_readings` = the values used (usually 1).
- **The app uses them:** station pins, AQI and the hourly surface.
- **Left out of the derived data** (`NOT_LATEST_ONLY` / `not_latest_only()`):
  - `ml/forecast_features.hourly_pm25`, and so the forecast's training data and live inputs;
  - the daily map `pipeline/grid_pm25`;
  - the typical cycle `pipeline/pm25_cycle`.
- **Recovery:** `held_until` ignores `/latest` values, so when `/measurements` works again the full
  readings are backfilled (up to 30 days).
- **Timing:** a station's newest hour is held back as usual. So the first run after the change shows
  nothing new, and each later run fills the hour before.
- **Tests:** `tests/test_live_latest_fallback.py`.

**B. Weekly data.gov.in check, not a source:**
- `pipeline.datagov_check --weekly`, called by `scripts/live_loop.sh` each hour, requests the API at
  most once every 7 days.
- It appends one line to `data/logs/datagov_check.log` saying whether data came back (state in
  `data/logs/datagov_check.json`).
- No map integration. Tests: `tests/test_datagov_check.py`.

**C.** The CCR backfill of 23-27 Oct and 3-4 Nov is skipped for now.
