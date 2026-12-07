# Healthy routes on real roads (11 Oct 2026)

> **Since 16 Oct 2026 the website uses the route planner v2** (any places, stops, travel
> modes, PM2.5 at the time you pass): `docs/routing_v2.md`. The station-to-station API below
> stays, and the scans on this page use it.

Routes between places that trade travel time against
PM2.5 exposure, now on the real road network.
- **API:** `POST /api/v1/routes`;
- **Code:** `backend/services/routes.py`;
- **Router:** a local GraphHopper server (`scripts/router.sh`);
- **Website:** the "Routes" button.

## Routing server (GraphHopper)

- **Software:** GraphHopper 11.1 (open source, Apache 2.0), the pre-built web JAR.
- **Java:** GraphHopper 11 needs Java ≥ 17 and the PC has Java 11, so a Java 21 runtime
  (Eclipse Temurin) lives in the project at `.cache/jdk/`. Nothing is installed system-wide.
- **Map data:** OpenStreetMap, Geofabrik's India "Southern Zone" extract of 9 Oct 2026
  (`data/raw/osm/southern-zone-261009.osm.pbf`, 558 MB, MD5 checked). Geofabrik has no
  AP-only extract; this one covers AP and its neighbours. © OpenStreetMap contributors,
  ODbL.
- **Profiles:** `car`, `bike` (bicycle) and `foot`, GraphHopper's built-in custom models,
  without elevation. All three use speed mode (contraction hierarchies); alternative
  routes still work.
- **Config:** `routing/graphhopper/config.yml`. The graph is written to
  `data/processed/graphhopper/`. The import (2.5 million road nodes) and the speed-mode
  preparation for the three profiles take about 2½ minutes on this PC; later starts load
  the graph in seconds. Heap: 12 GB (`GH_HEAP`).
- **Address:** 127.0.0.1:8020 (admin port 8021), this PC only.

```bash
scripts/router_setup.sh                       # one-time downloads (Java 21, GraphHopper JAR, OSM), checksums verified
tmux new-window -d -t airq: -n router -c "$PWD" scripts/router.sh   # start
tmux kill-window -t airq:router               # stop
```

Log: `data/logs/graphhopper.log`. After a new OSM file, delete
`data/processed/graphhopper/graph-cache` so the next start imports it again.

**Check (11 Oct 2026):** Vijayawada (16.5062, 80.6480) → Visakhapatnam (17.6869, 83.2197),
car: 336.8 km, 5 h 00 min, in 80 ms. Alternatives: 337, 342 and 349 km. The point
(13.1939, 80.6357) is in the Bay of Bengal off Chennai, so GraphHopper answers "Cannot find
point".

## How a route is chosen

**Request:** `{"from": <station id>, "to": <station id>, "mode": "car" | "bike" | "walk",
"lambda": 0–1, "date": "YYYY-MM-DD" (optional)}`.

**Answer:** `fastest`, `balanced` and `cleanest`. Each has `time_minutes`,
`exposure_index`, `distance_km`, `mean_pm25` and `polyline` ([lon, lat] points).

1. **Candidates** (all real road paths from GraphHopper; profile car, bike or foot):
   - GraphHopper's alternative routes (up to 3);
   - routes through a via point beside the middle of the trip, 0.15 or 0.3 × the
     straight-line distance to either side. Only via points on AP's land cells are used;
     via points with no road nearby are skipped.
   - Near-duplicates (distance and time within 0.5 %) and paths more than 1.5 × slower
     than the fastest are dropped.
2. **Pollution** under every path segment: the estimated daily PM2.5 of the H3 cell under
   the segment's middle (`pipeline/grid_pm25.py`, the hexagon layer). The day is the one on
   the time bar, or the newest day with an estimate; outside the grid, the day's mean.
3. **Scores:**
   - `exposure_index` = Σ PM2.5 × segment length / total length (µg/m³): the PM2.5
     averaged over the route's length;
   - `mean_pm25` = the same averaged over travel time, using GraphHopper's time per
     segment. It weighs slow stretches (towns) more, and is nearly the same here.
4. **Choice:**
   - **fastest:** least time;
   - **cleanest:** least `exposure_index`;
   - **balanced:** least (1 − λ) × time / fastest time + λ × exposure / cleanest
     exposure. λ is the slider.

One request makes up to 5 GraphHopper queries and takes 0.3–0.5 s.

## Limits

1. **Pollution:** daily IDW of the station data, uncertain far from stations (see
   `docs/map_method.md`). This station-to-station API uses the daily value; the planner v2
   uses PM2.5 at the time you pass.
2. **Times:** GraphHopper's estimates from road class and speed limits, with no traffic. The
   bicycle profile is a bicycle, not a motor two-wheeler.
3. **Endpoints are stations** in this API; the planner v2 takes any place.
