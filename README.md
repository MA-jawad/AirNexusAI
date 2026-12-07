# AP Air Quality

**A live air-pollution map, PM2.5 forecast and healthy-route planner for Andhra Pradesh, India: on the web, on phones and on Telegram.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![React 19](https://img.shields.io/badge/web-React%2019%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)
![PWA](https://img.shields.io/badge/mobile-PWA-5A0FC8?logo=pwa&logoColor=white)
[![Issues](https://img.shields.io/badge/questions-GitHub%20Issues-181717?logo=github)](https://github.com/MA-jawad/AirNexusAI/issues)

![Demo: home, live map, time bar, forecast, trip planner, chat, Telugu](docs/media/demo.gif)

▶️ Full demo video: coming soon · 📑 [Product slides (PDF)](docs/deck/product_demo_dec01.pdf)

Andhra Pradesh has only about 20 government air-quality stations for 50 million people. Most
towns have no station nearby, so people cannot see the air where they live or travel. AP Air
Quality collects the stations' data every hour, cleans it, estimates the air between stations,
forecasts the next 24 hours, and suggests cleaner routes and better times to travel. Anyone can
ask about it in plain English, on the website or on Telegram.

## Screenshots

| Home | Live map | Forecast on the map |
|---|---|---|
| ![Home page with the average AQI and health advice](docs/screenshots/home.png) | ![Map with station AQI and the estimated PM2.5 between stations](docs/screenshots/map_stations.png) | ![Map forecast view with wind arrows](docs/screenshots/map_forecast.png) |
| **Plan a trip: compare routes** | **Ask AP Air (chat)** | **3D view over time** |
| ![Trip planner comparing the fastest and cleanest routes](docs/screenshots/trip_compare.png) | ![Chat answer with an AQI card and a source line](docs/screenshots/chat.png) | ![3D extruded PM2.5 surface](docs/screenshots/viz_3d.png) |

| Phone (English) | Phone (తెలుగు) | Trip on a phone | Telegram bot |
|---|---|---|---|
| ![Phone home page](docs/screenshots/phone_home_en.png) | ![Phone map in Telugu](docs/screenshots/phone_map_te.png) | ![Phone trip planner](docs/screenshots/phone_trip_en.png) | ![Telegram bot commands and a reply](docs/screenshots/telegram_card.png) |

## Features

- **Air now:** station AQI (CPCB National AQI) on a live map, the newest update time, and simple health advice for each AQI level.
- **Between stations:** a daily PM2.5 estimate over the whole state on ~6 km hexagons, drawn as a smooth surface; faint where no station is near.
- **Over time:** a time bar to go back hour by hour or play the past days, and a 3D view where height = PM2.5.
- **Forecast:** PM2.5 at every station 6, 12 and 24 hours ahead, with forecast wind arrows on the map.
- **Healthy trips:** any places, up to 5 stops, by car (AC), two-wheeler, bus, cycle or walk; fastest vs cleanest vs balanced route, the PM2.5 you would breathe, and the **best time to leave**. Open in Google Maps or share.
- **Walk / cycle to school:** quiet-street routes and a street-scale PM2.5 surface for Vijayawada.
- **More layers:** wind, NASA fires, satellite NO₂ / SO₂ / CO / aerosols, and industrial sites with clusters.
- **News & updates:** updates from our own data plus regional headlines, with a hotspot map.
- **Ask AP Air:** a chat assistant that answers from our live data and sourced notes; every number is checked against the data, and answers carry a source line.
- **Telegram bot:** `/air <place>`, `/route A to B`, share your location, or ask anything.
- **For everyone:** English and Telugu (one tap), built for phones, installable as an app (PWA), light and dark theme.
- **Runs itself:** an hourly pipeline, a watchdog that restarts what stops and sends alerts, and a start-on-boot setup.

## Architecture

```mermaid
flowchart LR
  subgraph SRC["Data sources"]
    A["CPCB / APPCB stations<br/>via OpenAQ"]
    B["Open-Meteo<br/>ERA5 + weather forecast"]
    C["CAMS model<br/>via Open-Meteo"]
    D["NASA FIRMS fires"]
    E["Sentinel-5P / MODIS<br/>Google Earth Engine"]
    G["News RSS / GDELT"]
  end
  OSM["OpenStreetMap roads"]

  subgraph PIPE["Hourly pipeline (scripts/live_loop.sh)"]
    P1["Fetch + keep raw responses"] --> P2["Clean + flag<br/>CPCB AQI"]
  end

  SRC --> P1
  P2 --> S[("Parquet tables<br/>data/processed")]
  S --> M["Daily map<br/>IDW + smooth surface"]
  S --> FC["XGBoost forecast<br/>6 / 12 / 24 h"]
  OSM --> R["GraphHopper<br/>routing + exposure"]
  S --> API["FastAPI<br/>/api/v1"]
  M --> API
  FC --> API
  R --> API
  API --> W["React PWA<br/>website + phones"]
  API --> CH["Ask AP Air<br/>local LLM + tools"]
  CH --> W
  CH --> T["Telegram bot"]
```

## How we handle the data

- **Every hour** (`scripts/live_loop.sh`) the pipeline asks OpenAQ for the newest readings of every Andhra Pradesh station. Each API response is saved untouched with its fetch time before anything else happens.
- **Cleaning** (`pipeline/clean_openaq.py`): readings are put into IST clock hours like CPCB does, wrong units are fixed per sensor, impossible values are dropped, and suspicious hours are **flagged, never deleted**: out of range, stuck instrument, spike, known faulty period, PM2.5 above PM10. Then the CPCB National AQI is computed (`pipeline/aqi.py`).
- **Storage:** simple Parquet tables in `data/processed/` (history + live), read with pandas and DuckDB, so no database server is needed. Older history comes from the OpenAQ archive and CPCB portal files downloaded by hand.
- **After each update** the daily map, the Vijayawada street-scale surface and the forecasts are rebuilt; fires, the CAMS model, news and satellite data are refreshed on their own schedules.
- **Fallbacks:** if the station feed is late, the website says how old the data is and, after 3 hours, shows the CAMS model estimate, always labelled "Model estimate (CAMS), not a measurement". If one station's detailed data fails, its latest value fills only empty hours and is kept out of the map and models. A failed step never stops the loop; the next run catches up. A **watchdog** checks everything every 10 minutes, restarts what stopped and sends a Telegram alert.

More: [docs/data_pipeline.md](docs/data_pipeline.md), [DATA.md](DATA.md) (sources and attribution).

## Forecasting

- One **XGBoost** model per horizon (6, 12 and 24 hours), shared by all stations.
- Inputs: the past 24 hours of PM2.5 at the station, the past day of weather (temperature, humidity, wind, boundary layer height, pressure, rain), the hour, day and season of the target time, and the station's surroundings (elevation, distance to the coast, how built-up the area is).
- Trained on station history from 2022 with ERA5 weather; live forecasts use Open-Meteo's weather forecast. Every hour a new forecast is issued from the newest data.
- The **map between stations** is a daily inverse-distance-weighted estimate of the stations' daily means (`pipeline/grid_pm25.py`), drawn smoothly with kriging for display.

More: [docs/forecast.md](docs/forecast.md), [docs/map_method.md](docs/map_method.md).

## Healthy routing

- Roads come from **GraphHopper** running locally on OpenStreetMap (car, bike, foot and quiet-street profiles).
- For each route the planner estimates the **PM2.5 you breathe**: the pollution at each place **at the time you pass it** (daily map × station forecast, or the typical daily cycle) × time spent there × a **travel-mode factor** (inside a car with AC you breathe less outside air than on a two-wheeler or on foot; factors from published on-road measurements).
- It shows the **fastest**, **cleanest** and **balanced** route, with a slider for how much extra time is OK.
- **Best time to leave:** departures in the next hours are compared using the station forecast; advice is given only when the forecast covers the whole trip.
- Address search (Photon), GPS, map taps, up to 5 stops, Google Maps and share links.

More: [docs/routing_v2.md](docs/routing_v2.md), [docs/routing_city.md](docs/routing_city.md).

## Chatbot and Telegram bot

- **Ask AP Air** runs an open model (**Qwen3 8B**) on our own **Ollama** server, so questions are not sent to an outside AI service.
- The model calls **tools on our own services**: find a place, air now, forecast, health advice, plan a route, best time to leave, news, stations, and search in a small sourced knowledge base.
- **Number check:** every number in an answer must appear in the tool results, the cited notes or the question; otherwise the answer is rewritten or the number is removed. Health answers always end with "General guidance, not medical advice."
- The **Telegram bot** uses the same assistant, plus `/air <place>`, `/route A to B`, shared locations, per-user rate limits and a short-lived log without names.

More: [docs/assistant.md](docs/assistant.md), [docs/telegram.md](docs/telegram.md).

## Tech stack

| Part | Built with |
|---|---|
| Website (web + phones) | React 19, TypeScript, Vite, Tailwind CSS, MapLibre GL, deck.gl, react-router; installable PWA; English + Telugu |
| API | Python 3.12, FastAPI, Uvicorn, Pydantic |
| Data | pandas, PyArrow / Parquet, DuckDB, H3 hexagons |
| Map and forecast | IDW, PyKrige (display surface), XGBoost, scikit-learn |
| Routing | GraphHopper 11.1 (Java 21) on OpenStreetMap, Photon geocoding |
| Assistant | Ollama (Qwen3 8B + bge-m3 embeddings), tool calling, BM25 / embedding search |
| Bot | Telegram Bot API (long polling) |
| Operations | Bash, tmux, cron, a Python watchdog with Telegram alerts |
| Tests | pytest, Playwright page checks, ruff |

## Quick start

Needs Linux or macOS with Python 3.12. Python packages and Node.js go into the project's `.venv` (nothing system-wide).

```bash
# 0. Get the code
git clone https://github.com/MA-jawad/AirNexusAI.git
cd AirNexusAI

# 1. Python environment
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. Settings (all optional for the sample data; add keys for live data)
cp .env.example .env

# 3. Sample data: 8 stations, 1–7 Dec 2026 (copied into data/)
scripts/load_sample_data.sh

# 4. API on http://127.0.0.1:8010 (interactive docs at /docs)
.venv/bin/python -m backend

# 5. Website on http://127.0.0.1:5180 (in a second terminal)
VIRTUAL_ENV=$PWD/.venv .venv/bin/nodeenv -p --node=24.21.0   # once: Node.js 24 into .venv
source .venv/bin/activate
cd frontend && npm ci && npx vite
```

`scripts/dev.sh` starts the API and the website together in tmux.

**Optional parts:**
- **Routing:** `scripts/router_setup.sh` downloads Java 21, GraphHopper and the OpenStreetMap extract into the project; `scripts/router.sh` starts the router (the first start builds the road graph, ~12 GB RAM).
- **Chat assistant:** put Ollama's Linux release in `.cache/ollama/`, then `scripts/llm.sh` and `scripts/llm.sh pull qwen3:8b` and `scripts/llm.sh pull bge-m3` (a GPU helps). Or point `AIRQ_OLLAMA_URL` at any Ollama server.
- **Telegram bot:** create a bot with @BotFather, put `TELEGRAM_BOT_TOKEN` in `.env`, run `scripts/telegram.sh`.
- **Live data:** add `OPENAQ_API_KEY` to `.env` and run `scripts/live_loop.sh` (see [DATA.md](DATA.md) for the full data rebuild).
- **Everything at once:** `scripts/start_all.sh` (tmux), `scripts/stop_all.sh`, and `scripts/install_cron.sh` for start-on-boot plus the watchdog ([docs/operations.md](docs/operations.md)).

## Project structure

```
backend/        FastAPI app: api/ (routes), services/ (air quality, map, forecast, trips,
                geocoding, news, assistant/), bots/telegram.py, ops.py (health checks, watchdog)
pipeline/       data jobs: OpenAQ live + archive, CPCB files, cleaning, AQI, daily map,
                forecast, CAMS, Open-Meteo weather, FIRMS fires, Earth Engine satellite, news
ml/             features (geography), forecast features, IDW
routing/        GraphHopper config and the quiet-street custom model
frontend/       React + TypeScript PWA (pages, components, i18n strings, page checks)
scripts/        start/stop, live loop, router, LLM server, Telegram bot, watchdog, sample data
sample_data/    a small real-data sample so the app starts without keys
tests/          pytest suite (no network, no GPU)
docs/           design notes, screenshots, product slides
```

## Tests

```bash
.venv/bin/python -m pytest              # backend, pipeline, assistant, bot: no network or GPU needed
.venv/bin/ruff check .                  # lint
source .venv/bin/activate && cd frontend && npm run build   # type check + production build
```

The website also has Playwright page checks (`npm run browsers` once, then e.g. `npm run i18n-check`, `npm run text-check`); they expect the API and website running on ports 8011 / 5181 (`SESSION=airq-test API_PORT=8011 WEB_PORT=5181 scripts/dev.sh`).

## Authors

- **M. A. Jawad Ali Khan** (123AD0046)
- **Tushar Venket Challa** (123AD0024)

SIC AI-course project. Questions, bug reports and corrections: [GitHub Issues](https://github.com/MA-jawad/AirNexusAI/issues).

## Acknowledgement

Part of our final-year project at IIITDM Kurnool under the guidance of Prof. Sathya Babu Korra.

Data: CPCB / APPCB via OpenAQ, Open-Meteo (ERA5, CAMS; Copernicus), NASA FIRMS, Google Earth Engine (Copernicus Sentinel-5P, MODIS), OpenStreetMap contributors (ODbL), WRI Global Power Plant Database. Full list and required credits: [DATA.md](DATA.md).

## License

[MIT](LICENSE) © 2026 M. A. Jawad Ali Khan and Tushar Venket Challa. Data keeps its own licences ([DATA.md](DATA.md)).
