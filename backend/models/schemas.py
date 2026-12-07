"""Response models: the API contract the frontend relies on.

Times are UTC (ISO 8601, "Z"). Hours are IST clock hours; `time_utc` labels an hour by
its START (hh:30 UTC = hh:00 IST), as in the data: an hourly value covers
(time_utc, time_utc + 1 h], and the AQI at time_utc uses data up to `until_utc` =
time_utc + 1 h. Concentrations are µg/m³, CO mg/m³.
"""

import datetime as dt
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

StationStatus = Literal["active", "stale", "no_data"]


class AqiPoint(BaseModel):
    time_utc: datetime
    until_utc: datetime
    aqi: int | None
    aqi_display: str | None = Field(description='The AQI as text; "500+" above 500')
    category: str | None
    prominent: str | None = Field(description="Pollutant with the highest sub-index")
    reason: str | None = Field(description="Why aqi is empty: no_pm, lt_3_pollutants")


class Station(BaseModel):
    id: int
    name: str
    station: str
    city: str
    lat: float
    lon: float
    status: StationStatus = Field(
        description="From the newest reading: active = at most `stale_after_hours` older "
        "than the newest reading of any station, stale = older, no_data = no reading"
    )
    first_hour_utc: datetime | None
    last_reading_utc: datetime | None
    latest: AqiPoint | None = Field(description="Newest hour with an AQI")
    aqi_current: bool = Field(
        description="`latest` is the station's current AQI: the station is active and that "
        "AQI ends at most `stale_after_hours` before the newest reading of any station. A "
        "reporting station can lack one: a 24-h AQI needs 16 hours of data"
    )


class StationList(BaseModel):
    reference_utc: datetime | None = Field(
        description="Newest hour with an AQI at any station (the latest hour of the map)"
    )
    stale_after_hours: int
    stations: list[Station]


class Status(BaseModel):
    now_utc: datetime
    latest_data_utc: datetime | None = Field(
        description="Newest 15-min reading (its end)"
    )
    latest_data_age_hours: float | None
    feed_delayed: bool
    stations_active: int
    stations_stale: int
    notice: str | None
    source: str


class Series(BaseModel):
    station_id: int
    start_utc: datetime
    end_utc: datetime
    times_utc: list[datetime] = Field(description="Every hour from start to end")
    units: dict[str, str]
    values: dict[str, list[float | None]] = Field(
        description="Hourly concentrations used for the AQI; null = missing or flagged"
    )
    aqi: list[int | None]
    sub_index: dict[str, list[float | None]]
    prominent: list[str | None]


class StationAqi(BaseModel):
    id: int
    aqi: int | None
    aqi_display: str | None
    category: str | None
    prominent: str | None


class AqiAt(BaseModel):
    time_utc: datetime
    until_utc: datetime
    stations: list[StationAqi]


class AqiFrames(BaseModel):
    start_utc: datetime
    end_utc: datetime
    times_utc: list[datetime]
    station_ids: list[int]
    aqi: list[list[int | None]] = Field(
        description="aqi[i][j]: station_ids[i], times_utc[j]"
    )


class GridCells(BaseModel):
    h3_resolution: int
    h3: list[str] = Field(description="H3 cell ids; the order of every grid array")
    boundary: list[list[list[float]]] = Field(
        description="Each cell's outline as [lon, lat] points"
    )


class GridDay(BaseModel):
    date: dt.date = Field(description="IST date of the daily mean")
    n_stations: int
    pm25: list[float] = Field(description="Estimated daily mean PM2.5 (µg/m³) per cell")
    category: list[int] = Field(
        description="CPCB category of the value as a PM2.5 sub-index (index in categories)"
    )
    far: list[bool] = Field(
        description="Cell more than far_km from the nearest station"
    )


class GridDays(BaseModel):
    method: str
    far_km: float
    min_stations: int
    categories: list[str]
    first_date: dt.date = Field(description="First day with a grid")
    last_date: dt.date = Field(description="Last day with a grid")
    days: list[GridDay] = Field(description="Days in the window that have a grid")


TravelMode = Literal["car", "bike", "walk"]


class RouteRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    origin: int = Field(alias="from", description="Station id to start from")
    destination: int = Field(alias="to", description="Station id to go to")
    mode: TravelMode = "car"
    lam: float = Field(
        0.5,
        alias="lambda",
        ge=0,
        le=1,
        description="Trade-off: 0 = fastest, 1 = cleanest",
    )
    date: dt.date | None = Field(
        None, description="IST day whose estimated PM2.5 is used; default: the newest"
    )


class Route(BaseModel):
    time_minutes: float
    exposure_index: float = Field(
        description="Distance-weighted mean estimated PM2.5 along the route (µg/m³)"
    )
    distance_km: float
    mean_pm25: float = Field(description="Mean estimated PM2.5 along the path (µg/m³)")
    polyline: list[list[float]] = Field(description="[lon, lat] points")


class RouteSet(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    origin: int = Field(alias="from")
    destination: int = Field(alias="to")
    mode: TravelMode
    lam: float = Field(alias="lambda")
    date: dt.date = Field(description="Day of the PM2.5 estimate used")
    note: str
    fastest: Route
    cleanest: Route
    balanced: Route


class StationForecast(BaseModel):
    station_id: int
    pm25_forecast: float = Field(
        description="Forecast PM2.5 for the valid hour (µg/m³)"
    )
    pm25_now: float | None = Field(description="PM2.5 in the issue hour (µg/m³)")
    category: str = Field(
        description="CPCB category of the forecast as a PM2.5 sub-index"
    )
    wind_speed: float | None = Field(
        description="Forecast wind speed at the valid hour (m/s)"
    )
    wind_direction: float | None = Field(
        description="Direction the wind comes from (°)"
    )
    wind_to: float | None = Field(
        description="Direction the wind blows towards (°): the arrow"
    )


class ForecastSet(BaseModel):
    horizon_h: int
    issued_utc: datetime = Field(
        description="Hour label of the newest data used (its start)"
    )
    data_until_utc: datetime
    valid_utc: datetime = Field(
        description="Hour label of the forecast hour (its start)"
    )
    valid_until_utc: datetime
    model: str
    weather_source: str
    stations: list[StationForecast] = Field(
        description="Stations with data at the issue hour"
    )


IndustryType = Literal[
    "coal_power", "gas_power", "other_power", "steel", "cement", "refinery", "fertilizer",
    "chemical_pharma", "metal_alloy", "port", "brick_kiln", "industrial_estate",
    "wastewater", "other_industry", "solar", "wind", "hydro",
]  # fmt: skip


class IndustrySite(BaseModel):
    osm_id: str = Field(description="OSM object: n/w/r + id")
    type: IndustryType
    tier: int | None = Field(
        description="1 major, 2 medium / estates, 3 small; None for renewables"
    )
    renewable: bool = Field(description="Solar, wind or hydro: own map switch")
    name: str | None
    operator: str | None
    capacity_mw: float | None = Field(description="Power plants: electrical capacity")
    fuel: str | None
    status: str | None = Field(
        description="construction, disused, listed_operating_2021 (WRI) or None (unknown)"
    )
    commissioning_year: int | None
    product: str | None
    lat: float
    lon: float
    area_km2: float = Field(description="Mapped area; 0 for a point")
    sources: dict[str, str] = Field(description="Where each field comes from")
    pm25: float | None = Field(
        description="Estimated daily PM2.5 of the site's hexagon"
    )
    category: str | None = Field(description="CPCB category of that PM2.5 (sub-index)")
    nearest_station_id: int
    nearest_station_km: float
    no2_ratio: float | None = Field(
        description="Satellite NO2 of the site's hexagon (12-month mean) / AP mean"
    )
    cluster_id: str | None


class IndustryCluster(BaseModel):
    cluster_id: str
    family: Literal[
        "coal_power", "gas_power", "steel_metal", "cement", "chemical", "port"
    ]
    n_sites: int
    types: list[str]
    lat: float
    lon: float
    town: str = Field(description="Nearest city or town to the cluster's centre")
    town_km: float
    outline: list[list[float]] = Field(description="[lon, lat] ring")
    site_ids: list[str]


class IndustrySet(BaseModel):
    date: dt.date | None = Field(description="Day of the PM2.5 estimate (IST)")
    sites: list[IndustrySite]
    clusters: list[IndustryCluster]


class CitySurface(BaseModel):
    city: str
    date: dt.date
    lat0: float = Field(description="South-west corner of the grid")
    lon0: float
    step: float = Field(description="Cell size in degrees (~330 m)")
    nx: int
    ny: int
    values: list[float | None] = Field(
        description="Estimated daily PM2.5, row-major from the south-west (ny rows of nx)"
    )
    n_stations: int = Field(description="City stations with data that day")


class CitySurfaceSet(BaseModel):
    note: str
    cities: list[CitySurface]


class Heatmap(BaseModel):
    date: dt.date = Field(
        description="IST day of the estimate (forecast: of the base estimate)"
    )
    kind: Literal["estimate", "forecast"] = "estimate"
    horizon_h: int | None = Field(
        None, description="Forecast: hours after the newest data"
    )
    valid_utc: datetime | None = Field(
        None, description="Forecast: the hour label it is for"
    )
    method: str
    estimate: str = Field(description="How the underlying cell estimate was made")
    satellite_day: dt.date | None = Field(
        None,
        description="The estimate uses stations + satellite: the newest satellite day used",
    )
    weather_forecast: bool = Field(
        False,
        description="The estimate used archived forecast weather (ERA5 not out yet)",
    )
    n_stations: int
    west: float
    south: float
    east: float
    north: float
    width: int
    height: int
    pm25_min: float
    pm25_max: float
    pm25: str = Field(
        description="base64 uint8, row-major from the north-west: 0 outside AP, "
        "else 1 + PM2.5 (µg/m³, clipped at 250)"
    )
    far: str = Field(description="base64 uint8: 1 = more than 50 km from a station")
    first_date: dt.date
    last_date: dt.date


class TrendSeries(BaseModel):
    key: str
    name: str
    values: list[float | None]


class Trend(BaseModel):
    by: Literal["all", "city", "station"]
    freq: Literal["day", "week", "month"]
    min_hours: int = Field(description="Valid hours needed for a station-day to count")
    labels: list[dt.date] = Field(description="Start of each day, week or month (IST)")
    series: list[TrendSeries]


class CompletenessStation(BaseModel):
    id: int
    city: str
    station: str
    first_day: dt.date | None
    pct_period: float | None = Field(
        description="Mean daily % in the period (since start)"
    )
    pct_since_start: float = Field(description="% of all hours since the first one")
    daily: list[int | None] = Field(
        description="% of the day's 24 h valid; null before start"
    )


class Completeness(BaseModel):
    start: dt.date
    end: dt.date
    days: int
    stations: list[CompletenessStation]


class OutlierStation(BaseModel):
    id: int
    city: str
    station: str
    hours: int
    counts: dict[str, int]


class Outliers(BaseModel):
    parameter: str
    flags: list[str]
    invalid: list[str] = Field(description="Flags that make an hour invalid (not used)")
    descriptions: dict[str, str]
    stations: list[OutlierStation]


class WindValue(BaseModel):
    speed: float = Field(description="m/s at 10 m")
    direction: float = Field(description="Degrees the wind comes FROM (meteorological)")


class StationWindNow(WindValue):
    station_id: int


class WindField(BaseModel):
    mode: Literal["hour", "day", "forecast"]
    time_utc: datetime | None = Field(
        description="Hour label (hour and forecast modes)"
    )
    date: dt.date | None = Field(
        description="IST day (day mode: vector mean of its hours)"
    )
    horizon_h: int | None
    source: str
    n_sources: dict[str, int] = Field(description="Input points by kind and source")
    step_deg: float
    lat: list[float]
    lon: list[float]
    speed: list[float]
    direction: list[float]
    mean: WindValue | None = Field(description="Vector mean over AP")
    stations: list[StationWindNow]


class StationForecastWind(WindValue):
    horizon_h: int
    valid_utc: datetime


class StationWind(BaseModel):
    station_id: int
    current: WindValue | None
    forecast: list[StationForecastWind]


class StationsWind(BaseModel):
    issued_utc: datetime = Field(description="Newest data hour (the forecasts' start)")
    current_source: str
    stations: list[StationWind]


class PointRouteSet(BaseModel):
    """Routes between two coordinates (GET /routes), with the one asked for in `route`."""

    origin: list[float] = Field(description="[lat, lon]")
    destination: list[float] = Field(description="[lat, lon]")
    mode: TravelMode
    lam: float = Field(description="λ used for the balanced route")
    date: dt.date = Field(description="Day of the PM2.5 estimate used")
    weights: Literal["fastest", "cleanest", "balanced"]
    route: Route = Field(description="The route chosen by `weights`")
    fastest: Route
    cleanest: Route
    balanced: Route
    candidates: int = Field(description="Distinct candidate paths compared")
    note: str


class Place(BaseModel):
    """A place from the address search (Photon, OpenStreetMap data)."""

    name: str
    detail: str = Field(description="Street, area, city and state, as far as known")
    lat: float
    lon: float
    kind: str | None = Field(None, description="OSM type, e.g. city, village, hospital")


# ------------------------------------------------------------ route planner (v2): trips

TripMode = Literal["car", "two_wheeler", "bus", "walk", "cycle"]
RouteKind = Literal["fastest", "balanced", "cleanest"]


class TripPoint(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    label: str | None = Field(None, max_length=200, description="Shown name (optional)")


class TripRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    points: list[TripPoint] = Field(
        min_length=2, max_length=7, description="From, up to 5 stops, to"
    )
    mode: TripMode = "car"
    lam: float = Field(
        0.5, alias="lambda", ge=0, le=1, description="0 = fastest, 1 = cleanest"
    )
    depart: dt.datetime | None = Field(
        None, description="Departure (UTC); default now; up to 7 days ahead"
    )


class TripRun(BaseModel):
    """A stretch of the route in one grid cell (or outside the grid)."""

    start: int = Field(description="First polyline index")
    end: int = Field(description="Last polyline index")
    pm25: float | None = Field(
        description="Outdoor PM2.5 when you pass (µg/m³); null = no estimate"
    )
    source: Literal["forecast", "typical", "none"]


class TripLeg(BaseModel):
    time_minutes: float
    distance_km: float
    exposure: float
    arrive_utc: dt.datetime


class TripRoute(BaseModel):
    time_minutes: float
    distance_km: float
    exposure: float = Field(
        description="PM2.5 breathed over the trip: mode factor x Σ PM2.5 x hours (µg/m³·h)"
    )
    mean_pm25: float = Field(description="Outdoor PM2.5 averaged over the travel time")
    breathed_pm25: float = Field(description="mean_pm25 x the mode factor")
    no_estimate_km: float = Field(
        description="Distance outside the PM2.5 grid (no estimate)"
    )
    no_estimate_share: float = Field(
        description="Share of the travel time without estimate"
    )
    forecast_share: float = Field(
        description="Share of the travel time using the forecast"
    )
    arrive_utc: dt.datetime
    same_as: RouteKind | None = Field(None, description="Same roads as this route")
    legs: list[TripLeg]
    polyline: list[list[float]] = Field(description="[lon, lat] points")
    runs: list[TripRun]
    google_waypoints: list[list[float]] = Field(
        description="[lat, lon] points in order (stops + shaping points) for Google Maps"
    )
    busy_km: float = Field(
        0.0,
        description="Distance on busy roads (OSM motorway, trunk, primary, secondary)",
    )
    busy: list[list[int]] = Field(
        default_factory=list,
        description="[start, end] polyline index ranges on busy roads",
    )
    city_km: float = Field(0.0, description="Distance on a street-scale city surface")
    exposure_low: float | None = Field(
        None, description="Walk/cycle: exposure if quiet streets had ambient air"
    )
    exposure_high: float | None = Field(
        None,
        description="Walk/cycle: exposure if quiet streets were as bad as busy roads",
    )


class TripPlan(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: TripMode
    mode_factor: float = Field(description="In-vehicle / outdoor PM2.5 for this mode")
    lam: float = Field(alias="lambda")
    depart_utc: dt.datetime
    base_date: dt.date = Field(description="Day of the PM2.5 estimate used")
    satellite_day: dt.date | None = Field(
        None,
        description="The estimate uses stations + satellite: the newest satellite day used",
    )
    weather_forecast: bool = Field(
        False,
        description="The estimate used archived forecast weather (ERA5 not out yet)",
    )
    typical_cycle: bool = Field(
        description="Typical daily cycle applied where no forecast"
    )
    forecast_issued_utc: dt.datetime | None
    forecast_until_utc: dt.datetime | None
    candidates: int = Field(description="Distinct road paths compared, over all legs")
    street_level: bool = Field(
        False,
        description="Walk/cycle: busy roads and quiet streets get different factors",
    )
    quiet_factor: float | None = Field(
        None,
        description="Walk/cycle: the factor used on quiet streets (central assumption)",
    )
    quiet: TripRoute | None = Field(
        None, description="Walk/cycle: the route with the least busy road (leg by leg)"
    )
    fastest: TripRoute
    balanced: TripRoute
    cleanest: TripRoute
    note: str


class BestTimeRequest(TripRequest):
    hours: int = Field(24, ge=1, le=48)
    step_minutes: int = Field(30, ge=15, le=120)


class DepartureScore(BaseModel):
    depart_utc: dt.datetime
    fastest: float = Field(description="Exposure of the fastest route (µg/m³·h)")
    balanced: float
    cleanest: float
    forecast_share: float


class BestDeparture(BaseModel):
    kind: RouteKind
    depart_utc: dt.datetime
    exposure: float
    saving_pct: float = Field(
        description="Less exposure than leaving at the first time (%)"
    )


class BestTimes(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    mode: TripMode
    lam: float = Field(alias="lambda")
    start_utc: dt.datetime
    step_minutes: int
    advice_available: bool = Field(
        description="False: no forecast covers this trip now, so no timing advice (options, best and top are empty)"
    )
    no_advice_reason: (
        Literal["no_forecast", "trip_too_long", "too_few_departures"] | None
    ) = Field(
        None,
        description="Why there is no advice: no current forecast; the forecast ends before "
        "even leaving now could arrive; or it covers only one departure",
    )
    options: list[DepartureScore] = Field(
        description="Departures whose whole trip the station forecast covers"
    )
    best: list[BestDeparture]
    top: list[BestDeparture] = Field(
        default_factory=list,
        description="Per route kind, up to 2 best departures: lowest exposure, at least "
        "3 h apart, each saving >= 5 % against leaving at the first time (none: leaving now is fine)",
    )
    base_date: dt.date
    satellite_day: dt.date | None = None
    weather_forecast: bool = False
    forecast_until_utc: dt.datetime | None


class CamsStation(BaseModel):
    station_id: int
    pm25: float = Field(
        description="CAMS PM2.5 corrected to this station (µg/m³), a model"
    )
    pm25_raw: float = Field(description="CAMS PM2.5 as forecast (µg/m³)")
    pm10_raw: float | None


class CamsSet(BaseModel):
    """CAMS model PM2.5 at the stations for one IST hour: never a measurement."""

    time_utc: dt.datetime = Field(description="Hour label (start of the IST hour)")
    until_utc: dt.datetime
    fetched_utc: dt.datetime = Field(
        description="When the CAMS forecast was downloaded"
    )
    corrected: bool
    label: str
    credit: str
    stations: list[CamsStation]


class NewsItem(BaseModel):
    """One line of the News & Updates page: an update from our data, or a news headline."""

    id: str
    type: Literal["news", "update"]
    category: Literal["feed", "aqi", "station", "fire", "forecast", "news"]
    title: str
    detail: str | None = Field(
        None, description="Updates only; news shows only the headline"
    )
    time_utc: dt.datetime
    source: str
    link: str | None = Field(None, description="News: the publisher's article")
    place: str | None
    district: str | None
    lat: float | None
    lon: float | None
    template: str | None = Field(
        None, description="Updates: the website's text template (upd.<template>.*)"
    )
    params: dict[str, str] = Field(
        default_factory=dict, description="Values for the template (*_utc: ISO times)"
    )


class NewsSet(BaseModel):
    now_utc: dt.datetime
    items: list[NewsItem]
    districts: list[str] = Field(description="AP districts, for the filter")


# ------------------------------------------------------------ "Ask AP Air" (docs/assistant.md)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=4000)


class ChatLocation(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    label: str | None = Field(None, max_length=120)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=30)
    lang: Literal["en", "te"] = "en"
    location: ChatLocation | None = None


class ChatResponse(BaseModel):
    answer: str
    cards: list[dict] = Field(
        description="AQI, forecast, route, best time, news, station cards, from the tools"
    )
    sources: list[str] = Field(description="Knowledge-base documents the answer used")
    tool_calls: list[dict]
    data_notes: list[str] = Field(
        description="E.g. the station feed is paused since ..."
    )
    numbers_checked: bool = Field(
        description="False: some numbers were not in the data and were removed"
    )
    model: str
    seconds: float
    tokens_in: int
    tokens_out: int
