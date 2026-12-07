# Simple site for everyone (17 Oct 2026)

**Goal:** make the website simple for the general public, and move the expert pages into
"Explore". Mobile first, English and Telugu.

## 1. Pages and navigation

**Top level: five pages.**

| Page | Address | What it is |
|---|---|---|
| Home | `/` | Headline, quick stats, map preview, CAMS card when the data is old, health advice, section cards (the page from before this redesign) |
| Map | `/map` | AQI dots, the smooth PM2.5 surface and the legend; expert layers behind "More layers" |
| Plan trip | `/trip` | The route planner, open (the map behind it) |
| News | `/news` | News & Updates, as before |
| Explore | `/explore` | The expert pages, one card each |

**How it looks:**
- **Wider screens (≥ 768 px):** the five pages sit in the top bar, with the language and theme
  buttons.
- **Phones:** the top bar keeps the logo, the language and the theme buttons. The five pages
  are in a bottom bar with icons, always in reach of the thumb.

**Explore holds:**

| Card | Address |
|---|---|
| Forecast details | `/explore/forecast` |
| Visualization (3D) | `/explore/visualization` |
| Data Explorer | `/explore/data` |
| Industries & satellite (new) | `/explore/industries` |
| About & methods | `/explore/about` |

Each Explore page has a "← Explore" link on top (not the full-screen 3D view).

**Old links keep working** (they redirect, keeping the rest of the link):

| Old | New |
|---|---|
| `/forecast` | `/explore/forecast` |
| `/visualization?…` | `/explore/visualization?…` |
| `/about` | `/explore/about` |
| `/?station=…`, `/?route=1…`, `/?view=…` | `/map?…` (as before) |
| `/map?route=1&from=…` (shared trips) | unchanged |
| `/explore` | now the Explore page; the Data Explorer is its third card (`/explore/data`) |

`/explore` is the one old address that now shows something else: the user asked for the
name "Explore" for the hub. The Data Explorer is one tap away.

## 2. Home: the previous page, restored (17 Oct, evening)

The first version of this redesign had a new Home ("Air near you": a place saved on the
device, a big AQI card, the next 24 hours, big buttons). The developer preferred the
previous Home, so it is back exactly as it was before the UX v2 commit:
- the headline;
- the quick stats (active stations, average AQI, last update);
- the map preview;
- the CAMS card when the data is old (removed later the same evening, see below);
- the health advice;
- the section cards.

Only its links changed:

| Link | Was | Now |
|---|---|---|
| "View full map & plan a clean route" | `/map` | `/trip` |
| "See the forecast" and the Forecast card | `/forecast` | `/explore/forecast` |
| Data Explorer card | `/explore` | `/explore/data` |

**Later the same evening:** the "◆ Model estimate (CAMS)" card was removed from Home (the Map
keeps the CAMS diamonds and note). While the feed is old, the health advice on Home is based on
the CAMS level and says so in one line, e.g. "Based on the CAMS model estimate, not a
measurement: about 37 µg/m³ PM2.5 (station average), Satisfactory." The "Live updates paused"
strip stays.

The "Air near you" code (`lib/place.ts`, its texts) was deleted. `GET /api/v1/cams?time=`
stays in the API (tested; the assistant may use it).
Before/after screenshots: `.cache/screenshots/home-restore/`.

## 3. Map: simple by default

**Always shown:**
- the station AQI dots;
- the AQI legend;
- the smooth estimated PM2.5 surface with its colour scale;
- the view switch (now / forecast 6, 12, 24 h) and the time bar;
- the CAMS note while the feed is old (on phones one line: the label and the hour).

**"More layers" (one button on the PM2.5 row; shows how many are on):**
- Industries (with their legend and the renewables switch);
- Wind vectors;
- FIRMS fires;
- Satellite data (NO₂, SO₂, CO, aerosols);
- **Street-level PM2.5** (Vijayawada, when zoomed in). Before, it switched on by itself
  when zooming in; now it is an expert layer you turn on;
- links to the 3D view and to "What these layers show" (Explore → Industries & satellite).

**Links can switch layers on:** `/map?layers=industries` (also `wind`, `fires`,
`satellite`, `street`, comma-separated) opens the map with "More layers" open and those
layers on. The Industries & satellite page uses this for its "Show on the map" buttons.

## 4. Explore → Industries & satellite (new page)

- **What the industries layer shows:** types, tiers and clusters, with the current counts and
  the list of clusters from the API.
- **Sources:** OSM (ODbL), WRI (CC BY 4.0), and "may be incomplete".
- **What the satellite layers mean:** a column of air, not breathing height; clouds leave
  gaps. Also what the FIRMS fire detections show.
- **Buttons** open the map with the layer on.

## 5. Two small fixes found on the way

- **Telugu time bar** showed "IST" without the hour, and the forecast switch showed a whole
  date. Both cut the time out of a date text at ", ", and Telugu dates have no comma. They
  now use a time-only format.

## 6. Less text (27 Oct 2026)

**Goal:** show only what users need. Explanations sit behind a small **ⓘ**
(`components/Info.tsx`: a popup next to the button, closed by Esc, a tap elsewhere or
scrolling), in English and Telugu.

**Route results:**
- **Shown:** the routes (time, distance, % pollution against the fastest) and the best
  time(s) to leave.
- **Behind ⓘ:** "ⓘ How is this calculated?" opens a 3-line popup.
- **Removed from the results:** the PM2.5 paragraphs, the colour scale, the health advice,
  the Google Maps note (now the link's tooltip) and the credits (now in the popup).

**Map panels:**
- **AQI legend:** a colour strip; ▼ shows the category names only, with an ⓘ for the rest.
- **CAMS note:** one line, "◆ Model estimate (CAMS), not a measurement" with an ⓘ.
- **Layers:** each layer has at most one short line, with its details behind an ⓘ.
- **Notes:** the "stations + satellite" note stays one visible line.
- **Old texts:** wind, fire and satellite notes that were only in English are now in
  `strings.ts`.

**Other pages:**
- **Health advice:** a short label for sensitive groups; the CPCB impact text, who counts
  as sensitive and the sources go behind ⓘ. "General guidance, not medical advice" stays
  visible.
- **Home, News, Forecast, Data Explorer, Industries & satellite, About, 3D view:** intros
  and section notes go behind an ⓘ next to the heading.
- **Kept in full:** the Privacy & Terms page (legal text), the About page's Attribution
  section (the licences require visible credit), and the News list itself (headlines and
  our updates are the content).

**Wording fixed on the way:** texts that said the map uses weather and land use or XGBoost
now say it is a distance-weighted estimate (the map is IDW, `docs/map_method.md`).

**Check:** `npm run text-check` (`frontend/scripts/text-check.mjs`):
- **Where:** every page, English and Telugu, 360 px phone and desktop, with a planned trip
  (phone: all options open) and a station panel.
- **Rule:** no visible paragraph over 140 characters outside ⓘ popups.
- **Exempt:** the parts marked `data-exempt-text`.
- **Report:** `-- --report --limit=100` lists shorter ones too.
- **Before:** about 30 long paragraphs per language and view. **After:** none.

## Checks

**`npm run ux-check`** (new, `frontend/scripts/ux-check.mjs`). It runs in English and Telugu,
on a 360 px phone and a 1280 px desktop, and checks:
- **Home:** the headline, quick stats, map preview, CAMS card and health advice are there,
  and its links point to the new addresses (none to old ones).
- **Phone:** a bottom bar with five pages.
- **Layout:** nothing cut off, no sideways scroll, no unfilled `{name}`.
- **Map:** simple by default; "More layers" shows the expert layers.
- **Plan trip:** opens the planner; `/trip?school=1` opens the school preset.
- **Explore:** lists 5 pages; each opens with a way back.
- **Old addresses:** redirect; `/map?layers=industries` switches the layer on.

Screenshots: `.cache/screenshots/ux/`.

**Updated for the new layout:**
- `i18n-check`: adds Plan trip, Explore and Industries & satellite, and uses the new
  Forecast address;
- `industries-check` and `school-check`: open "More layers"; the school check also switches
  on the street-level layer.

`routes-check` is unchanged.

**Result on 17 Oct:**
- the ux, routes, i18n, industries and school checks: all passed;
- Python tests: all passed (`tests/test_cams.py` covers `/cams?time=`).

## Code

**Changed:**
- `frontend/src/Layout.tsx`: top bar and bottom bar;
- `frontend/src/main.tsx`: routes and redirects;
- `pages/HomePage.tsx`: the previous page, with new links;
- `pages/ExploreHub.tsx` and `pages/IndustriesInfoPage.tsx`: new;
- `components/LayersPanel.tsx`: "More layers";
- `pages/MapPage.tsx`: `/trip`, `?layers=`, `?school=1`, the street-level switch;
- `components/RoutePlanner.tsx`: the school preset on start;
- `components/CamsNote.tsx`: shorter on phones;
- `lib/time.ts`: the `time` format;
- `backend/api/routes.py`: `/cams?time=`.

**Texts:** `i18n/strings.ts` (`nav.*`, `explore.*`, `info.*`, `layers.more…`).
