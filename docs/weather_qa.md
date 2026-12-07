# Weather quality checks per station

The stations report weather next to the pollutants:
- temperature, RH, wind speed and direction (OpenAQ and CPCB);
- pressure, rain, solar radiation and vertical wind (CPCB files only).

The weather is kept in `data/processed/readings.parquet` and `hourly.parquet`. **It is not
used by the AQI, the website or the models**; take weather features from Open-Meteo.

Reproduce: `.venv/bin/python -m pipeline.weather_qa` (a few seconds, after
`pipeline.clean_history`). It writes `data/reports/weather_qa.csv` and
`data/reports/weather_faults.csv`:
- `weather_qa.csv`: per station, year and parameter, the coverage, the share of readings kept
  after cleaning (`pct_kept`), raw median and percentiles, the checks, and two sets of flags:
  `flags` on the readings as delivered, and `flags_after` on what the cleaning keeps;
- `weather_faults.csv`: runs of days whose raw daily median is impossible.

## What the cleaning marks invalid (decision 11 Oct 2026)

Faulty periods are marked invalid (`valid = False`, flag `weather_fault` or
`suspect_period`). **Nothing is corrected**: no offsets, no un-swapping, no rain from counter
differences. One unit is converted where it is unambiguous.

| Fault | Rule | Where | Hours marked |
|---|---|---|---|
| Channels shifted | `SuspectPeriod`, all parameters, pollutants included | Vijayawada Rajiv Nagar, 3 Sep 14:00 – 24 Dec 17:00 2025 | about 2,000–3,300 per parameter |
| Wind sensor drift | `SuspectPeriod`, wind speed | Kadapa, 1 Jun 2023 – 14 Feb 2024 17:00 | 6,349 |
| RH above 100 % | an RH hour with any out-of-range reading (readings above 100 % were already dropped one by one) | mostly Kanuru Feb–Mar 2025 (stuck at 102.4), HB Colony Oct 2025, Anantapur in fog (100.1–100.2) | 81 |
| Rain counter | a non-zero rain value held for ≥ 3 h (12 readings): an accumulating total, not the rain of 15 min. A station where that happens on ≥ 25 % of its wet days loses all its rain; elsewhere only that day | all rain at 12 stations: Chittoor, Vaikuntapuram, Kanuru, HB Colony, Rajiv Gandhi Park, Rajiv Nagar and the six 2026 stations with rain; 2 days at Amaravati and Rajamahendravaram | 142,011 (7,368 station-days) |
| Radiation at night | a day whose night readings (21:00–04:00 IST) have a median above 20 W/m² (offset or clock fault) | Vaikuntapuram (1,219 days, nearly all), Chittoor (143, from May 2026), 1–23 days at 9 others | 31,278 (1,442 days) |
| Pressure in hPa | values above 850 under the "mmHg" label × 0.750 (converted, kept) | Srikakulam (all of it: 966–1,010 hPa → 725–758 mmHg, like Visakhapatnam's 742–745) | – |

`data/processed/weather_fault_days.csv` lists every station-day marked by the rain and
radiation rules, with the rule.

**Why the rain rule is safe.** At the four long-running stations a non-zero value held for
3 h happens on 2 of about 2,700 wet days. At the newer stations it happens on 31–100 % of
wet days: the rain channel climbs during a shower and then holds its total (Kurnool sums to
164,000 mm "per year").

**Why the pressure conversion is Srikakulam only.** Elsewhere the hPa-like values are not
clean hPa:
- Anantapur 2022: converted, 685–702 mmHg, 30–47 below the station's own mmHg readings
  from 2023;
- Kanuru, Kadapa, Chittoor, HB Colony, Rajiv Nagar: scattered over 850–1,100 with junk
  around 820, swinging ±40 hPa within a day.

Those values stay out of range.

## Checks

| Check | Rule | Flag when |
|---|---|---|
| Out of range | `VALID_RANGE` (T 0–50 °C, RH 0–100 %, wind 0–60 m/s, pressure 500–800 mmHg, rain 0–100 mm per 15 min, ...) | > 2 % of readings |
| Stuck | hours inside a run of ≥ 6 identical hourly values (not for rain, radiation, vertical wind) | > 20 % of hours |
| Temperature offset | median difference from the network median of the same hour (needs ≥ 5 stations) | > 3 °C, or a change > 3 °C from the year before |
| Pressure in hPa | readings above 850 under the "mmHg" label | > 1 % |
| RH > 100 % | | > 0.5 % |
| Rain running total | yearly total, readings above 20 mm per 15 min | > 3,000 mm/yr or > 0.5 % |
| Wind speed | exact zeros; 99th percentile | > 50 % zeros; 99th percentile > 15 m/s |
| Radiation at night | readings > 20 W/m² between 21:00 and 04:00 IST | > 5 % |
| Fault days | daily median outside T 5–45 °C, RH 15–100 %, wind 0–10 m/s | listed as runs |

AP's yearly rain is about 700–1,200 mm. Tirumala's −5 °C offset is its altitude (about 900 m),
not a fault.

## After cleaning: what is left

Flags on the readings the cleaning keeps (`flags_after`). "removed" = all of that parameter
is marked invalid; "–" = not measured. 16 station-year-parameter rows are still flagged, against
58 of 584 as delivered.

| Station | Years | Temperature | RH | Wind speed | Wind dir. | Pressure | Rain | Solar rad. | Vert. wind |
|---|---|---|---|---|---|---|---|---|---|
| Tirupati · Tirumala | 2016–2026 | 2025: offset -5.3 °C vs network<br>2026: offset -5.0 °C vs network | ok | 2025: stuck 53 % | 2025: stuck 23 % | – | 2016: running total? 3,228 mm/yr | ok | ok |
| Visakhapatnam · GVM Corporation | 2016–2026 | ok | ok | 2022: stuck 27 %<br>2025: stuck 32 %<br>2026: stuck 41 % | ok | ok | ok | ok | ok |
| Rajamahendravaram · Anam Kala Kendram | 2017–2026 | 2022: offset +5.5 °C vs network<br>2023: offset +4.1 °C vs network<br>2024: offset changed -5.1 °C | ok | ok | ok | ok | 2023: running total? 3,775 mm/yr | ok | ok |
| Amaravati · Secretariat | 2017–2026 | 2024: offset -4.0 °C vs network; offset changed -4.0 °C<br>2025: offset -4.0 °C vs network<br>2026: offset -4.0 °C vs network | ok | ok | ok | ok | ok | ok | ok |
| Anantapur · Gulzarpet | 2022–2026 | ok | ok | 2022: stuck 50 % | ok | 2022: nothing kept | ok | ok | ok |
| Tirupati · Vaikuntapuram | 2022–2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Chittoor · Gangineni Cheruvu | 2022–2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Vijayawada · Kanuru | 2023–2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Kadapa · Yerramukkapalli | 2023–2026 | ok | ok | ok | ok | ok | ok | ok | ok |
| Vijayawada · Rajiv Gandhi Park | 2023–2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Vijayawada · HB Colony | 2023–2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Vijayawada · Rajiv Nagar | 2024–2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Machilipatnam · Srinivas Nagar Colony | 2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Eluru · District Court | 2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Guntur · Rajendra Nagar North | 2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Nellore · Ambedkar Nagar | 2026 | ok | ok | ok | ok | – | – | – | – |
| Kurnool · Sita Rama Nagar | 2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Kakinada · Rama Rao Peta | 2026 | ok | ok | ok | ok | ok | removed | ok | ok |
| Srikakulam · Chinna Bharatham Colony | 2026 | ok | ok | ok | ok | ok | removed | ok | ok |

**Left on purpose (no corrections, decision 11 Oct):**
1. **Temperature offsets.**
   - **Amaravati is about 4 °C cooler than the network from 2024 on**, against 0 °C in
     2022–23. It's an 8–20 km neighbour of the Vijayawada stations, which read 0 to +2 °C.
     It looks like a new sensor or a new, shaded position.
   - **Rajamahendravaram reads 4–5 °C warmer in 2022–23**, then −1 to −2 °C from 2024.
   - **Tirumala's −5 °C is its altitude** (about 900 m), not a fault.
   - **Vaikuntapuram reads 6–7 °C below Chittoor from Jun to Dec 2024** (CPCB site 5666;
     `docs/cpcb_downloads.md`, section 7). It is below this check's yearly threshold.

   Check these against Open-Meteo's 2 m temperature before any use.
2. **Wind stuck:** Visakhapatnam 2022 and 2025–26 (27–41 % of hours in 6-hour runs of one
   value), Tirumala 2025 (53 %) and Anantapur 2022.
3. **Rain without a counter pattern but too much of it:** Rajamahendravaram 2023 (3,775 mm,
   mostly June–July, up to 48 mm in 15 min) and Tirumala 2016 (3,228 mm, values jumping up
   and down).
4. **Rain gauges that never see rain:** Kadapa reports 0 for all of 2023–26, and Anantapur
   has 6 wet days in four years. Not flagged by any rule, but not usable either.
5. **Hourly rain is a mean per 15 min**, like every hourly value: multiply by 4 for mm per
   hour.

## As delivered

<details>
<summary>Flags on the raw readings (58 of 584 station-year-parameter rows)</summary>

A cell lists the flagged years; "ok" = no flag, "–" = not measured.

| Station | Years | Temperature | RH | Wind speed | Wind dir. | Pressure | Rain | Solar rad. | Vert. wind |
|---|---|---|---|---|---|---|---|---|---|
| Tirupati · Tirumala | 2016–2026 | 2025: offset -5.3 °C vs network<br>2026: offset -5.0 °C vs network | ok | 2025: stuck 53 % | 2025: stuck 23 % | – | 2016: running total? 3,228 mm/yr | ok | ok |
| Visakhapatnam · GVM Corporation | 2016–2026 | ok | ok | 2022: stuck 27 %<br>2025: stuck 32 %<br>2026: stuck 41 % | ok | ok | ok | ok | ok |
| Rajamahendravaram · Anam Kala Kendram | 2017–2026 | 2022: offset +5.5 °C vs network<br>2023: offset +4.1 °C vs network<br>2024: offset changed -5.1 °C | ok | ok | ok | ok | 2023: running total? 3,775 mm/yr | ok | ok |
| Amaravati · Secretariat | 2017–2026 | 2024: offset -4.0 °C vs network; offset changed -4.0 °C<br>2025: offset -4.0 °C vs network<br>2026: offset -4.0 °C vs network | ok | ok | ok | ok | ok | ok | ok |
| Anantapur · Gulzarpet | 2022–2026 | ok | ok | 2022: stuck 50 % | ok | 2022: out of range 100 %; hPa values under mmHg label 100 %<br>2023: out of range 10 %; hPa values under mmHg label 10 % | ok | ok | ok |
| Tirupati · Vaikuntapuram | 2022–2026 | ok | ok | ok | ok | 2022: out of range 68 %; hPa values under mmHg label 34 %<br>2023: out of range 11 % | ok | 2023: radiation at night 100 %<br>2024: radiation at night 100 %<br>2025: radiation at night 100 %<br>2026: radiation at night 100 % | 2024: out of range 23 %<br>2025: out of range 32 % |
| Chittoor · Gangineni Cheruvu | 2022–2026 | ok | ok | ok | ok | 2022: out of range 83 %; hPa values under mmHg label 40 %<br>2023: out of range 3 %; hPa values under mmHg label 2 % | 2024: running total? 3,988 mm/yr | 2026: radiation at night 55 % | ok |
| Vijayawada · Kanuru | 2023–2026 | ok | 2025: out of range 2 %; RH > 100 % in 1.4 % | ok | ok | 2023: out of range 4 %; hPa values under mmHg label 4 %<br>2024: out of range 3 %<br>2025: out of range 27 %; hPa values under mmHg label 4 % | ok | ok | ok |
| Kadapa · Yerramukkapalli | 2023–2026 | 2026: out of range 5 % | 2026: out of range 5 % | 2023: 99th percentile 42 m/s<br>2024: 99th percentile 31 m/s | ok | 2023: out of range 44 %; hPa values under mmHg label 31 %<br>2024: out of range 17 % | ok | ok | 2023: out of range 13 %<br>2024: out of range 5 % |
| Vijayawada · Rajiv Gandhi Park | 2023–2026 | ok | ok | ok | ok | ok | ok | ok | ok |
| Vijayawada · HB Colony | 2023–2026 | ok | ok | ok | ok | 2023: out of range 4 %; hPa values under mmHg label 2 % | ok | ok | ok |
| Vijayawada · Rajiv Nagar | 2024–2026 | 2025: out of range 21 % | 2025: out of range 8 %; RH > 100 % in 7.8 % | 2025: 99th percentile 34 m/s | ok | 2026: out of range 24 %; hPa values under mmHg label 17 % | 2025: running total? 3,271 mm/yr | 2025: radiation at night 6 % | ok |
| Machilipatnam · Srinivas Nagar Colony | 2026 | ok | ok | ok | ok | ok | 2026: running total? 26,063 mm/yr | ok | ok |
| Eluru · District Court | 2026 | ok | ok | ok | ok | ok | 2026: running total? 5,458 mm/yr | ok | ok |
| Guntur · Rajendra Nagar North | 2026 | ok | ok | ok | ok | ok | 2026: running total? 11,714 mm/yr | ok | ok |
| Nellore · Ambedkar Nagar | 2026 | ok | ok | ok | ok | – | – | – | – |
| Kurnool · Sita Rama Nagar | 2026 | ok | ok | ok | ok | ok | 2026: running total? 164,128 mm/yr | ok | ok |
| Kakinada · Rama Rao Peta | 2026 | ok | ok | ok | ok | 2026: out of range 9 % | 2026: out of range 10 %; running total? 687 mm/yr | ok | ok |
| Srikakulam · Chinna Bharatham Colony | 2026 | ok | ok | ok | ok | 2026: out of range 100 %; hPa values under mmHg label 100 % | 2026: out of range 12 %; running total? 14 mm/yr | ok | 2026: out of range 68 % |

</details>

## Evidence for the faults

1. **Rajiv Nagar, Vijayawada: channels shifted, 3 Sep – 24 Dec 2025.**
   - Weather: the temperature column holds RH (median 63–66), the wind-speed column holds
     temperature (28–31), the RH column holds solar radiation (about 4 at night, up to 680
     at noon), and the radiation column holds about 15 all day.
   - Pollutants are shifted too (`docs/data_pipeline.md`, 11 Oct): the PM10 column holds PM2.5,
     O3 holds PM10, PM2.5 reads 0.
   - Single junk values outside the period: −32.5 °C in Aug 2025, 600 °C in May 2026 (range
     check).
2. **Kadapa wind speed drifts from 1 Jun 2023 to 14 Feb 2024.** Monthly medians:
   - Kadapa: 0.3 m/s until May 2023, then 2.0 (Jun), 6.8, 7.9, 12.7, 21.5, 30.0, 41.0 (Dec),
     21.0 (Jan); frozen at 30.8 and 12.6 in its last days; 0.3 again after 14 Feb 2024.
   - Over the same months, Anantapur stays at 0.2–0.9 and Chittoor at 2.7–3.6.

   Also: temperature and RH at −25 for 18 days (25 Apr – 12 May 2026), already out of range.
3. **RH above 100 %:**
   - Kanuru sits at exactly 102.4 % for hours on 10 days of late Feb – early Mar 2025;
   - HB Colony reaches 101 % in Oct 2025;
   - Anantapur reads 100.1–100.2 % in fog;
   - Rajiv Nagar's 815 % is the shifted radiation channel.
4. **Rain counters:** see the rule above. Kakinada's July 2026 values reach 3,220 mm
   (out of range); Srikakulam holds about 105 mm.
5. **Radiation at night:** Vaikuntapuram's nights read above 20 W/m² on nearly every day it
   reports radiation (2022–26), Chittoor's from 11 May 2026. The other stations have single
   days, some with night values of 100–370 W/m² (clock shifts).
6. **Vertical wind out of range** (> ±10 m/s) at Srikakulam 2026 (68 %), Vaikuntapuram
   2024–25 (23–32 %) and Kadapa 2023–24: the range check drops those readings. Probably
   not usable at all.

## Fault-day runs of 3 days or more

From `data/reports/weather_faults.csv`. The 13 shorter runs are single days; one
example is Chittoor on 31 Aug 2025 at −23 °C.

| Station | Parameter | From | To | Days | Median |
|---|---|---|---|---|---|
| Visakhapatnam · GVM Corporation | RH | 2025-03-12 | 2025-03-17 | 6 | 4.2 |
| Kadapa · Yerramukkapalli | RH | 2026-04-25 | 2026-05-12 | 18 | -25 |
| Kadapa · Yerramukkapalli | temperature | 2026-04-25 | 2026-05-12 | 18 | -25.1 |
| Kadapa · Yerramukkapalli | wind speed | 2023-08-30 | 2023-09-04 | 6 | 10.9 |
| Kadapa · Yerramukkapalli | wind speed | 2023-09-06 | 2023-09-09 | 4 | 10.8 |
| Kadapa · Yerramukkapalli | wind speed | 2023-09-11 | 2023-09-13 | 3 | 11.9 |
| Kadapa · Yerramukkapalli | wind speed | 2023-09-15 | 2023-12-30 | 107 | 27.8 |
| Kadapa · Yerramukkapalli | wind speed | 2024-01-02 | 2024-01-10 | 9 | 23.8 |
| Kadapa · Yerramukkapalli | wind speed | 2024-01-12 | 2024-01-15 | 4 | 19.5 |
| Kadapa · Yerramukkapalli | wind speed | 2024-01-19 | 2024-01-23 | 5 | 26.6 |
| Kadapa · Yerramukkapalli | wind speed | 2024-01-31 | 2024-02-03 | 4 | 24.3 |
| Kadapa · Yerramukkapalli | wind speed | 2024-02-08 | 2024-02-14 | 7 | 30.8 |
| Vijayawada · Rajiv Nagar | RH | 2025-09-04 | 2025-09-06 | 3 | 4 |
| Vijayawada · Rajiv Nagar | RH | 2025-09-12 | 2025-10-23 | 42 | 4.6 |
| Vijayawada · Rajiv Nagar | RH | 2025-10-25 | 2025-11-12 | 19 | 4.2 |
| Vijayawada · Rajiv Nagar | RH | 2025-11-14 | 2025-12-23 | 40 | 4 |
| Vijayawada · Rajiv Nagar | temperature | 2025-09-04 | 2025-09-07 | 4 | 63.2 |
| Vijayawada · Rajiv Nagar | temperature | 2025-09-09 | 2025-12-23 | 106 | 66.3 |
| Vijayawada · Rajiv Nagar | wind speed | 2025-09-04 | 2025-09-07 | 4 | 31.1 |
| Vijayawada · Rajiv Nagar | wind speed | 2025-09-09 | 2025-12-24 | 107 | 28.6 |

## Rule for now

Station weather is **not used by the AQI, the website or the models.** The invalid periods
above are marked; the remaining flags are documented, not fixed. Before a model uses station
weather, decide on the offsets and the stuck wind, and re-run this check. Until then, take
weather features from Open-Meteo.
