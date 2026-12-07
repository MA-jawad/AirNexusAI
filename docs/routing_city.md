# City-scale routing: walking and cycling to school

For short city trips on foot or by bicycle (for example a child walking from home to school
in Vijayawada) the trip planner adds:
- a **street-scale PM2.5 surface** for Vijayawada (~330 m), the one city with several stations;
- **busy-road and quiet-street exposure factors** for walking and cycling;
- a **quiet-street route** candidate (GraphHopper profiles `foot_quiet`, `bike_quiet`);
- a **"Walk / cycle to school"** preset.

**What to expect:**
1. **Quiet streets lower PM2.5 only a little.** Most of the near-road excess is within a few
   tens of metres of the road; the literature finds little PM2.5 *mass* gradient.
2. **Time matters too.** A quieter route is often longer, and the extra minutes outside can
   outweigh the cleaner street, so the quiet route is not always the one with the least PM2.5
   breathed. The planner shows both, labelled as estimates.
3. **NO₂ and ultrafine particles may be different:** they fall off much faster away from roads,
   so quiet streets probably help more for them. We have no street-level NO₂ estimate to show
   it.

## 1. Sourced factors (only factors with a source are used)

| Finding | Source | Used how |
|---|---|---|
| Near busy roads, almost all traffic pollutants fall to background within **115–570 m** of the road edge. CO and some ultrafine-particle counts drop ≥ 50 % within 150 m. NO₂ and benzene decay steadily over the whole range. **PM mass shows "no trend with distance"** | Karner, Eisinger & Niemeier (2010), *Near-roadway air quality: synthesizing the findings from real-world data*, Environ. Sci. Technol. 44(14):5334–5344, abstract (via UC Davis ITS, itspubs.ucdavis.edu, publication 1419). 41 studies | Why we expect only a small PM2.5 benefit from quiet streets |
| The PM2.5 increment at US near-road monitors is about **0.5 µg/m³** (95 % CI 0.17–0.84; 72 monitors, 2017–18). Elsewhere ~1–1.2 µg/m³, about 5–10 % of PM2.5. It falls ~75 % between 5 m and 30 m from the road | Studies of the US EPA near-road network (e.g. *Influence of roadway emissions on near-road PM2.5: monitoring data analysis and implications*, Transp. Res. D, 2020), found via search; numbers as summarised there | Context: the ambient increment is finer than our ~330 m grid, so we add no road term to the surface |
| **On-road PM2.5** while walking in Delhi is **1.4 ×** the ambient level (cycling 1.1 ×, two-wheeler 1.3 ×, bus 1.2 ×, AC car 0.5 ×). Measured along an **8.3 km arterial road**; ambient measured in a green space or on a balcony | Goel et al. (2015), Atmos. Environ. 123:129–138 (our copy: `.cache/papers/goel2015/`) | The factor on **busy roads** |
| A quiet-street walking route in Auckland halved **ultrafine-particle** exposure against a busy arterial | IJERPH (2021) route-choice study (researchspace.auckland.ac.nz) | Context only: UFP, not PM2.5 |
| **Near industries:** no measured PM2.5-by-distance gradient for Indian plants. The one distance figure found is CREA's two-band ammonium sulfate (15 vs 6 µg/m³ within / beyond 10 km of coal plants): secondary and regional, not street scale | CREA analysis (as reported by autocarpro.in); other studies were confounded by other local sources | **No industry adjustment** (no usable sourced factor) |

**What we can't know at street level:**
- **No street-level measurements:** there's no sensor on each street, and only 4 active
  stations in Vijayawada.
- **No road-by-road PM2.5 factor for Indian streets:** Goel et al. measured on one kind of
  road, a busy arterial.
- **The quiet-street factor is our assumption:**
  - On quiet streets we assume **half** of the busy-road increment remains (walk 1.2 ×,
    cycle 1.05 ×).
  - Every result is also given at both ends: quiet streets at **ambient air** (1.0 ×), and
    quiet streets **as bad as busy roads**.
- **Unknown local sources:** traffic jams, burning, construction and cooking smoke are
  unknown.

## 2. City surface (~330 m)

**Code:** `pipeline/city_surface.py`, `backend/services/city_surface.py`,
`GET /api/v1/city-surface`.

**Which cities:** groups of ≥ 3 stations within 15 km of each other, active in the last
60 days.
- **Only Vijayawada qualifies:** Rajiv Gandhi Park, HB Colony, Rajiv Nagar, plus the
  Secretariat at Amaravati. Kanuru has been silent for more than 60 days.
- **Visakhapatnam:** one station in our data, so a finer surface would only repeat the state
  one.
- **Tirupati:** two stations, one of them up on the Tirumala hill. Not built either.

**Method:** a 0.003° grid (~330 m) over the stations' box plus 4 km.

  city(x) = state daily estimate(x) + Σ k_s(x)·r_s / (Σ k_s(x) + k0)

- `r_s` = the station's measured daily mean − the state estimate of its cell.
- `k_s = 1/(d² + 0.3²)` and `k0 = 1/3²` (d in km): near a station the correction is that
  station's residual; it fades to the state estimate beyond ~3 km.
- There is no road and no industry term (see §1).

**Do Vijayawada's stations differ predictably?** (Mar 2025 – Oct 2026, 552 days with ≥ 3
stations)
- **Systematic differences are small:** each station's ratio to the city's daily mean is
  1.08–1.11 for the city stations, and 0.73 for the Secretariat (Amaravati).
- **Day-to-day differences are larger** (17–22 %), and the long-run ratios are not stable over
  time.


The city correction **does not beat** the state estimate at a held-out station. The
comparison even favours the state estimate, which was built with that station's own data.

**What the surface does and doesn't do:**
- **It does:** follow the day's measurement near each station.
- **It doesn't:** know more than the state map between stations. The website says exactly
  this in the Layers box.
- **When it shows:** only with "Estimated PM2.5" on, from zoom 11, inside the city box.

**Routes:** inside the city box, a stretch's PM2.5 is the state value at the time you pass,
× city estimate ÷ state estimate.

## 3. Walking and cycling profiles

**Two new GraphHopper profiles:** `foot_quiet` and `bike_quiet`
(`routing/graphhopper/config.yml`).
- They are the built-in `foot.json` / `bike.json` plus `custom_models/quiet.json`.
- **Priority** × 0.3 on motorway / trunk / primary / secondary roads, × 0.7 on tertiary.
- This is only a preference used to *find* candidate routes. The planner still compares them
  by estimated exposure.

**Resources:**
- **Graph:** a new graph `graph-cache-v2` (1.4 GB on disk, against 1.1 GB before) with all
  five profiles in speed mode (contraction hierarchies).
- **Memory:** the router used ~5.8 GB of RAM in my test against ~2.1 GB for the old one. The
  PC has 62 GB.
- **Build:** 4.5 minutes for South India. No AP-only extract was needed.

**Busy road:** OSM `road_class` motorway, trunk, primary or secondary, taken from
GraphHopper's `road_class` details. Tertiary roads count as quiet, which may understate busy
roads in Vijayawada.

## 4. Exposure for walking and cycling

  exposure = Σ over stretches: PM2.5 at the time you pass × city factor × breathing factor × time

**Breathing factor:**
- busy road = Goel's factor (walk 1.4, cycle 1.1);
- quiet street = 1 + (Goel − 1) × 0.5 (walk 1.2, cycle 1.05).

**Also reported** with the quiet-street share at 0 (ambient) and 1 (as on busy roads):
`exposure_low` and `exposure_high`.

**Routes for walking and cycling:**
- **Fastest, balanced and cleanest:** chosen by exposure, as before.
- **New: the quiet-street route.** Leg by leg, the candidate with the least busy road among
  those taking at most 25 % (or 3 minutes) longer. It must avoid at least 0.1 km of busy road;
  otherwise the fastest route counts as the quiet one.

## 5. School-trip screens (English + Telugu)

- **"Walk / cycle to school" button** under the travel modes. It sets walking (or keeps
  cycling) and fills in Home → School if both are saved.
- **Saving:** "Save the start as Home" and "Save the destination as School", **saved on this
  device only** (`localStorage` key `airq.schoolTrip`).
- **Departure buttons:** 07:30, 08:00, 08:30, 13:00, 14:00, 15:00, 16:00. Each picks the next
  such time, IST.
- **Plain words,** for example: "**Quiet streets:** 5 min longer, avoids 0.5 km of busy road,
  ~17 % more PM2.5 breathed (estimate; 12–22 %)". When it's more, an extra line explains why:
  the extra minutes outweigh the cleaner air.
- **"Show it on the map"** draws the quiet route instead of the chosen one.
- **Busy-road stretches** of the shown route have a **red edge** on the map. The details give
  "Busy roads on this route: 0.6 km", the factors used, and "inside Vijayawada the PM2.5 is a
  street-scale estimate".

**Checks:**
- `npm run school-check`: phone + desktop, English + Telugu; screenshots in
  `.cache/screenshots/school/`.
- `tests/test_routing_city.py`.

## Limits

1. **The quiet-street factor is an assumption** (range 0–1 reported); a short measurement
   campaign with a portable PM2.5 / NO₂ monitor would replace it.
2. **No street-level NO₂.**
3. **Only Vijayawada has a city surface.** Visakhapatnam and Tirupati need more stations in
   our data (Visakhapatnam's other CPCB/APPCB stations are not in OpenAQ).
4. **Data:** OSM `road_class` can be wrong or missing, and times are GraphHopper's, without
   traffic or waiting at crossings.

## Running it

**Switch your router to the new graph** (it's already built and loads in seconds):

```bash
tmux kill-window -t airq:router
tmux new-window -d -t airq: -n router -c "$PWD" scripts/router.sh
```

Then restart the API window. Until the router is restarted, the planner still works, without
the quiet-street candidates.

**Refresh:**

```bash
.venv/bin/python -m pipeline.city_surface    # after pipeline.grid_pm25 (seconds); the hourly loop runs it
```
