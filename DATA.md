# Data sources and attribution

AP Air Quality uses **only government and free data sources**. No paid air-quality API is used.
Every raw API response is stored untouched (with its fetch time) before cleaning; see
[docs/data_pipeline.md](docs/data_pipeline.md) for how the data flows.

## Sources

| Data | Source | Used for | Access | Licence / terms |
|---|---|---|---|---|
| Hourly pollutant concentrations (PM2.5, PM10, NO₂, SO₂, CO, O₃, …) of the AP monitoring stations | **Central Pollution Control Board (CPCB)** and **Andhra Pradesh Pollution Control Board (APPCB)**, via **[OpenAQ](https://openaq.org)** (v3 API + public archive) | station AQI, map, forecast, routes | free API key (`OPENAQ_API_KEY`) | OpenAQ [terms of use](https://openaq.org/about/terms/); data remain under the licence of the original provider. Live readings are **unvalidated** |
| Older station history | **CPCB Central Control Room portal** (airquality.cpcb.gov.in/ccr) | history before OpenAQ coverage | **manual download only**: the portal's robots.txt forbids automated access, so we never scrape it ([docs/cpcb_downloads.md](docs/cpcb_downloads.md)) | CPCB / Government of India |
| Weather history (ERA5 reanalysis) and weather forecasts | **[Open-Meteo](https://open-meteo.com)** (Historical Weather API, Forecast API) | forecast features, wind arrows | no key; free non-commercial tier, < 10,000 calls a day | **CC BY 4.0**: "Weather data by Open-Meteo.com"; ERA5: "Contains modified Copernicus Climate Change Service information" |
| Modelled PM2.5 / PM10 (CAMS global forecast) | **Copernicus Atmosphere Monitoring Service (CAMS)** via Open-Meteo Air Quality API | labelled fallback when station data is late (**never** shown as a measurement) | no key | **CC BY 4.0**: "Contains modified Copernicus Atmosphere Monitoring Service information 2026; neither the European Commission nor ECMWF is responsible for any use that may be made of the information it contains" |
| Active fires (VIIRS 375 m: NOAA-20, NOAA-21, Suomi NPP) | **[NASA FIRMS](https://firms.modaps.eosdis.nasa.gov)** | fire layer | free MAP_KEY (`FIRMS_MAP_KEY`) | NASA open data: "We acknowledge the use of data and/or imagery from NASA's Fire Information for Resource Management System (FIRMS), part of NASA's Earth Science Data and Information System (ESDIS)" |
| Satellite NO₂, SO₂, CO (Sentinel-5P TROPOMI) and aerosol optical depth (MODIS MAIAC MCD19A2) | **[Google Earth Engine](https://earthengine.google.com)** (noncommercial project) | satellite layer | Earth Engine login (`GEE_PROJECT_ID`) | "Contains modified Copernicus Sentinel data 2025–2026"; MODIS: NASA LP DAAC, no restrictions on re-use. Earth Engine [terms of service](https://earthengine.google.com/terms/) |
| Roads, land use, coastline, places, industrial sites, the AP boundary | **[OpenStreetMap](https://www.openstreetmap.org)** (Geofabrik "Southern Zone" extract; Nominatim for the state boundary) | routing (GraphHopper), geography features, industries layer, place names | download | **ODbL 1.0**: "© OpenStreetMap contributors". Databases derived from OSM (e.g. `sample_data/raw/boundaries/`, `industries.parquet`, `news_places.parquet`) are available under the ODbL |
| Power plant capacity, fuel, commissioning year | **WRI Global Power Plant Database v1.3.0** | industries layer | download | **CC BY 4.0** |
| Elevation | **Terrain Tiles on AWS Open Data** (Mapzen; SRTM, GMTED, ETOPO1) | station / cell elevation | no key | see the [Terrain Tiles attribution](https://github.com/tilezen/joerd/blob/master/docs/attribution.md) |
| Base map | **[OpenFreeMap](https://openfreemap.org)** / OpenMapTiles | website map | no key | © OpenMapTiles, © OpenStreetMap contributors |
| Address search | **[Photon](https://photon.komoot.io)** (komoot), proxied and cached by our API | trip planner | no key; keep requests reasonable | OpenStreetMap data (ODbL) |
| News headlines | The Hindu, The Hans India, Sakshi (RSS) and the **GDELT** DOC API | News page | no key | headlines and links belong to their publishers; only the headline, source, time and link are shown. **Not included** in the sample data. Google News RSS is not used (its terms forbid it) |

Routing uses **[GraphHopper](https://www.graphhopper.com/open-source/)** 11.1 (Apache 2.0) on the
OpenStreetMap extract (`scripts/router_setup.sh` downloads it).

## Sample data in this repository

`sample_data/` holds a small cut so the app starts without downloads
(see [sample_data/README.md](sample_data/README.md)): **8 stations, 1–7 December 2026**, plus
the derived layers for that week. It was made with `scripts/make_sample_data.py` from a full
installation. The licences above apply to it.

## Getting fresh data

```bash
cp .env.example .env                                   # add your OPENAQ_API_KEY (and others you use)
.venv/bin/python -m pipeline.openaq_stations           # AP stations in OpenAQ
.venv/bin/python -m pipeline.openaq_archive            # OpenAQ history (public archive, no key)
.venv/bin/python -m pipeline.cpcb_manual               # CPCB portal files you downloaded by hand (docs/cpcb_downloads.md)
.venv/bin/python -m pipeline.clean_history             # merged, cleaned history tables
.venv/bin/python -m pipeline.openaq_latest             # the newest readings (live tables)
.venv/bin/python -m pipeline.grid_pm25                 # daily PM2.5 map
.venv/bin/python -m pipeline.openmeteo_weather         # ERA5 weather (resumable, takes days within limits)
.venv/bin/python -m ml.features                        # station geography (needs the OSM extract)
.venv/bin/python -m pipeline.forecast_xgb --train      # train and run the station forecast
scripts/live_loop.sh                                   # then keep everything fresh every hour
```

Run `python -m <module> --help` for options. A full rebuild needs the API keys and takes
days (history downloads, ERA5 within Open-Meteo's daily limit). Keep within each source's limits: the scripts
already pace their requests (Open-Meteo budget ledger, polite retries, one request at a time).
