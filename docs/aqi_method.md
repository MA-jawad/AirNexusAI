# AQI method (CPCB National Air Quality Index)

How `pipeline/aqi.py` computes the AQI per station and hour, and where each rule comes from.
Output: `data/processed/aqi_hourly.parquet`. Run with `.venv/bin/python -m pipeline.aqi`
(after `pipeline.clean_history`); tests in `tests/test_aqi.py`.

## Sources
All downloaded on 9 Oct 2026 from the CPCB page <https://cpcb.gov.in/national-air-quality-index/>:

1. **"How is AQI calculated?"**: a one-page CPCB note with the rules quoted below.
2. **CPCB AQI calculator** (`AQI-Calculator.xls`, last saved Oct 2022). Holds the breakpoints and
   the exact sub-index formulas. We decoded its cell formulas; they are the reference for the
   numbers here.
3. **National Air Quality Index**, CPCB, Control of Urban Pollution Series CUPS/82/2014-15
   (Oct 2014). This is the background report; CPCB's site has only a 5-page extract.

## Rules
| Rule (CPCB) | Source | Our implementation |
|---|---|---|
| Sub-index from the "24-hourly average concentration value (8-hourly in case of CO and O3)" | 1 | PM2.5, PM10, NO2, SO2: mean of the 24 hours t−23 … t (NH3: not in our AQI, see below) |
| CO and O3 use the "max 8-hr" value | 2 (row labels) | **The current 8-h running mean**, t−7 … t (decision 11 Oct 2026), because CPCB's published AQI behaves that way. Option `EIGHT_HOUR_RULE = "max_in_24h"`: the highest 8-h mean inside the 24 h, as the text reads. See "CO and O3" below |
| Running averages: "AQI at 6am on a day will incorporate data from 6am on previous day to the current day" | 1 | A new AQI every hour from the past 24 h |
| "a minimum of 16 hours' data is considered necessary for calculating sub-index" | 1 | Applied to every 24-h sub-index: ≥ 16 usable hours in the 24 h (with `max_in_24h`, also to CO and O3) |
| An 8-h mean needs enough hours | none (CPCB doesn't say) | **Our choice:** ≥ 6 of 8 hours (75 %, as US EPA) |
| "Overall AQI is calculated only if data are available for minimum three pollutants out of which one should necessarily be either PM2.5 or PM10" | 1, 2 (`G11` formula) | `aqi` empty otherwise; `reason` = `no_pm` or `lt_3_pollutants` |
| "The worst sub-index is the AQI" | 1, 2 | AQI = highest sub-index; `prominent` = that pollutant (ties: PM2.5, PM10, NO2, SO2, CO, O3) |
| "The sub-indices for monitored pollutants are calculated and disseminated, even if data are inadequate for determining AQI" | 1 | `si_*` columns are kept on rows without an AQI |

Pb isn't monitored by continuous stations. NO and NOx aren't AQI pollutants.

**NH3 is in CPCB's method but not in our AQI (decision 10 Oct 2026).** Only the CPCB portal
files have NH3 (all 18 stations); OpenAQ, and so the live feed, has none. With NH3 the
history and the live AQI would follow different rules. The cost is negligible
(`pipeline.aqi.nh3_impact`, `data/processed/aqi_nh3_impact.csv`):
- Of 437,967 station-hours with an NH3 sub-index, NH3 would have been the highest sub-index
  in only **50 (0.01 %)**; 46 of them at Guntur in 2026, where NH3 reaches a sub-index of 86.
- The NH3 sub-index has a median of 3.4 and a 99th percentile of 9.4; it never leaves
  Satisfactory.
- Leaving NH3 out loses an AQI in 204 hours, where it would have been the third pollutant.

NH3 stays in the data as a model feature.

## Breakpoints and formula
The calculator uses **continuous** bands, for example PM2.5 30–60 → AQI 50–100. Tables
usually print "31–60 → 51–100", which leaves gaps; the calculator doesn't. Its own worked
example confirms this: PM2.5 34 gives 56.67 = 50 + (34 − 30) × 50/30, whereas the gap form
would give 56.07.

Sub-index of an averaged concentration C in the band [B_lo, B_hi] → [I_lo, I_hi]:
`I = I_lo + (C − B_lo) × (I_hi − I_lo) / (B_hi − B_lo)`

| AQI band | PM2.5 24 h | PM10 24 h | NO2 24 h | SO2 24 h | NH3 24 h | CO 8 h (mg/m³) | O3 8 h |
|---|---|---|---|---|---|---|---|
| 0–50 Good | 0–30 | 0–50 | 0–40 | 0–40 | 0–200 | 0–1 | 0–50 |
| 50–100 Satisfactory | 30–60 | 50–100 | 40–80 | 40–80 | 200–400 | 1–2 | 50–100 |
| 100–200 Moderate | 60–90 | 100–250 | 80–180 | 80–380 | 400–800 | 2–10 | 100–168 |
| 200–300 Poor | 90–120 | 250–350 | 180–280 | 380–800 | 800–1200 | 10–17 | 168–208 |
| 300–400 Very Poor | 120–250 | 350–430 | 280–400 | 800–1600 | 1200–1800 | 17–34 | 208–748 |
| above 400 Severe | > 250 | > 430 | > 400 | > 1600 | > 1800 | > 34 | > 748 |

Units: µg/m³, except CO in mg/m³ (units fixed in cleaning; see `docs/data_pipeline.md`).

**Above the top breakpoint** the calculator continues with the slope of the 300–400 band, e.g.
PM2.5: `400 + (C − 250) × 100/130`. It has no cap at 500, and neither do we. The API keeps
the number and adds `aqi_display` = "500+" above 500. After the cleaning fix of 9 Oct 2026
(two instrument faults, see `docs/data_pipeline.md`) and the switch to IST clock hours, the
highest AQI in the merged history is 408 (Visakhapatnam, Diwali night 2018; 14 hours above
400, all that night).

**Where we differ from the calculator (both O3, both look like typos):**
- The 300–400 band divides by 539 where the band is 748 − 208 = 540 wide. We use 540; the
  difference is at most 0.2 index points.
- Above 748 the calculator uses `400 + (C − 400) × 100/539`, which jumps down at 748. We use
  `(C − 748)`. AP never gets near this (highest 8-h O3 here: 399 µg/m³).

## Rounding and categories
AQI = the highest sub-index rounded half up to an integer, as CPCB reports whole numbers. The
category comes from the rounded AQI: Good 0–50, Satisfactory 51–100, Moderate 101–200,
Poor 201–300, Very Poor 301–400, Severe 401+. The 2014 report calls Moderate "Moderately
polluted"; the calculator and bulletins say "Moderate".

## Colours (map, legend, charts)
From the CPCB AQI calculator's category cells: Good `#008000`, Satisfactory `#99CC00`,
Moderate `#FFFF00`, Very Poor `#FF0000`, Severe `#993300`. **Poor is the one exception.** The
calculator's gold `#FFCC00` is too close to Moderate's yellow even for normal colour vision:
ΔE 12.6 (OKLab ×100), where a pair needs at least 15 to look different. So Poor uses orange
`#FF9900`, the name CPCB's bulletins give it. That gives ΔE 19.6 for normal vision and a worst
colour-blind pair of 9.0 (≥ 8 passes).

Yellow and light green have low contrast on the light map. So dots get a dark outline, and
colour never carries meaning alone: the AQI number is on the dots when zoomed in, and the
category name is in tooltips, the legend and the station panel. Stations without a recent AQI
are grey (`#D1D5DB`).

## Time labels
`time_utc` has the same meaning as in `hourly.parquet`: it is the start of the last hour in
the window. So the AQI at `time_utc` uses data up to `time_utc + 1 h`. Hours are IST clock
hours, like CPCB's (decision of 10 Oct 2026): the row labelled 09:30 UTC covers
15:00–16:00 IST, and its AQI uses the 24 h up to 16:00 IST.

**Daily AQI** (used to compare days): CPCB's daily bulletin uses the 24 h up to 4 PM, which
is our row for 15:00–16:00 IST (`BULLETIN_END_IST`).

## Inputs
Hourly rows from `hourly.parquet` with `valid = True` (flags in `docs/data_pipeline.md`), **minus
spike hours of SO2, NO2, CO and O3** (decision of 9 Oct 2026, `GAS_SPIKES_EXCLUDED`; reason and
impact are in `docs/data_pipeline.md`). PM spikes stay in.

## Output: `aqi_hourly.parquet`
One row per station and hour that has at least one sub-index. There are no rows for hours
without enough data.

| Column | Meaning |
|---|---|
| `station_id`, `time_utc` | As in `hourly.parquet` |
| `aqi` | Integer AQI, or empty if fewer than 3 sub-indices or no PM |
| `category`, `prominent` | CPCB category; pollutant with the highest sub-index |
| `n_subindices`, `reason` | How many sub-indices; why `aqi` is empty (`no_pm`, `lt_3_pollutants`) |
| `si_<pollutant>` | Sub-index (unrounded) for pm25, pm10, no2, so2, nh3, co, o3 |
| `conc_<pollutant>` | The averaged concentration it came from (24-h mean, or the current 8-h mean for CO/O3) |

`aqi_spike_rule_impact.csv` lists the station-days whose daily category changes because of
the gas-spike rule.

## Checks
- **Unit tests** (`tests/test_aqi.py`): the calculator's own worked example (PM10 121 → 114,
  PM2.5 34 → 56.67, NO2 8 → 10, O3 57 → 57, NH3 34 → 8.5), band edges, the top band, the
  16-hour and 6-of-8 rules, both 8-hour rules for CO/O3, the 3-pollutant rule, the 24-h
  window position, the gas-spike rule.
- **Hand check** of real data: Visakhapatnam (5628), window ending 6 Oct 2026 00:00 IST
  (redone for start-stamped IST hours, the merged data and the current 8-h rule). The 24-h
  means recomputed by hand match the table (PM10 136.88 µg/m³ over 21 hours → 124.59 → AQI
  125, Moderate, prominent PM10). O3 has fewer than 6 hours in the last 8, so it has no
  sub-index.
- [x] Compared with CPCB's own hourly AQI (AQI Repository, two station-months): see the
  check below. Still open: CPCB's daily bulletins.

## Results (merged history, 11 Oct 2026)
- **Coverage:** 520,846 station-hours with at least one sub-index, Jun 2016 – Oct 2026;
  482,525 (92.6 %) have an AQI. The rest have no PM (35,634; most at Vaikuntapuram in
  2022–24, Kadapa and Kanuru) or fewer than 3 pollutants (2,687).
- **Highest AQI:** 408 (Visakhapatnam, Diwali night 2018); 14 hours are above 400, all from
  that night.
  - Next: Diwali 2023 at Chittoor (395), New Year's Eve 2025 at Chittoor (376, fireworks:
    Vaikuntapuram and Tirumala rose at the same time), Visakhapatnam in Jan 2019 (366) and
    Vaikuntapuram on 19 Dec 2025 (365).
  - Three higher values were instrument faults and are flagged (`docs/data_pipeline.md`):
    Kanuru's start-up in Jan 2023 (AQI 492), HB Colony in Sep 2024 (390), and Rajiv Nagar's
    shifted channels in Sep–Dec 2025.
- **Lowest coverage:** Machilipatnam (6267807) has an AQI in 74.2 % of its hours, then
  Vaikuntapuram (76.7 %), Kanuru (81.7 %) and Kadapa (83.3 %).
- **Main pollutant:** PM10 54.5 % of hours, PM2.5 28.8 %, O3 7.8 %, CO 5.4 %, NO2 3.4 %,
  SO2 0.1 %. With the old O3/CO rule, O3 and CO together were the main pollutant in 22.9 %
  of hours; now 13.2 %.
- **NH3** (not in our AQI): it would have been the highest sub-index in 50 of 437,967
  station-hours with an NH3 sub-index; leaving it out loses an AQI in 204 hours.
- **Stale stations:** Srikakulam (6458518) has no data from 6 Sep to 4 Oct 2026, so its latest
  AQI is from 6 Sep. The map must show stations like this as stale, not as current.

## CO and O3: CPCB's written method and its published numbers differ

CPCB's rule text and its calculator label CO and O3 "max 8-hr", which reads as the highest
8-hour mean of the day. CPCB's own published hourly AQI (AQI Repository) doesn't behave that
way: it matches the **current** 8-hour running mean, the 8 hours up to the AQI's time.
- **Decision (11 Oct 2026):** we follow the published numbers, so our AQI agrees with what
  CPCB shows the public.
- **The written reading stays available** (`EIGHT_HOUR_RULE = "max_in_24h"`;
  `pipeline.aqi.eight_hour_rule_impact` compares the two).

Our hourly AQI against CPCB's, both rules (same hours, same data; `pipeline.aqi_check`):

| Month | Hours | Rule for CO/O3 | Exact | Within ±5 | Same category | Mean difference (ours − CPCB) |
|---|---|---|---|---|---|---|
| Amaravati Dec 2023 | 558 | highest 8-h in 24 h (before) | 12.7 % | 62.9 % | 88.7 % | +3.8 |
| | | **current 8-h (now)** | **26.5 %** | **76.3 %** | **97.0 %** | **+1.3** |
| Visakhapatnam Nov 2018 | 460 | highest 8-h in 24 h (before) | 14.6 % | 57.4 % | 83.9 % | +12.3 |
| | | **current 8-h (now)** | **30.4 %** | **73.7 %** | **86.3 %** | **+8.5** |

**Over the whole history** (482,305 station-hours with an AQI under both rules), the switch
changes the AQI in 18.4 % of hours and the category in 4.9 %. The AQI is 2.4 points lower on
average, because the current 8-h mean is never above the highest one.

## Check against CPCB's own hourly AQI

Files: CPCB AQI Repository grids for Amaravati Dec 2023 and Visakhapatnam Nov 2018
(`data/raw/cpcb_check/`). Reproduce: `.venv/bin/python -m pipeline.aqi_check` →
`data/reports/aqi_check.csv`, `aqi_check_hours.csv`.

- **Alignment:** CPCB's label hh:00 = our AQI for the 24 h ending hh:00 IST (scored better
  than +1 h).
- **Scores:** see the table above. With the current 8-h rule, 97 % of Amaravati's hours and
  86 % of Visakhapatnam's are in the same category as CPCB's, and three in four are within
  ±5.
- **Not the cause of the rest:** our cleaning flags, NH3, the 16-hour/6-hour minimums, and
  PM caps (250–1,000 µg/m³) each change nothing or almost nothing.
- **Open discrepancy (decision 11 Oct 2026: documented, not chased): Diwali 2018 at
  Visakhapatnam.** CPCB's AQI peaks at 280, which implies a PM2.5 24-h mean of about
  114 µg/m³. The station's own readings (identical in CPCB's portal files and OpenAQ)
  average 258, which gives our 408. CPCB's AQI Repository was probably computed from a
  different (real-time or validated) data stream. Those 49 hours (7–9 Nov) hold every
  difference above 20 points and explain Visakhapatnam's +8.5 mean difference: without
  them the mean difference is −0.6, 34 % of hours are exact and 82 % within ±5. Smaller
  ±1–10 differences remain on other days.
