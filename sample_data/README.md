# Sample data

A small cut of real data so the app starts without any API key or download:

- **8 stations:** Vijayawada (HB Colony, Rajiv Gandhi Park, Rajiv Nagar), Visakhapatnam (GVM
  Corporation), Rajamahendravaram, Tirupati (Tirumala), Anantapur and Nellore;
- **1–7 December 2026 (IST):** hourly concentrations with cleaning flags, hourly CPCB AQI,
  the daily PM2.5 map (rebuilt from these 8 stations), the Vijayawada street-scale surface,
  the station forecast and forecast wind issued at the end of the week, the CAMS model
  forecast, NASA FIRMS fires;
- the newest week of satellite data available then (Sentinel-5P / MODIS, late Oct – early Nov 2026);
- reference layers: industrial sites (OpenStreetMap + WRI), the place gazetteer (OSM), the
  stations' geography features, and the OpenStreetMap boundary of Andhra Pradesh.

The same week stands in for both the "history" and the "live" tables. News headlines,
trained models, raw API responses and logs are not included.

Load it with `scripts/load_sample_data.sh` (copies into `data/`, never overwrites). Because
the data is from a past week, the website shows it as "latest data: 7 Dec 2026" and marks
the feed as delayed; the CAMS fallback has nothing to show for today's date. Live data needs
an OpenAQ key and `scripts/live_loop.sh` (see [DATA.md](../DATA.md)).

Sources and licences: [DATA.md](../DATA.md). Made with `scripts/make_sample_data.py`.
