# Route planner v2: healthy routes for everyone (16 Oct 2026)

The Map page's **Routes** button opens a planner for any trip in and around Andhra Pradesh. It
is built mobile-first (a bottom sheet on phones) and replaces the station-to-station
prototype of 11 Oct (`docs/routing.md`), whose links and API still work.

## What a user can do

1. **Choose places** in three ways:
   - **Search as you type** in From / To. It suggests matching air-quality stations first,
     then addresses and places from the address search (Photon, OpenStreetMap).
   - **"Use my location"** (the target button beside From). This uses the phone's GPS, then
     names the place by reverse search ("My location: …").
   - **Tap the map**: a small menu offers *Start here*, *Add stop* or *Go here*. Tapping a
     station dot offers the station.
2. **Adjust**: drag the A / B / numbered pins on the map. The new spot is named by reverse
   search.
3. **Stops**: "+ Add stop" (up to 5) adds stops in between.
   - **Reorder** a stop by dragging its handle (mouse or finger), or with the arrow keys on
     the handle.
   - "−" removes a stop. "⇅ Swap" swaps start and destination.
4. **Travel mode**: Car (AC), Two-wheeler, Bus, Cycle or Walk (factors below).
5. **Departure**: "Leave now", or "Leave at…" a chosen IST time up to 7 days ahead.
6. **Results**: three cards (Fastest, Balanced, Cleanest) in plain words, for example
   "12 min longer, 18 % less pollution" or "Same roads as the fastest route".
   - The picked route is drawn on the map in the colour of the PM2.5 you pass through: the
     same scale as the estimated-PM2.5 surface.
   - Stretches outside AP are grey and labelled **"no estimate"**.
   - Tap another route's line to pick it.
7. **Results, short (27 Oct 2026):** each route shows only its time, distance and the %
   pollution against the fastest route. One link, **"ⓘ How is this calculated?"**, opens a
   3-line popup: the formula with the mode's factor, where the PM2.5 comes from (forecast
   or the daily estimate), and the roads' source. On phones, "More options" shows the λ
   slider for the balanced route.
8. **Best time to leave (27 Oct 2026):** found by itself once the routes are shown. It scans
   the next 24 hours every 30 minutes (`POST /api/v1/routes/best-time`). It shows up to 2
   times: the lowest-exposure departures, at least 3 hours apart, each saving at least 5 %
   against leaving now (`top` in the answer; `trips.top_departures`), for example
   "Best: 09:30 (−13 %) · Also good: 18:00 (−9 %)". If none qualifies, it says "Leaving now
   is fine". Tapping a time plans the trip for that time. The chat assistant's best-time
   tool returns the same times (`good_departures`). **Since 6 Nov 2026 this rests on the
   station forecast only:** a departure counts only if the forecast covers the whole trip,
   and with fewer than two such departures, or none starting now, there is no timing advice
   (`advice_available: false`). The typical daily cycle is too rough to time a trip by; it
   still fills route exposure estimates.
   **Since 21 Nov 2026 the planner always says something:** `no_advice_reason` gives why
   there is no advice (`no_forecast`: no current forecast; `trip_too_long`: the forecast ends
   before even leaving now would arrive, e.g. a 75 h walk; `too_few_departures`: it covers
   only one departure), shown with the forecast's end time; "Leaving now is fine" adds the
   best time found and its saving when under 5 %. The route list shows one row per distinct
   road ("Balanced = Cleanest"), each with time, km and PM2.5 dose (µg/m³·h), and a note when
   choices share a road: on 21 Nov 2026 only 3 of 105 AP city pairs had a second road and
   none a third (a flat PM2.5 map: the fastest road also breathes least).
9. **Places from the map (27 Oct 2026):** in Plan trip, the 1st map click or tap sets A
   (start), the 2nd B (destination), and further ones add stops before B (up to 5). An empty
   A or B is filled first. The boxes show the place name (reverse search). Drag a pin to
   move it; tap a pin to remove it (a stop goes; A or B becomes empty); **Clear** resets the
   places. Works with mouse, touch and the search boxes.
10. **Open in Google Maps** gives turn-by-turn navigation. **Share** sends or copies a link
   that restores the whole trip.

On phones the sheet has four sizes:
- **edit:** the places and options;
- **peek:** a summary line, the three cards, Google Maps and Share; it opens when routes
  arrive;
- **more:** all the details;
- **map:** one line, so the map is free.

The time bar is hidden while the planner is open: routes use the departure time, not the
time bar's day.

## How the data flows

```
website ──▶ our API ──▶ Photon (address search, cached)        GET /api/v1/geocode/search|reverse
        └─▶ our API ──▶ GraphHopper (local, roads per leg)      POST /api/v1/routes/plan
                     └─▶ PM2.5 at any cell and time:            POST /api/v1/routes/best-time
                         newest daily estimate × hour factor
                         (station forecast, or the typical daily cycle)
```

## Address search (Photon)

- **Why Photon:** public Nominatim's usage policy forbids autocomplete (search-as-you-type),
  so it is not used. Photon (komoot's public instance, `photon.komoot.io`) is built for it.
  Its terms: "You are welcome to use the API for your project as long as the number of
  requests stay in a reasonable limit. Extensive usage will be throttled or completely
  banned."
- **Proxied through our API** (`backend/services/geocode.py`), so the browser never calls
  Photon directly:
  - one clear User-Agent (`ap-air-quality/0.2 (open-source student project …)`, or `AIRQ_USER_AGENT`);
  - answers cached in memory for 24 h (2,000 entries), so the same text costs one request;
  - at most 4 requests a second to Photon;
  - the website waits **300 ms** after the last key press, needs **3 characters**, and keeps
    its own cache too.
- **Results:**
  - only from India, inside GraphHopper's map extract (South India), so every result can be
    routed;
  - biased to AP (`lat`/`lon`, `zoom` 7, `location_bias_scale` 0.2), or to the map's centre
    when zoomed in to zoom 8 or more.
- **Reverse search** (GPS, map taps, dragged pins): Photon's `/reverse` within 2 km; when it
  finds nothing, the place keeps its coordinates as its name.
- **Attribution** under the suggestions: "Search: Photon (komoot) · © OpenStreetMap
  contributors".
- **Heavier use** (a public launch): run our own Photon and set `AIRQ_PHOTON_URL`.

## "Use my location" needs HTTPS (or localhost)

Browsers give the GPS position only to a **secure context**:
- a page over **HTTPS**; or
- one opened as `localhost` / `127.0.0.1` on the same PC.

So it works on this PC (`http://127.0.0.1:5180`). On a phone it works only once the site is
served over HTTPS. Over plain `http://<server IP>:5180` the button explains that.
The browser also asks the user's permission first. If permission is refused, the panel says
so.

## Stops and alternative routes (GraphHopper)

- **GraphHopper takes several points** in one request (`point=` repeated), but its
  alternative routes do not. GraphHopper 11.1 answers
  `"Currently alternative routes work only with start and end point. You tried to use: 3 points"`
  (tested 16 Oct 2026). Its API documentation lists `alternative_route.max_paths`,
  `max_weight_factor` and `max_share_factor`, without that limit.
- **What we do:** every **leg** (A → stop 1 → … → B) gets its own candidates:
  - GraphHopper's alternatives (up to 3);
  - routes through via points beside the leg's middle (±0.15 and ±0.3 × its length, on AP's
    grid cells, for legs of 2 km or more);
  - near-duplicates and paths over 1.5 × the leg's fastest are dropped.
- The trip is chosen **leg by leg**, each leg starting when the previous one ends:
  - **fastest** = least time;
  - **cleanest** = least exposure;
  - **balanced** = least (1 − λ) × time / fastest trip time + λ × exposure / cleanest trip
    exposure.
- Both terms are sums over the legs, so the best choice per leg gives the best trip. The only
  coupling is through time: a slower leg 1 shifts the hours of leg 2. Legs are fetched in
  parallel and cached for 10 minutes, so the slider and the best-time scan cost no new
  GraphHopper requests.

## Exposure and the travel-mode factors

**Exposure of a route** = mode factor × Σ (PM2.5 at the time you pass a stretch × hours on
it), in µg/m³·h.
- It is the PM2.5 **breathed over the trip**, so time counts as well as air quality. A
  longer route wins only if its air is cleaner by more than the extra time.
- The 11 Oct prototype compared average concentrations. It favoured long detours that are
  not healthier.
- Consequence: on many trips the fastest road is also the cleanest. The cards then say "Same
  roads as the fastest route".

**Mode factor** = PM2.5 inside the vehicle (or on the road, for walking and cycling) ÷ PM2.5
at a fixed station nearby.
- **Source:** Goel R., Gani S., Guttikunda S. K., Wilson D., Tiwari G. (2015),
  *On-road PM2.5 pollution exposure in multiple transport microenvironments in Delhi*,
  Atmospheric Environment 123: 129–138, Fig. 3.
- **How it was measured:** 75 tours on an 8.3 km arterial road, January–May 2014, morning
  rush hour. AC cars had the air conditioning on recirculation.

| Mode in the planner | Factor | Goel et al. (2015) | GraphHopper profile, times |
|---|---|---|---|
| Car (AC on recirculation, windows closed) | **0.5** | AC car 0.5 | car |
| Two-wheeler | **1.3** | motorised two-wheeler 1.3 | car (road network and speeds of cars) |
| Bus | **1.2** | AC bus 1.2, open-windowed bus 1.2 | car (no stops or bus speeds) |
| Cycle | **1.1** | cycle 1.1 | bike |
| Walk | **1.4** | walk 1.4 | foot |

**Notes on the factors:**
1. **They come from Delhi.** Indian roads, traffic and vehicles; the closest published match
   for AP.
2. **Lower pollution, higher ratio.** The same paper finds the on-road / ambient ratio of open
   modes higher at lower ambient levels: 1.6 below 100 µg/m³, against 1.0 above 300. AP's
   PM2.5 (20–90 µg/m³) is far below Delhi's, so the open-mode factors here are conservative.
3. **No breathing rate.** The factors scale concentration only. Inhaled dose would also need
   the breathing rate: the paper uses 10 L/min sitting, 15 walking and 35 cycling, so
   walking and cycling would weigh 1.5 × and 3.5 × more.
4. **The factor never changes which route is cleanest within one mode.** It multiplies every
   route of that mode equally. It changes the numbers shown ("you breathe about …") and lets
   modes be compared.

## PM2.5 at the time you pass (`backend/services/pm25_time.py`)

**PM2.5(cell, t) = newest daily estimate (cell) × hour factor (cell, t)**, on the H3 grid of
the estimated-PM2.5 layer (`pipeline/grid_pm25.py`). The hour factor comes from one of two
sources.

1. **Station forecast** (`pipeline/forecast_xgb.py`), where it covers t:
   - each station's PM2.5 at the issue hour (observed) and its forecasts 6, 12 and 24 h later,
     divided by its mean on the estimate's day;
   - spread to the cells by inverse distance (as the map's forecast preview);
   - interpolated linearly in time (each value stands for the middle of its hour).
   - It covers about 25 hours from the newest data.
2. **Typical daily cycle** (`pipeline/pm25_cycle.py` → `data/processed/pm25_cycle.parquet`),
   everywhere else:
   - each station's usual ratio of an IST hour to the day's mean in that month (2016–2026),
     spread the same way and scaled to keep the daily level;
   - a station-month needs 20 days of data; otherwise the station's whole-year profile (60
     days), else the statewide one;
   - smoothed over neighbouring hours;
   - on 16 Oct: 172 station-month profiles, 46 whole-year, 22 statewide;
   - the amplitude is about ±15 % around the daily mean. October, statewide: highest after
     midnight (1.16), lowest in the late afternoon (0.92). Stations differ: Visakhapatnam
     peaks around midday.

**Outside the grid** (outside AP) there is **no estimate**. Those stretches count at the
mean of the AP cells at that time (so leaving AP never looks cleaner), and the map and the
card say so ("38 km outside AP: no estimate").

**While the CPCB feed is paused** (since 13 Oct), the forecast covers only past hours. Every
trip then uses the estimate of 13 Oct with the typical daily cycle, and the planner says so.
There is then no best time to leave (since 6 Nov 2026).

## Google Maps link and share link

**Google Maps** uses the public directions URL: `https://www.google.com/maps/dir/?api=1`.
It needs no API key, and the free-tier question does not arise.
- **Parameters:** `origin`, `destination`, `waypoints` (separated by `|`) and `travelmode`
  (driving, two-wheeler, bicycling, walking; buses: transit).
- **Waypoints:** our stops, plus **shaping points** where the chosen route runs more than
  1 km from the fastest one for at least 3 km (the middle of each such stretch, the longest
  first). They keep Google on the same roads.
- **Limits:**
  - at most 8 waypoints. Google allows 9, but only 3 in mobile browsers; the app keeps all,
    and the panel says so when more than 3 are sent;
  - for buses Google shows its own bus and train options and ignores waypoints, so none are
    sent;
  - Google may still pick another road between two points.

**Share** sends the page's link (the phone's share sheet, or the clipboard on a PC). The link
holds the whole trip:

```
/map?route=1&from=16.50620,80.64800&fromName=Vijayawada&stop=17.00050,81.80400,Rajamahendravaram
    &to=17.68690,83.21970&toName=Visakhapatnam&mode=two_wheeler&lambda=0.5
    &depart=2026-10-17T03:30:00.000Z&pick=balanced
```

**Old links of the station planner still open:** `?route=1&from=3409493&to=5628&mode=car&lambda=0.7`.
Station ids become those stations' places, and `mode=bike` becomes cycle. A station picked
as the start or the destination is written back as its id.

## API

| Endpoint | What it does |
|---|---|
| `GET /api/v1/geocode/search?q=&lat=&lon=&zoom=&limit=6` | Places for the text typed (≥ 3 characters; 422 otherwise; 503 if Photon fails) |
| `GET /api/v1/geocode/reverse?lat=&lon=` | The address at a point, or `null` |
| `POST /api/v1/routes/plan` | `{points: [{lat, lon, label?}] (2–7), mode, lambda, depart?}` → `fastest`, `balanced`, `cleanest` |
| `POST /api/v1/routes/best-time` | Same body plus `hours` (≤ 48) and `step_minutes`: exposure of each route per departure, and the best |

**What `/routes/plan` returns:** each route has:
- `time_minutes`, `distance_km`;
- `exposure` (µg/m³·h), `mean_pm25`, `breathed_pm25`;
- `no_estimate_km` and `no_estimate_share`, `forecast_share`;
- `arrive_utc`, `same_as`;
- `legs` (with arrival times), `polyline`;
- `runs`: stretches with their PM2.5 and its source (forecast, typical, none);
- `google_waypoints`.

The plan also carries `mode_factor`, `base_date` and the forecast's time span.

**Errors:**
- 422 for a point outside the routing area (South India), the same point twice in a row, or
  a departure out of range;
- 404 when there is no road near a point; the answer's `detail.point` tells which, and the
  planner marks that box;
- 503 when GraphHopper is not running.

**The station-to-station API stays as it was:** `POST /api/v1/routes` (station ids, `date`)
and `GET /api/v1/routes` (coordinates, `date`). The routing scans in `docs/routing.md`, which
compare past days such as 29 Jan, use these.

## Tests

- `tests/test_trips.py`: PM2.5 at any time (cycle, forecast interpolation, outside AP), the
  typical-cycle levels, leg-by-leg choice, the hour changing the cleanest road, the best
  time, point errors, shaping points and the API.
- `tests/test_geocode.py`: the Photon proxy (bias, box, country filter, deduplication,
  cache, spacing of requests, errors, API).
- `cd frontend && npm run routes-check` (site, API and GraphHopper running; address search
  faked). It checks, on phone and desktop:
  - search with pauses and the sheet sizes;
  - GPS start;
  - the map tap menu;
  - stops reordered by keyboard and by drag;
  - the mode factor;
  - the Google Maps link, best time, and restoring a share link.
  - It saves screenshots to `.cache/screenshots/routes-v2/`.

**Check on 16 Oct (newest PM2.5: 13 Oct, typical cycle):**
- **Vijayawada → Rajamahendravaram → Visakhapatnam, car:** 340 km, 5 h 05 min, planned in
  0.6 s (12 candidate roads). All three routes are the same roads.
- **Tirupati → Chittoor:** the balanced and cleanest routes take another road, 1.2 % less
  exposure for 12 s more. They get one Google Maps shaping point.
- **Best time to leave (two-wheeler):** about 15:20 IST the next afternoon, 29 % less than
  leaving at 23:20 (typical cycle; no forecast).

## Limits

1. **PM2.5:** the daily estimate is smooth (about 6 km cells from ~20 stations), so roads a
   few km apart see similar values. Near-road increments and traffic are not modelled;
   in-vehicle factors partly stand in for them.
2. **No forecast while the feed is paused:** the typical daily cycle stands in, so the "best
   time" reflects the typical day, not the coming weather.
3. **Times:** GraphHopper, without traffic. Two-wheelers and buses drive on car roads at car
   speeds; bus stops are not counted.
4. **Outside AP: no estimate.** Those stretches count at the AP average.
5. **Photon's public instance:** fair use only, and no guarantee of availability. A public
   launch needs our own instance.
6. **GPS needs HTTPS** (or localhost).
7. **Google Maps** may choose other roads between the waypoints. Mobile browsers keep 3
   waypoints. Bus mode opens Google's transit directions.
8. **No past days in the planner:** routes use the departure time, not a day on the time bar
   (that was the prototype's way of showing a winter day). Past days remain possible through
   the station-to-station API.
