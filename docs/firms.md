# NASA FIRMS fires (11 Oct 2026)

Active fires seen by the VIIRS instruments (375 m) on NOAA-20, NOAA-21 and Suomi NPP, from
NASA's FIRMS area API (`pipeline/firms.py`, key `FIRMS_MAP_KEY` in `.env`).

```bash
.venv/bin/python -m pipeline.firms --backfill 30                      # the last 30 days
.venv/bin/python -m pipeline.firms --start 2026-01-25 --end 2026-02-02  # any period (archive)
.venv/bin/python -m pipeline.firms --recent                           # last 2 days, at most every 6 h
```

The hourly loop (`scripts/live_loop.sh`, tmux window `live`) runs `--recent` after the
OpenAQ step, so the fires stay current even while the station feed is down.

## Data

- **Box:** AP's limits, 76.7–84.8 °E, 12.6–19.2 °N. Fires in the neighbouring states inside
  the box are kept, since smoke crosses borders; `in_ap` marks those whose H3 cell is an AP
  cell.
- **Products:**
  - near real time (…_NRT) where FIRMS has it: NOAA-20 and Suomi NPP from 1 Jul 2026,
    NOAA-21 since Jan 2024;
  - otherwise the standard archive (…_SP, about 3 months behind).
  - FIRMS's own data_availability list decides, per day.
- **Requests:** at most 5 days each (the API's limit), one transaction each; the key allows
  5,000 per 10 minutes.
- **Raw:** every answer is saved unchanged in `data/raw/firms/`.
- **Table:** `data/processed/fires.parquet`:
  - `date`: the IST day of the overpass;
  - `acq_utc`;
  - `lat`, `lon`;
  - `frp`: fire radiative power, MW;
  - `confidence`: l/n/h = low, nominal, high;
  - `bright_ti4`;
  - `satellite`, `product`, `daynight`, `in_ap`.
  - A detection is one satellite, time and place; reruns do not duplicate.
- **Loaded so far:**
  - 13 Sep – 11 Oct 2026: 3,043 detections, 1,353 in AP;
  - 25 Jan – 2 Feb 2026, a winter comparison: 5,243 detections, 1,882 in AP.
  - 29 Jan 2026 alone has 636 detections (209 in AP), against 187 (69) on 7 Oct.

## API and map

- **API:** `GET /api/v1/fires?date=YYYY-MM-DD` returns a GeoJSON FeatureCollection of
  points.
  - Properties: date, lat, lon, frp, confidence, source ("VIIRS NOAA-20"), acq_utc,
    daynight, in_ap.
  - The collection also carries the count, count_in_ap and first/last dates.
  - Default: the newest day.
- **Map:** the **"FIRMS fires"** switch (off by default) draws red circles, with area
  growing with FRP; low-confidence detections are paler.
  - The day is the time bar's day, or in the forecast view the forecast hour's day.
  - Hover for satellite, time (IST), FRP and confidence.


## Caveats

1. **Not every detection is a fire.** VIIRS sees any hot spot: industry such as the
   Visakhapatnam steel plant (a detection at 17.60 °N, 83.20 °E almost every night), flares
   and kilns. FIRMS's archive has a `type` field (vegetation fire vs static source) that NRT
   lacks. Filtering persistent hot spots would help before using fires as a model feature.
2. **Overpasses:** each satellite passes about twice a day (~13:30 and ~01:30 local time).
   Short fires between passes, and fires under thick cloud, are missed. A fire seen by two
   satellites counts twice.
3. **Suomi NPP stops on 2 Nov 2026.** NOAA-20 and NOAA-21 continue.
4. **Not used in the PM2.5 estimate yet.** It is a candidate feature: fire count/FRP upwind
   within 50–200 km.
