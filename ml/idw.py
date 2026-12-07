"""Inverse distance weighting (IDW) on the H3 grid of Andhra Pradesh (used by pipeline/grid_pm25.py).

Grid: H3 resolution 6 (cells of about 36 km², 6.4-7.4 km across) covering the OpenStreetMap
boundary of AP (data/raw/boundaries/, see DATA.md).

    value(x) = sum(w_i * z_i) / sum(w_i),   w_i = 1 / d(x, i)^p

with great-circle distances d to the stations reporting that day.
"""

import json
from pathlib import Path

import h3
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BOUNDARY_NAME = "osm_andhra_pradesh_nominatim_20261009.json"
BOUNDARY = ROOT / "data" / "raw" / "boundaries" / BOUNDARY_NAME
if not BOUNDARY.exists():  # a fresh clone: the copy that comes with the sample data
    BOUNDARY = ROOT / "sample_data" / "raw" / "boundaries" / BOUNDARY_NAME

H3_RES = 6
MIN_HOURS = 16  # CPCB: a 24-h value needs at least 16 hours
EARTH_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Great-circle distance; arrays broadcast (e.g. cells x stations)."""
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_KM * np.arcsin(np.sqrt(a))


def idw(dist: np.ndarray, values: np.ndarray, power: float) -> np.ndarray:
    """IDW for each row of `dist` (targets x stations); a station at distance 0 wins."""
    d = np.maximum(dist, 1e-6)
    w = 1.0 / d**power
    return (w * values).sum(axis=1) / w.sum(axis=1)


def ap_grid() -> tuple[dict, list[str], np.ndarray, np.ndarray]:
    """AP boundary (GeoJSON geometry), H3 cells, and the cells' centre lat/lon."""
    geometry = json.loads(BOUNDARY.read_text())[0]["geojson"]
    cells = sorted(h3.geo_to_cells(geometry, H3_RES))
    centres = np.array([h3.cell_to_latlng(c) for c in cells])
    return geometry, cells, centres[:, 0], centres[:, 1]
