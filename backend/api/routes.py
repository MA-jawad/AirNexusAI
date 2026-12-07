"""HTTP endpoints, mounted under /api/v1. They only call AirQualityService."""

import datetime as dt
from datetime import datetime
from typing import Annotated

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.config import Settings
from backend.models.schemas import (
    AqiAt,
    AqiFrames,
    BestTimeRequest,
    BestTimes,
    CamsSet,
    ChatRequest,
    ChatResponse,
    CitySurface,
    CitySurfaceSet,
    Completeness,
    ForecastSet,
    GridCells,
    GridDays,
    Heatmap,
    IndustrySet,
    NewsSet,
    Outliers,
    Place,
    PointRouteSet,
    RouteRequest,
    RouteSet,
    Series,
    StationList,
    StationsWind,
    Status,
    Trend,
    TripPlan,
    TripRequest,
    WindField,
)
from backend.services.air_quality import AirQualityService
from backend.services.assistant import texts as assistant_texts
from backend.services.assistant.llm import AssistantBusy, AssistantUnavailable
from backend.services.cams import CamsService, CamsUnavailable
from backend.services.explore import ExploreService, ExploreUnavailable
from backend.services.forecast import ForecastRepository, ForecastUnavailable
from backend.services.geocode import ROUTING_BBOX, GeocodeService, GeocodeUnavailable
from backend.services.grid import GridRepository, GridUnavailable, grid_days
from backend.services.heatmap import HeatmapService
from backend.services.industries import IndustriesRepository, IndustriesUnavailable
from backend.services.news import NewsService
from backend.services.routes import (
    NOTE,
    RouteNotFound,
    RouterUnavailable,
    RouteService,
    to_route,
)
from backend.services.satellite import (
    FiresRepository,
    LayerUnavailable,
    SatelliteRepository,
)
from backend.services.trips import TripPointError, TripService
from backend.services.wind import WindService, WindUnavailable

CITY_NOTE = (
    "An estimate: the state's daily PM2.5 estimate corrected towards each city station's "
    "measurement near it (docs/routing_city.md). Between stations it is no more reliable "
    "than the state estimate; no road or industry term."
)

router = APIRouter()


def get_service(request: Request) -> AirQualityService:
    return request.app.state.service


Service = Annotated[AirQualityService, Depends(get_service)]


def get_grid(request: Request) -> GridRepository:
    return request.app.state.grid


Grid = Annotated[GridRepository, Depends(get_grid)]


def get_forecast(request: Request) -> ForecastRepository:
    return request.app.state.forecast


Forecast = Annotated[ForecastRepository, Depends(get_forecast)]


def get_explore(request: Request) -> ExploreService:
    return request.app.state.explore


Explore = Annotated[ExploreService, Depends(get_explore)]


def get_wind(request: Request) -> WindService:
    return request.app.state.wind


Wind = Annotated[WindService, Depends(get_wind)]


def get_fires(request: Request) -> FiresRepository:
    return request.app.state.fires


def get_satellite(request: Request) -> SatelliteRepository:
    return request.app.state.satellite


Fires = Annotated[FiresRepository, Depends(get_fires)]
Satellite = Annotated[SatelliteRepository, Depends(get_satellite)]


def get_heatmap(request: Request) -> HeatmapService:
    return request.app.state.heatmap


HeatmapDep = Annotated[HeatmapService, Depends(get_heatmap)]


def get_industries(request: Request) -> IndustriesRepository:
    return request.app.state.industries


Industries = Annotated[IndustriesRepository, Depends(get_industries)]


def get_routes(request: Request) -> RouteService:
    return request.app.state.routes


Routes = Annotated[RouteService, Depends(get_routes)]


def get_geocode(request: Request) -> GeocodeService:
    return request.app.state.geocode


Geocoder = Annotated[GeocodeService, Depends(get_geocode)]


def get_trips(request: Request) -> TripService:
    return request.app.state.trips


Trips = Annotated[TripService, Depends(get_trips)]


def get_cams(request: Request) -> CamsService:
    return request.app.state.cams


Cams = Annotated[CamsService, Depends(get_cams)]


def get_news(request: Request) -> NewsService:
    return request.app.state.news


@router.get(
    "/news",
    response_model=NewsSet,
    summary="News & Updates: updates from our data and air-pollution headlines about AP "
    "(headline, source, time, link only); never used in routing or models",
)
def news(
    service: Annotated[NewsService, Depends(get_news)],
    type: Annotated[str | None, Query(pattern="^(news|update)$")] = None,
    district: Annotated[str | None, Query(max_length=80)] = None,
):
    return service.items(type, district)


@router.get(
    "/cams",
    response_model=CamsSet,
    summary="CAMS model PM2.5 at the stations for the current hour, or another hour the "
    "CAMS forecast covers (fallback when the station feed is old): a model estimate, not a "
    "measurement",
)
def cams_now(
    cams: Cams,
    time: Annotated[
        datetime | None,
        Query(description="Any time in the hour (no zone = UTC); default: now"),
    ] = None,
):
    if time is not None and time.tzinfo is None:
        time = time.replace(tzinfo=dt.UTC)
    try:
        return cams.now(time)
    except CamsUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


GridWindow = Annotated[int, Query(ge=1, le=8, description="Days up to `end`")]
Days = Annotated[
    int, Query(ge=1, le=Settings.max_days, description="Hours = days x 24")
]
End = Annotated[
    datetime | None,
    Query(
        description="Last hour; any time inside it (no time zone = UTC). Default: newest data"
    ),
]


@router.get("/status", response_model=Status, summary="Data freshness for the banner")
def status(service: Service):
    return service.status()


@router.get("/stations", response_model=StationList, summary="Stations + latest AQI")
def stations(service: Service):
    return service.stations()


@router.get(
    "/stations/{station_id}/series",
    response_model=Series,
    summary="One station: hourly pollutants, AQI and sub-indices",
)
def series(station_id: int, service: Service, end: End = None, days: Days = 7):
    try:
        return service.series(station_id, end, days)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"unknown station {station_id}")


@router.get("/aqi", response_model=AqiAt, summary="All stations' AQI at one hour")
def aqi_at(
    service: Service,
    time: Annotated[
        datetime, Query(description="Any time inside the hour (no time zone = UTC)")
    ],
):
    return service.aqi_at(time)


@router.get(
    "/aqi/frames",
    response_model=AqiFrames,
    summary="AQI of all stations for every hour of a window (time slider)",
)
def aqi_frames(service: Service, end: End = None, days: Days = 7):
    return service.frames(end, days)


@router.get(
    "/grid/cells",
    response_model=GridCells,
    summary="H3 cells of the estimated-PM2.5 grid (preview), with outlines",
)
def grid_cells(grid: Grid):
    try:
        return grid.cells()
    except GridUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/grid/pm25",
    response_model=GridDays,
    summary="Estimated daily PM2.5 between stations (IDW preview) for the days up to `end`",
)
def grid_pm25(grid: Grid, end: End = None, days: GridWindow = 1):
    try:
        return grid_days(grid, end, days)
    except GridUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/grid/heatmap/forecast",
    response_model=Heatmap,
    summary="Forecast preview of the PM2.5 surface 6, 12 or 24 h after the newest data",
)
def grid_heatmap_forecast(heatmap: HeatmapDep, horizon: int = 6):
    if horizon not in (6, 12, 24):
        raise HTTPException(status_code=422, detail="horizon must be 6, 12 or 24")
    try:
        out = heatmap.forecast(horizon)
    except GridUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if out is None:
        raise HTTPException(
            status_code=503, detail="no station forecast yet: run pipeline.forecast_xgb"
        )
    return out


@router.get(
    "/grid/heatmap",
    response_model=Heatmap,
    summary="Smooth PM2.5 surface (kriged daily estimate) for one IST day",
)
def grid_heatmap(
    heatmap: HeatmapDep,
    date: Annotated[
        dt.date | None, Query(description="IST day; default the newest")
    ] = None,
):
    try:
        out = heatmap.day(date)
    except GridUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    if out is None:
        raise HTTPException(status_code=404, detail=f"no estimate for {date}")
    return out


@router.post(
    "/routes",
    response_model=RouteSet,
    summary="Fastest, balanced and cleanest road route between two stations",
)
def plan_routes(body: RouteRequest, routes: Routes):
    if body.origin == body.destination:
        raise HTTPException(status_code=422, detail="from and to are the same station")
    try:
        return routes.plan(
            body.origin, body.destination, body.mode, body.lam, body.date
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"unknown station {exc}")
    except (GridUnavailable, RouterUnavailable) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except LookupError as exc:  # also RouteNotFound
        raise HTTPException(status_code=404, detail=str(exc))


@router.get(
    "/forecast",
    response_model=ForecastSet,
    summary="Station PM2.5 forecast 6, 12 or 24 h after the newest data, with forecast wind",
)
def forecast(
    repo: Forecast,
    horizon: Annotated[int, Query(description="Hours ahead: 6, 12 or 24")] = 6,
):
    if horizon not in (6, 12, 24):
        raise HTTPException(status_code=422, detail="horizon must be 6, 12 or 24")
    try:
        return repo.at(horizon)
    except ForecastUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/industries",
    response_model=IndustrySet,
    summary="Industrial sites by type and tier, with clusters (OSM + WRI; docs/industries.md)",
)
def industries(
    repo: Industries,
    date: Annotated[
        dt.date | None, Query(description="IST day; default the newest estimate")
    ] = None,
):
    try:
        return repo.sites(date)
    except IndustriesUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/city-surface",
    response_model=CitySurfaceSet,
    summary="Street-scale estimated PM2.5 (~330 m) for cities with several stations",
)
def city_surface(
    request: Request,
    date: Annotated[
        dt.date | None, Query(description="IST day; default each city's newest")
    ] = None,
):
    grids = request.app.state.city_surface.grids(date)
    return CitySurfaceSet(
        note=CITY_NOTE,
        cities=[
            CitySurface(city=g.city, date=g.day, lat0=g.lat0, lon0=g.lon0, step=g.step,
                        nx=g.nx, ny=g.ny, n_stations=g.n_stations,
                        values=[None if not np.isfinite(v) else round(float(v), 1) for v in g.values.ravel()])
            for g in grids
        ],
    )  # fmt: skip


@router.get(
    "/explore/trend",
    response_model=Trend,
    summary="PM2.5 daily, weekly or monthly means: all AP, per city or per station",
)
def explore_trend(
    explore: Explore,
    by: Annotated[str, Query(pattern="^(all|city|station)$")] = "all",
    freq: Annotated[str, Query(pattern="^(day|week|month)$")] = "month",
):
    try:
        return explore.trend(by, freq)
    except ExploreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/explore/completeness",
    response_model=Completeness,
    summary="Share of each day's hours with a valid PM2.5, per station (default: last 365 days)",
)
def explore_completeness(
    explore: Explore, start: dt.date | None = None, end: dt.date | None = None
):
    try:
        return explore.completeness(start, end)
    except ExploreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.get(
    "/explore/outliers",
    response_model=Outliers,
    summary="Hours flagged by each cleaning check, per station, for one pollutant",
)
def explore_outliers(
    explore: Explore,
    parameter: Annotated[str, Query(pattern="^[a-z0-9_]+$")] = "pm25",
):
    try:
        return explore.outliers(parameter)
    except ExploreUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get(
    "/grid/wind",
    response_model=WindField,
    summary="10-m wind on a 0.05° grid over AP: one hour (time), an IST day (date) or a forecast hour",
)
def grid_wind(
    wind: Wind,
    date: Annotated[
        dt.date | None, Query(description="IST day: vector mean of its hours")
    ] = None,
    time: Annotated[
        datetime | None, Query(description="Any time in the hour (no zone = UTC)")
    ] = None,
    horizon: Annotated[
        int | None, Query(description="Forecast: 6, 12 or 24 h after the newest data")
    ] = None,
):
    if horizon is not None and horizon not in (6, 12, 24):
        raise HTTPException(status_code=422, detail="horizon must be 6, 12 or 24")
    try:
        return wind.field(date, time, horizon)
    except (WindUnavailable, GridUnavailable) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get(
    "/stations/wind",
    response_model=StationsWind,
    summary="Each station's wind at the newest data hour and 6/12/24 h ahead (forecast)",
)
def stations_wind(wind: Wind):
    try:
        return wind.stations()
    except WindUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def lat_lon(text: str) -> tuple[float, float]:
    try:
        lat, lon = (float(x) for x in text.split(","))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"expected 'lat,lon', got {text!r}")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=422, detail=f"not a coordinate: {text!r}")
    return lat, lon


@router.get(
    "/routes",
    response_model=PointRouteSet,
    summary="Fastest, balanced and cleanest road route between two coordinates",
)
def routes_between_points(
    routes: Routes,
    origin: Annotated[
        str, Query(alias="from", description="lat,lon, e.g. 15.8281,78.0373")
    ],
    destination: Annotated[str, Query(alias="to", description="lat,lon")],
    mode: Annotated[str, Query(pattern="^(car|bike|walk)$")] = "car",
    weights: Annotated[
        str, Query(pattern="^(fastest|cleanest|balanced)$")
    ] = "balanced",
    lam: Annotated[float, Query(alias="lambda", ge=0, le=1)] = 0.5,
    date: Annotated[
        dt.date | None, Query(description="IST day of the PM2.5 estimate")
    ] = None,
):
    a, b = lat_lon(origin), lat_lon(destination)
    if a == b:
        raise HTTPException(status_code=422, detail="from and to are the same point")
    try:
        day, (fastest, cleanest, balanced), n = routes.plan_points(
            a, b, mode, lam, date
        )
    except (GridUnavailable, RouterUnavailable) as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except LookupError as exc:  # RouteNotFound
        raise HTTPException(status_code=404, detail=str(exc))
    chosen = {"fastest": fastest, "cleanest": cleanest, "balanced": balanced}
    return PointRouteSet(
        origin=list(a), destination=list(b), mode=mode, lam=lam, date=day, weights=weights,
        route=to_route(chosen[weights]), fastest=to_route(fastest), cleanest=to_route(cleanest),
        balanced=to_route(balanced), candidates=n, note=NOTE,
    )  # fmt: skip


def trip_points(body: TripRequest) -> list[tuple[float, float]]:
    """The request's points as (lat, lon); 422 outside the routing area or for a point
    equal to the one before it."""
    west, south, east, north = ROUTING_BBOX
    points = [(p.lat, p.lon) for p in body.points]
    for i, (la, lo) in enumerate(points):
        if not (south <= la <= north and west <= lo <= east):
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "outside the routing area (South India)",
                    "point": i,
                },
            )
        if i and (round(la, 5), round(lo, 5)) == tuple(
            round(x, 5) for x in points[i - 1]
        ):
            raise HTTPException(
                status_code=422,
                detail={"message": "the same place twice in a row", "point": i},
            )
    return points


def trip_errors(run):
    """Run a trip computation, turning its errors into HTTP answers."""
    try:
        return run()
    except ValueError as exc:  # departure out of range
        raise HTTPException(status_code=422, detail={"message": str(exc)})
    except TripPointError as exc:
        raise HTTPException(
            status_code=404, detail={"message": str(exc), "point": exc.point}
        )
    except RouteNotFound as exc:
        raise HTTPException(status_code=404, detail={"message": str(exc)})
    except (GridUnavailable, RouterUnavailable) as exc:
        raise HTTPException(status_code=503, detail={"message": str(exc)})


@router.post(
    "/routes/plan",
    response_model=TripPlan,
    response_model_by_alias=True,
    summary="Fastest, balanced and cleanest trip between any places, with stops, a "
    "travel mode and a departure time (PM2.5 at the time you pass)",
)
def plan_trip(body: TripRequest, trips: Trips):
    points = trip_points(body)
    return trip_errors(lambda: trips.plan(points, body.mode, body.lam, body.depart))


@router.post(
    "/routes/best-time",
    response_model=BestTimes,
    response_model_by_alias=True,
    summary="Exposure of each route for departures over the next hours, and the best",
)
def best_time(body: BestTimeRequest, trips: Trips):
    points = trip_points(body)
    return trip_errors(
        lambda: trips.best_times(
            points, body.mode, body.lam, body.depart, body.hours, body.step_minutes
        )
    )


@router.get(
    "/geocode/search",
    response_model=list[Place],
    summary="Address search for the route planner (Photon, OpenStreetMap), biased to AP",
)
def geocode_search(
    geocode: Geocoder,
    q: Annotated[str, Query(min_length=3, max_length=200, description="Text typed")],
    lat: Annotated[
        float | None, Query(ge=-90, le=90, description="Bias: map centre")
    ] = None,
    lon: Annotated[float | None, Query(ge=-180, le=180)] = None,
    zoom: Annotated[int | None, Query(ge=1, le=20, description="Map zoom")] = None,
    limit: Annotated[int, Query(ge=1, le=10)] = 6,
):
    if len(q.strip()) < 3:
        raise HTTPException(status_code=422, detail="type at least 3 characters")
    try:
        return geocode.search(q, lat, lon, zoom, limit)
    except GeocodeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/geocode/reverse",
    response_model=Place | None,
    summary="The address at a point (Photon), e.g. for 'Use my location'; null if none",
)
def geocode_reverse(
    geocode: Geocoder,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
):
    try:
        return geocode.reverse(lat, lon)
    except GeocodeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/fires",
    summary="NASA FIRMS VIIRS fire detections of one IST day over the AP box (GeoJSON)",
)
def fires(
    repo: Fires,
    date: Annotated[
        dt.date | None, Query(description="IST day; default the newest")
    ] = None,
) -> dict:
    try:
        return repo.geojson(date)
    except LayerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@router.get(
    "/satellite",
    summary="Sentinel-5P NO2/SO2/CO or MODIS AOD averaged on the AP grid cells, one day (GeoJSON)",
)
def satellite(
    repo: Satellite,
    product: Annotated[str, Query(pattern="^(no2|so2|co|aod)$")] = "no2",
    date: Annotated[
        dt.date | None, Query(description="UTC day of the overpass; default the newest")
    ] = None,
) -> dict:
    try:
        return repo.geojson(date, product)
    except LayerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post(
    "/assistant/chat",
    response_model=ChatResponse,
    summary='"Ask AP Air": answer a question about air quality in AP with our data (tools), '
    "cards for the website and the documents used (docs/assistant.md)",
    responses={503: {"description": "Assistant busy (GPU shared) or switched off"}},
)
def assistant_chat(req: ChatRequest, request: Request):
    chat = request.app.state.assistant
    if chat is None:
        raise HTTPException(
            status_code=503,
            detail={
                "busy": False,
                "message": assistant_texts.text("assistant.off", req.lang),
            },
        )
    try:
        return chat.answer(
            [m.model_dump() for m in req.messages],
            req.lang,
            req.location.model_dump() if req.location else None,
        )
    except AssistantBusy:
        raise HTTPException(
            status_code=503,
            detail={
                "busy": True,
                "message": assistant_texts.text("assistant.busy", req.lang),
            },
        )
    except AssistantUnavailable:
        raise HTTPException(
            status_code=503,
            detail={
                "busy": False,
                "message": assistant_texts.text("assistant.off", req.lang),
            },
        )
