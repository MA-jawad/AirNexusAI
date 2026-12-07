"""Industrial sites and clusters (pipeline/industries.py; docs/industries.md).

Each site also gets the estimated daily PM2.5 of its H3 cell for the asked day (the
hexagon layer, backend/services/grid.py) and its CPCB category.
"""

import json
import threading
from datetime import date
from pathlib import Path

import pandas as pd

from backend.models.schemas import IndustryCluster, IndustrySet, IndustrySite
from backend.services.forecast import pm25_category
from backend.services.grid import GridRepository, GridUnavailable

INDUSTRIES_FILE = "industries.parquet"
CLUSTERS_FILE = "industry_clusters.parquet"


class IndustriesUnavailable(RuntimeError):
    pass


class IndustriesRepository:
    def __init__(self, data_dir: Path, grid: GridRepository):
        self._path = data_dir / INDUSTRIES_FILE
        self._clusters_path = data_dir / CLUSTERS_FILE
        self._grid = grid
        self._lock = threading.Lock()
        self._stamp = None
        self._df: pd.DataFrame | None = None

    def _load(self) -> pd.DataFrame:
        if not self._path.exists():
            raise IndustriesUnavailable("no industries yet: run pipeline.industries")
        stamp = self._path.stat().st_mtime_ns
        if stamp != self._stamp:
            with self._lock:
                self._df = pd.read_parquet(self._path)
                self._clusters = (
                    pd.read_parquet(self._clusters_path)
                    if self._clusters_path.exists()
                    else pd.DataFrame()
                )
                self._stamp = stamp
        return self._df

    def sites(self, day: date | None) -> IndustrySet:
        df = self._load().copy()
        df["pm25"] = float("nan")
        try:
            _, last = self._grid.date_range()
            day = day or last
            g = self._grid.days(day, day)
            if len(g):
                df["pm25"] = df["cell"].map(g.set_index("cell")["pm25"]).astype(float)
        except GridUnavailable:
            pass
        cats = pm25_category(df["pm25"])

        def opt(v, kind=str):
            return None if v is None or pd.isna(v) else kind(v)

        return IndustrySet(
            date=day,
            sites=[
                IndustrySite(
                    osm_id=r.osm_id,
                    type=r.type,
                    tier=opt(r.tier, int),
                    renewable=bool(r.renewable),
                    name=opt(r.name),
                    operator=opt(r.operator),
                    capacity_mw=opt(r.capacity_mw, float),
                    fuel=opt(r.fuel),
                    status=opt(r.status),
                    commissioning_year=opt(r.commissioning_year, int),
                    product=opt(r.product),
                    lat=round(float(r.lat), 5),
                    lon=round(float(r.lon), 5),
                    area_km2=round(float(r.area_km2), 3),
                    sources=json.loads(r.sources),
                    pm25=None if pd.isna(r.pm25) else round(float(r.pm25), 1),
                    category=None if pd.isna(r.pm25) else c,
                    nearest_station_id=int(r.nearest_station_id),
                    nearest_station_km=float(r.nearest_station_km),
                    no2_ratio=opt(r.no2_ratio, float),
                    cluster_id=opt(r.cluster_id),
                )
                for r, c in zip(df.itertuples(), cats)
            ],
            clusters=[
                IndustryCluster(
                    cluster_id=c.cluster_id,
                    family=c.family,
                    n_sites=int(c.n_sites),
                    types=c.types.split(","),
                    lat=float(c.lat),
                    lon=float(c.lon),
                    town=c.town,
                    town_km=float(c.town_km),
                    outline=json.loads(c.outline),
                    site_ids=c.site_ids.split(","),
                )
                for c in self._clusters.itertuples()
            ],
        )
