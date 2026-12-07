# FAQ for "Ask AP Air" (draft)

> **Draft.** The assistant uses this file as part of its knowledge base (`docs/assistant.md`)
> and cites it as "faq.md". Numbers here come from our docs and official sources.

## What is PM2.5?

PM2.5 means particles in the air smaller than 2.5 micrometres, about 30 times thinner than a
hair. They go deep into the lungs and into the blood, so they are the pollutant most linked
to health effects. They come from vehicles, burning (crop residue, waste, wood), industry,
power plants, construction dust and chemical reactions in the air. They are measured in
micrograms per cubic metre (µg/m³). The Indian 24-hour standard for PM2.5 is 60 µg/m³.

## What is the AQI?

The Air Quality Index (AQI) turns several pollutants into one number from 0 to 500. We use
the CPCB National AQI: each pollutant (PM2.5, PM10, NO₂, SO₂, CO, O₃) gets a sub-index from its
24-hour average (8-hour for CO and O₃); the AQI is the highest sub-index, and at least three
pollutants, including PM2.5 or PM10, must be measured. The categories are Good (0–50),
Satisfactory (51–100), Moderate (101–200), Poor (201–300), Very Poor (301–400) and Severe
(401–500). Details: docs/aqi_method.md.

## Why is the AQI different from the PM2.5 number?

The AQI is a 24-hour index over several pollutants; the PM2.5 number we show next to it is
the latest hour's concentration. A short spike changes the hourly PM2.5 quickly but the
24-hour AQI slowly.

## Where does the data come from?

From the continuous air-quality stations of the Andhra Pradesh Pollution Control Board
(APPCB) and the Central Pollution Control Board (CPCB): the history from the CPCB portal
(downloaded by hand, as its terms require) and the live data through OpenAQ. Weather comes
from ERA5 (Open-Meteo). The map between stations is our estimate. While the live feed is
paused, the website shows the CAMS model (Copernicus) instead, labelled "Model estimate
(CAMS), not a measurement".

## How many stations are there, and where?

About 20 station records in 15 cities; 19 are live. Six are in the Vijayawada–Guntur–
Amaravati area and two in Tirupati. Prakasam district, Vizianagaram, the agency (tribal)
areas and most of Rayalaseema have no station. Use the station tool for the current list.

## How is the PM2.5 between stations estimated?

Each day, by inverse-distance weighting of the stations' daily values: nearer stations count
more. Far from stations (more than 50 km) the estimate is uncertain; the map draws it faint
there. Details: docs/map_method.md.

## How good is the forecast?

The station forecast (XGBoost, 6–24 hours ahead) learns from the past day of PM2.5 and
weather at each station, so it follows the usual daily and seasonal ups and downs. Sudden
local spikes (burning, traffic jams, festivals) are mostly not foreseeable, so treat it as a
guide, not a promise. Details: docs/forecast.md.

## What does "Model estimate (CAMS), not a measurement" mean?

When the newest station reading is more than 3 hours old, we show the CAMS global model
(Copernicus Atmosphere Monitoring Service, about 45 km grid) at the stations, corrected to
each station's past measurements. It is a model, not a measurement, and less accurate than
the stations.

## Is the data live?

The stations report every 15 minutes and our system fetches them every hour. The CPCB →
OpenAQ feed sometimes pauses for days; the website then says "Live updates paused" with the
time of the newest data.

## How does the healthy route work?

The route planner compares real roads (OpenStreetMap, GraphHopper): the fastest route, the
cleanest one (least PM2.5 breathed) and a balance. PM2.5 breathed = PM2.5 when you pass ×
time × a factor for the travel mode (closed car with AC 0.5, bus 1.2, two-wheeler 1.3, cycle
1.1, walking 1.4; Goel et al. 2015). At state scale the cleanest route usually saves only a
few percent. Details: docs/routing_v2.md.

## Should children walk to school on quiet streets?

In our five Vijayawada tests the quiet-street route avoided busy roads but took a few minutes
longer, and in PM2.5 terms the longer time outside outweighed the cleaner air: the fastest
route was also the cleanest. Quiet streets may still be better for NO₂ and for traffic
safety, which we cannot measure. Details: docs/routing_city.md.

## What is the "best time to leave"?

It compares the same trip leaving every 30 minutes over the next 24 hours, for as far as the
station forecast covers the whole trip. Without a forecast we give no best time to leave: the
typical daily cycle was not good enough for this advice.

## Is it safe to exercise outside?

It depends on the AQI category: in Good or Satisfactory air outdoor exercise is fine for most
people; from Moderate up, people with asthma, heart or lung disease, children and older
adults should take it easier, and from Poor up everyone should reduce long or hard outdoor
exercise. This is general guidance, not medical advice; ask a doctor about your own health.

## Do masks help?

A well-fitting N95 mask reduces the fine particles you breathe; cloth and surgical masks do
little against PM2.5. General guidance, not medical advice.

## Why is my town not on the map?

Only towns with a station have measurements. Elsewhere the map shows our estimate, which is
less certain far from stations. The nearest station may be tens of kilometres away.

## What do the industry icons show?

Industrial sites from OpenStreetMap by type (power plants, steel, cement, chemical/pharma,
ports...), with power-plant capacity from the WRI database. They show where large sources
are; they are not measurements, and the list may be incomplete. Details: docs/industries.md.

## Who made this?

A student project by M. A. Jawad Ali Khan and Tushar Venket Challa (SIC AI course), part of
their final-year project at IIITDM Kurnool under the guidance of Prof. Sathya Babu Korra. It
maps and forecasts air pollution in Andhra Pradesh; the code is open source (MIT licence).

## What can this assistant do?

Tell you the air quality now and the forecast for a place in Andhra Pradesh, give general
health advice, plan routes with less PM2.5, find the best time to leave, show news and
station information, and explain how the data and methods work. It only answers questions
about air quality and this website.
