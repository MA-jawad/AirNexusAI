"""Tests for the smooth PM2.5 surface: pipeline/heatmap.py and GET /api/v1/grid/heatmap.

Run: .venv/bin/python -m pytest tests/test_heatmap.py
"""

import base64

import h3
import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from pipeline import heatmap as hm
from tests.test_grid import write_grid
from tests.test_industries_helpers import data_dir  # noqa: F401  (fixture)


def patch_of_cells():
    """61 H3 resolution-6 cells around Vijayawada, with a smooth east-west gradient."""
    ids = sorted(h3.grid_disk(h3.latlng_to_cell(16.5, 80.6, 6), 4))
    lat, lon = zip(*(h3.cell_to_latlng(c) for c in ids))
    cells = pd.DataFrame({"cell": range(len(ids)), "h3": ids, "lat": lat, "lon": lon})
    return cells, 40 + 100 * (cells["lon"].to_numpy() - 80.4)


def test_raster_covers_the_cells_and_maps_pixels_to_them():
    cells, _ = patch_of_cells()
    r = hm.raster_for(cells)
    assert r.west < cells["lon"].min() and r.east > cells["lon"].max()
    assert r.south < cells["lat"].min() and r.north > cells["lat"].max()
    assert r.inside.shape == (r.width * r.height,) and r.inside.sum() == len(r.cell)
    lon, lat = hm.pixel_centres(r)
    own = [h3.latlng_to_cell(a, b, 6) for a, b in zip(lat, lon)]
    assert own == cells["h3"].to_numpy()[r.cell].tolist()
    # each cell (~36 km²) holds several 0.025° pixels (~7.5 km²)
    assert 3 < len(r.cell) / len(cells) < 7


def test_kriging_is_smooth_and_stays_close_to_the_cells():
    cells, pm25 = patch_of_cells()
    r = hm.raster_for(cells)
    z = hm.krige(cells, pm25, r)
    assert z.shape == (r.inside.sum(),)
    assert pm25.min() - 2 < z.min() and z.max() < pm25.max() + 2
    lon, _ = hm.pixel_centres(r)
    truth = 40 + 100 * (lon - 80.4)  # the field is linear: kriging should follow it
    assert np.abs(z - truth).mean() < 1.5


def test_kriging_handles_a_flat_or_tiny_grid():
    cells, _ = patch_of_cells()
    r = hm.raster_for(cells)
    assert np.allclose(hm.krige(cells, np.full(len(cells), 33.0), r), 33.0)
    assert np.isnan(hm.krige(cells, np.full(len(cells), np.nan), r)).all()


def test_export_png_and_world_file(tmp_path):
    from PIL import Image

    cells, pm25 = patch_of_cells()
    r = hm.raster_for(cells)
    hm.export_png(hm.krige(cells, pm25, r), r, tmp_path / "x.png")
    img = np.asarray(Image.open(tmp_path / "x.png"))
    assert img.shape == (r.height, r.width) and (img.ravel()[~r.inside] == 0).all()
    assert (img.ravel()[r.inside] > 0).all()
    pgw = (tmp_path / "x.pgw").read_text().split()
    assert float(pgw[0]) == r.step and float(pgw[3]) == -r.step


def test_heatmap_endpoint(data_dir):  # noqa: F811
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    assert client.get("/api/v1/grid/heatmap").status_code == 503
    write_grid(data_dir)  # 2 cells: 45 µg/m³ near a station, 95 µg/m³ 80 km away
    body = client.get("/api/v1/grid/heatmap", params={"date": "2026-10-01"}).json()
    assert body["date"] == "2026-10-01" and body["n_stations"] == 7
    pm = np.frombuffer(base64.b64decode(body["pm25"]), dtype=np.uint8)
    far = np.frombuffer(base64.b64decode(body["far"]), dtype=np.uint8)
    assert pm.shape == far.shape == (body["width"] * body["height"],)
    inside = pm > 0
    assert 2 <= inside.sum() < 20  # only the pixels of the two cells
    assert set(np.unique(pm[inside] - 1)) == {70}  # two cells: the mean, (45 + 95) / 2
    assert far[inside].any() and not far[inside].all() and not far[~inside].any()
    assert body["west"] < 80.5 and body["east"] > 82.0
    assert client.get("/api/v1/grid/heatmap").json()["date"] == "2026-10-02"
    assert (
        client.get("/api/v1/grid/heatmap", params={"date": "2019-01-01"}).status_code
        == 404
    )


def test_forecast_cells_scale_by_nearby_station_change():
    cells, _ = patch_of_cells()
    flat = np.full(len(cells), 50.0)
    one = pd.DataFrame({"lat": [16.5], "lon": [80.6], "ratio": [2.0]})
    assert np.allclose(
        hm.forecast_cells(flat, cells, one), 100.0
    )  # one station: everywhere x2
    two = pd.DataFrame({"lat": [16.5, 16.5], "lon": [80.3, 80.9], "ratio": [2.0, 0.5]})
    out = hm.forecast_cells(flat, cells, two)
    west = cells["lon"].to_numpy() < 80.45
    east = cells["lon"].to_numpy() > 80.75
    assert (
        out[west].mean() > 75 and out[east].mean() < 40
    )  # each side follows its station
    wild = pd.DataFrame({"lat": [16.5], "lon": [80.6], "ratio": [50.0]})
    assert np.allclose(hm.forecast_cells(flat, cells, wild), 50.0 * hm.RATIO_CLIP[1])


def test_heatmap_forecast_endpoint(data_dir):  # noqa: F811
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    write_grid(data_dir)
    assert (
        client.get("/api/v1/grid/heatmap/forecast").status_code == 503
    )  # no forecast yet
    issued = pd.Timestamp("2026-10-02 06:30", tz="UTC")  # 12:00 IST on 2 Oct
    pd.DataFrame({
        "station_id": [1, 2], "horizon_h": [12, 12], "issued_utc": issued,
        "valid_utc": issued + pd.Timedelta(hours=12), "pm25_forecast": [100.0, 25.0],
    }).to_parquet(data_dir / "forecast_stations.parquet")  # fmt: skip
    hours = [issued - pd.Timedelta(hours=k) for k in range(10)]
    pd.DataFrame({
        "station_id": pd.array([1] * 10 + [2] * 10, dtype="int32"), "time_utc": hours * 2,
        "parameter": "pm25", "value": 50.0, "unit": "µg/m³", "flag": "ok", "valid": True,
        "n_readings": 4,
    }).to_parquet(data_dir / "hourly.parquet")  # fmt: skip
    b = client.get("/api/v1/grid/heatmap/forecast", params={"horizon": 12}).json()
    assert (
        b["kind"] == "forecast" and b["horizon_h"] == 12 and b["date"] == "2026-10-02"
    )
    assert b["valid_utc"] == "2026-10-02T18:30:00Z" and b["n_stations"] == 2
    assert b["method"].startswith("Forecast preview")
    assert (
        client.get("/api/v1/grid/heatmap/forecast", params={"horizon": 6}).status_code
        == 503
    )
    assert (
        client.get("/api/v1/grid/heatmap/forecast", params={"horizon": 48}).status_code
        == 422
    )


def test_heatmap_forecast_horizons_in_parallel(data_dir):  # noqa: F811
    """The Visualization page asks for the 6, 12 and 24 h frames at once: none may fail
    (a shared DuckDB connection made one of them a 500 on 29 Nov 2026)."""
    from concurrent.futures import ThreadPoolExecutor

    write_grid(data_dir)
    issued = pd.Timestamp("2026-10-02 06:30", tz="UTC")
    pd.DataFrame({
        "station_id": [1, 2] * 3, "horizon_h": [6, 6, 12, 12, 24, 24], "issued_utc": issued,
        "valid_utc": [issued + pd.Timedelta(hours=h) for h in (6, 6, 12, 12, 24, 24)],
        "pm25_forecast": [100.0, 25.0] * 3,
    }).to_parquet(data_dir / "forecast_stations.parquet")  # fmt: skip
    hours = [issued - pd.Timedelta(hours=k) for k in range(10)]
    pd.DataFrame({
        "station_id": pd.array([1] * 10 + [2] * 10, dtype="int32"), "time_utc": hours * 2,
        "parameter": "pm25", "value": 50.0, "unit": "µg/m³", "flag": "ok", "valid": True,
        "n_readings": 4,
    }).to_parquet(data_dir / "hourly.parquet")  # fmt: skip
    app = create_app(Settings(data_dir=data_dir))
    for _ in range(5):  # a fresh app each round: no cached frames
        client = TestClient(create_app(Settings(data_dir=data_dir)))
        with ThreadPoolExecutor(3) as pool:
            codes = list(pool.map(
                lambda h, c=client: c.get("/api/v1/grid/heatmap/forecast", params={"horizon": h}).status_code,
                (6, 12, 24),
            ))  # fmt: skip
        assert codes == [200, 200, 200]
    # The day means themselves, from many threads at once (the call that failed).
    service = app.state.heatmap
    with ThreadPoolExecutor(8) as pool:
        means = list(
            pool.map(lambda _: service.station_day_means(issued.date()), range(64))
        )
    assert all(len(m) == 2 for m in means)
