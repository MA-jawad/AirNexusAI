"""Fires (NASA FIRMS, pipeline/firms.py) and satellite columns (Earth Engine,
pipeline/gee.py) as GeoJSON for the map. Both tables are read from their Parquet files and
reloaded when the files change."""

import threading
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from backend.services.grid import GridRepository

PRODUCT_NAMES = {
    "no2": "Tropospheric NO₂ column (Sentinel-5P)",
    "so2": "SO₂ column (Sentinel-5P)",
    "co": "CO column (Sentinel-5P)",
    "aod": "Aerosol optical depth at 550 nm (MODIS MAIAC)",
}


class LayerUnavailable(RuntimeError):
    pass


class _Table:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._stamp = None
        self._df: pd.DataFrame | None = None

    def load(self) -> pd.DataFrame:
        if not self.path.exists():
            raise LayerUnavailable(f"no {self.path.stem} yet: run its pipeline")
        stamp = self.path.stat().st_mtime_ns
        with self._lock:
            if stamp != self._stamp:
                df = pd.read_parquet(self.path)
                df["date"] = pd.to_datetime(df["date"]).dt.date
                self._df, self._stamp = df, stamp
            return self._df


class FiresRepository:
    def __init__(self, data_dir: Path):
        self._t = _Table(data_dir / "fires.parquet")

    def geojson(self, day: date | None) -> dict:
        df = self._t.load()
        first, last = (df["date"].min(), df["date"].max()) if len(df) else (None, None)
        day = day or last
        d = df[df["date"] == day]
        return {
            "type": "FeatureCollection",
            "date": day.isoformat() if day else None,
            "first_date": first.isoformat() if first else None,
            "last_date": last.isoformat() if last else None,
            "count": len(d),
            "count_in_ap": int(d["in_ap"].sum()) if len(d) else 0,
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [round(r.lon, 5), round(r.lat, 5)],
                    },
                    "properties": {
                        "date": r.date.isoformat(),
                        "lat": round(r.lat, 5),
                        "lon": round(r.lon, 5),
                        "frp": round(float(r.frp), 1),
                        "confidence": r.confidence,
                        "source": f"VIIRS {r.satellite}",
                        "acq_utc": r.acq_utc.isoformat(),
                        "daynight": r.daynight,
                        "in_ap": bool(r.in_ap),
                    },
                }
                for r in d.itertuples()
            ],
        }


class SatelliteRepository:
    def __init__(self, data_dir: Path, grid: GridRepository):
        self._t = _Table(data_dir / "satellite.parquet")
        self._grid = grid

    def geojson(self, day: date | None, product: str) -> dict:
        df = self._t.load()
        p = df[df["product"] == product]
        if p.empty:
            raise LayerUnavailable(f"no {product} data yet: run pipeline.gee")
        days = sorted(p["date"].unique())
        day = day or days[-1]
        d = p[p["date"] == day]
        if d.empty:
            raise LookupError(f"no {product} data for {day} (clouds or no overpass)")
        boundary = self._grid.cells().boundary
        lo, hi = np.percentile(d["value"], [2, 98]) if len(d) else (0.0, 0.0)
        return {
            "type": "FeatureCollection",
            "date": day.isoformat(),
            "product": product,
            "name": PRODUCT_NAMES[product],
            "unit": d["unit"].iat[0],
            "source": d["source"].iat[0],
            "collection": d["collection"].iat[0],
            "cells_with_value": len(d),
            "value_p2": round(float(lo), 4),
            "value_p98": round(float(hi), 4),
            "dates": [x.isoformat() for x in days],
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [boundary[r.cell] + boundary[r.cell][:1]],
                    },
                    "properties": {
                        "date": day.isoformat(),
                        "product": product,
                        "value": round(float(r.value), 4),
                        "source": r.source,
                    },
                }
                for r in d.itertuples()
                if r.cell < len(boundary)
            ],
        }
