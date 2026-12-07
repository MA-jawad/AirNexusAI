"""FastAPI app factory.

Run (only on this PC, 127.0.0.1:8010):  .venv/bin/python -m backend
API docs page:                          http://127.0.0.1:8010/docs
"""

import pandas as pd
from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware

from backend.api.routes import router
from backend.config import Settings
from backend.services.air_quality import AirQualityService
from backend.services.assistant.chat import AP_PLACES, ChatService
from backend.services.assistant.kb import KnowledgeBase
from backend.services.assistant.llm import AssistantUnavailable, make_llm
from backend.services.assistant.tools import Tools
from backend.services.cams import CamsService
from backend.services.city_surface import CitySurfaceRepository
from backend.services.explore import ExploreService
from backend.services.forecast import ForecastRepository
from backend.services.geocode import GeocodeService
from backend.services.grid import GridRepository
from backend.services.heatmap import HeatmapService
from backend.services.industries import IndustriesRepository
from backend.services.news import NewsService
from backend.services.parquet_repo import ParquetRepository
from backend.services.pm25_time import PM25TimeService
from backend.services.routes import GraphHopperClient, RouteService
from backend.services.satellite import FiresRepository, SatelliteRepository
from backend.services.trips import TripService
from backend.services.wind import WindService


def make_repository(settings: Settings):
    if settings.repository == "parquet":
        return ParquetRepository(settings.data_dir)
    raise ValueError(f"unknown repository {settings.repository!r}")


def make_tools(settings: Settings, state):
    """The assistant's tools on our services: `tools(location, lang)` -> Tools (also used
    directly by the Telegram bot's /air and /route)."""
    kb = KnowledgeBase(settings.ollama_url, settings.data_dir / "assistant")
    places = settings.data_dir / "news_places.parquet"
    gazetteer = (
        pd.read_parquet(places, columns=["name", "name_te"])
        if places.exists()
        else None
    )

    def tools(location, lang):
        return Tools(state.service, state.cams, state.forecast, state.trips, state.geocode, state.news, kb,
                     location=location, lang=lang, gazetteer=gazetteer)  # fmt: skip

    return tools


def make_assistant(settings: Settings, state):
    """ "Ask AP Air" (docs/assistant.md): the model from the settings, our services as tools.
    None when switched off or not configured (the API then answers 503)."""
    try:
        llm = make_llm(settings.assistant_provider, settings.assistant_model, settings.ollama_url,
                       settings.anthropic_model)  # fmt: skip
    except AssistantUnavailable:
        return None
    general = None
    if settings.assistant_provider == "ollama" and settings.assistant_model_general not in ("", settings.assistant_model):
        general = make_llm("ollama", settings.assistant_model_general, settings.ollama_url, settings.anthropic_model)
    return ChatService(llm, state.tools, llm_general=general, places=AP_PLACES)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="AP Air Quality API",
        version="0.1.0",
        description=(
            "Station AQI for Andhra Pradesh (CPCB National AQI). Times are UTC; hours are "
            "IST clock hours, labelled by their start (time_utc, hh:30 UTC), and the AQI at "
            "time_utc uses data up to until_utc = time_utc + 1 h."
        ),
    )
    app.state.service = AirQualityService(make_repository(settings), settings)
    app.state.grid = GridRepository(settings.data_dir)
    app.state.forecast = ForecastRepository(settings.data_dir)
    app.state.industries = IndustriesRepository(settings.data_dir, app.state.grid)
    app.state.heatmap = HeatmapService(app.state.grid, settings.data_dir)
    app.state.explore = ExploreService(settings.data_dir)
    app.state.fires = FiresRepository(settings.data_dir)
    app.state.satellite = SatelliteRepository(settings.data_dir, app.state.grid)
    app.state.wind = WindService(settings.data_dir, app.state.grid)
    graphhopper = GraphHopperClient(settings.graphhopper_url)
    app.state.routes = RouteService(app.state.service.repo, app.state.grid, graphhopper)
    app.state.pm25_time = PM25TimeService(
        app.state.grid, app.state.heatmap, settings.data_dir
    )
    app.state.city_surface = CitySurfaceRepository(settings.data_dir)
    app.state.trips = TripService(
        graphhopper, app.state.grid, app.state.pm25_time, app.state.city_surface
    )
    app.state.geocode = GeocodeService(settings.photon_url)
    app.state.cams = CamsService(settings.data_dir)
    app.state.news = NewsService(app.state.service, settings.data_dir, app.state.cams)
    app.state.tools = make_tools(settings, app.state)
    app.state.assistant = make_assistant(settings, app.state)
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.include_router(router, prefix="/api/v1")
    return app
