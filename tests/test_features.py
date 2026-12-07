"""Tests for ml/features.py on made-up inputs (no downloads, no real data).

Run: .venv/bin/python -m pytest tests/test_features.py
"""

import h3
import numpy as np
import pandas as pd
import pytest

from ml import features as ft


def test_nearest_km():
    d = ft.nearest_km(
        [16.0, 17.0], [80.0, 80.0], np.array([16.0, 18.0]), np.array([80.0, 80.0])
    )
    assert d[0] == pytest.approx(0) and d[1] == pytest.approx(111.2, abs=0.2)


def test_ring_area_of_a_1km_square():
    dlat, dlon = 1 / 110.57, 1 / (111.32 * np.cos(np.radians(16.0)))
    ring = [
        (80, 16),
        (80 + dlon, 16),
        (80 + dlon, 16 + dlat),
        (80, 16 + dlat),
        (80, 16),
    ]
    area, _, _ = ft._ring_area_km2(ring)
    assert area == pytest.approx(1.0, rel=0.01)


def test_landuse_shares_cell_and_ring():
    point = pd.DataFrame({"lat": [16.5], "lon": [80.6]})
    cell_km2 = h3.average_hexagon_area(6, unit="km^2")
    neighbour = next(c for c in h3.grid_disk(h3.latlng_to_cell(16.5, 80.6, 6), 1)
                     if c != h3.latlng_to_cell(16.5, 80.6, 6))  # fmt: skip
    nlat, nlon = h3.cell_to_latlng(neighbour)
    landuse = pd.DataFrame(
        {"kind": ["residential", "industrial"], "area_km2": [cell_km2 / 2, cell_km2 * 0.7],
         "lat": [16.5, nlat], "lon": [80.6, nlon]}
    )  # fmt: skip
    s = ft.landuse_shares(point, landuse).iloc[0]
    assert s["urban_share"] == pytest.approx(0.5) and s["industrial_share"] == 0
    assert s["industrial_share_ring"] == pytest.approx(
        0.1
    )  # 0.7 of one cell over 7 cells
