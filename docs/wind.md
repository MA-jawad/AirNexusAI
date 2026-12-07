# Wind vectors on the map (11 Oct 2026)

The **"Wind vectors"** switch on the Map page (layers box, off by default) draws the 10-m
wind over AP, so you can see where the air, and the pollution in it, is carried.

**Arrows:**
- Large arrows beside the stations; small arrows on a grid, about 55 km apart at the
  statewide view, 22 km from zoom 7.5 and 11 km from zoom 9. (Showing grid arrows only
  above zoom 8 would leave two or three on screen, too few to see the flow.)
- They point where the air goes. A wind "from the north" points down, the usual
  meteorological convention for the name and the direction.
- Colour by speed, light slate = calm to near black = 6 m/s and above. Hover an arrow for
  "Wind from NE at 3.2 m/s".
- The box shows the mean wind over AP and the hour.

**Which hour:**
- **Current view:** the hour on the time bar (latest: the newest data hour).
- **Forecast view (6/12/24 h):** the forecast wind at the forecast hour, which then also
  replaces the small forecast arrows beside the stations.

## Data (`pipeline/wind.py`)

1. **ERA5 (Open-Meteo):** the 20 stations (complete to about 5 days ago) and the 0.25° grid
   points (only 10 of 277 so far; that fetch finishes around 21 Oct 2026).
2. **The forecast model's wind** (`pipeline.forecast_xgb`, with each forecast): the stations
   plus a 0.5° grid over AP (55 points), from 2 days before to 2 days after the newest data.
   It is used for forecast hours and for recent hours ERA5 does not have yet. The extra
   call weighs about 60 in the Open-Meteo budget.

For an hour, ERA5 is used if it has the hour, else the forecast model. The u and v components
are interpolated by inverse distance (power 2, 8 nearest points) onto a 0.05° grid of AP
(5,513 points). Until the ERA5 grid is complete, past hours rest on the 20 stations alone, so
the field is smooth between them: it shows the large-scale flow, not local winds.

## API

- `GET /api/v1/grid/wind?time=` (an hour), `?date=` (IST day: vector mean of its hours) or
  `?horizon=6|12|24` (forecast). It returns the grid (lat, lon, speed, direction), the mean
  over AP, the station winds and which sources were used.
- `GET /api/v1/stations/wind`: each station's wind at the newest data hour and 6/12/24 h
  later.

![Map forecast view with wind](screenshots/map_forecast.png)
