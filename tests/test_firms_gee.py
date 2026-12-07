"""Tests for pipeline/firms.py and pipeline/gee.py without network: FIRMS through a fake
HTTP server, Earth Engine through a fake fetch function.

Run: .venv/bin/python -m pytest tests/test_firms_gee.py
"""

from datetime import date

import ee
import h3
import httpx
import pandas as pd
import pytest

from pipeline import firms, gee

KEY = "SECRETKEY123"
AVAIL = """data_id,min_date,max_date
VIIRS_NOAA20_NRT,2026-07-01,2026-10-11
VIIRS_NOAA20_SP,2018-04-01,2026-06-30
VIIRS_NOAA21_NRT,2024-01-17,2026-10-11
VIIRS_SNPP_NRT,2026-07-01,2026-10-11
VIIRS_SNPP_SP,2012-01-20,2026-06-30
"""
CSV = """latitude,longitude,bright_ti4,scan,track,acq_date,acq_time,satellite,instrument,confidence,version,frp,daynight
16.50,80.50,340.1,0.4,0.4,2026-06-29,0815,N20,VIIRS,n,2.0NRT,5.3,D
14.00,77.00,330.0,0.4,0.4,2026-06-30,2010,N20,VIIRS,h,2.0NRT,12.0,N
"""


def avail():
    return {k: (date.fromisoformat(a), date.fromisoformat(b))
            for k, a, b in (line.split(",") for line in AVAIL.strip().splitlines()[1:])}  # fmt: skip


def test_plan_uses_nrt_then_archive_in_chunks_of_five_days():
    reqs = firms.plan(date(2026, 6, 25), date(2026, 7, 3), avail())
    n20 = [(p, d.isoformat(), n) for s, p, d, n in reqs if s == "NOAA-20"]
    assert n20 == [("VIIRS_NOAA20_SP", "2026-06-25", 5), ("VIIRS_NOAA20_SP", "2026-06-30", 1),
                   ("VIIRS_NOAA20_NRT", "2026-07-01", 3)]  # fmt: skip
    n21 = [(p, n) for s, p, d, n in reqs if s == "NOAA-21"]
    assert n21 == [("VIIRS_NOAA21_NRT", 5), ("VIIRS_NOAA21_NRT", 4)]


def test_parse_times_and_ist_dates():
    df = firms.parse(CSV, "NOAA-20", "VIIRS_NOAA20_SP")
    assert len(df) == 2 and df["frp"].tolist() == [5.3, 12.0]
    assert str(df["acq_utc"].iat[0]) == "2026-06-29 08:15:00+00:00"
    assert df["date"].tolist() == [
        date(2026, 6, 29),
        date(2026, 7, 1),
    ]  # 20:10 UTC = next IST day
    assert (
        firms.parse("", "NOAA-20", "x").empty
        and firms.parse("Invalid MAP_KEY.", "NOAA-20", "x").empty
    )


def test_fetch_saves_raw_merges_dedupes_and_hides_the_key(tmp_path, caplog):
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if "data_availability" in request.url.path:
            return httpx.Response(200, text=AVAIL)
        return httpx.Response(200, text=CSV if "NOAA20" in request.url.path else "")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    out = tmp_path / "fires.parquet"
    for _ in range(2):  # twice: no duplicates
        t = firms.fetch(
            date(2026, 6, 29), date(2026, 6, 30), client, KEY, tmp_path / "raw", out
        )
    assert len(t) == 2 and set(t["satellite"]) == {"NOAA-20"}
    assert len(list((tmp_path / "raw").glob("*.csv"))) == 6  # 3 satellites x 2 runs
    assert all("/76.7,12.6,84.8,19.2/" in u for u in seen[1:2])
    assert KEY not in caplog.text

    def broken(request):
        return httpx.Response(500)

    with pytest.raises(RuntimeError) as err:
        firms.fetch(date(2026, 6, 29), date(2026, 6, 29), httpx.Client(transport=httpx.MockTransport(broken)), KEY,
                    tmp_path / "raw", out)  # fmt: skip
    assert KEY not in str(err.value) and "HTTP 500" in str(err.value)


def cells():
    ids = [
        h3.latlng_to_cell(16.5, 80.5, 6),
        h3.latlng_to_cell(17.0, 82.0, 6),
        h3.latlng_to_cell(14.0, 79.0, 6),
    ]
    return pd.DataFrame(
        {
            "cell": [0, 1, 2],
            "h3": ids,
            "lat": [16.5, 17.0, 14.0],
            "lon": [80.5, 82.0, 79.0],
        }
    )


def test_gee_rows_convert_units_and_skip_cloudy_cells():
    r = gee.rows(
        "no2",
        date(2026, 1, 29),
        "COPERNICUS/S5P/OFFL/L3_NO2",
        {0: 5e-5, 1: None, 2: 1e-4},
        cells(),
    )
    assert r["cell"].tolist() == [0, 2] and r["value"].tolist() == pytest.approx(
        [50.0, 100.0]
    )  # µmol/m²
    assert set(r["unit"]) == {"µmol/m²"} and set(r["source"]) == {"Sentinel-5P"}
    aod = gee.rows(
        "aod", date(2026, 1, 29), "MODIS/061/MCD19A2_GRANULES", {1: 450.0}, cells()
    )
    assert aod["value"].tolist() == pytest.approx([0.45])


def test_gee_run_backfill_with_fake_earth_engine(tmp_path):
    calls = []

    def fake(product, day):
        calls.append((product, day))
        if product == "so2":
            return None  # no image that day
        if product == "co":
            raise ee.EEException("Computation timed out.")
        return "C", {
            0: 1e-4 if product == "no2" else 300.0,
            1: None,
            2: 2e-4 if product == "no2" else 500.0,
        }

    days = [date(2026, 1, 28), date(2026, 1, 29)]
    out = tmp_path / "sat.parquet"
    t = gee.run(days, list(gee.PRODUCTS), fake, cells(), tmp_path / "raw", out)
    assert len(calls) == 8 and set(t["product"]) == {"no2", "aod"}
    assert len(t) == 2 * 2 * 2  # 2 days x 2 products x 2 cells with a value
    gee.run(
        days, ["no2"], fake, cells(), tmp_path / "raw", out
    )  # again: replaces, no duplicates
    assert len(pd.read_parquet(out)) == 8
    assert len(list((tmp_path / "raw").glob("*.json.gz"))) == 6


@pytest.fixture
def client(tmp_path):
    from fastapi.testclient import TestClient

    from backend.config import Settings
    from backend.main import create_app
    from tests.test_api import aqi_rows, hourly_rows, station_rows
    from tests.test_grid import write_grid

    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    write_grid(tmp_path)
    return TestClient(create_app(Settings(data_dir=tmp_path))), tmp_path


def test_fires_endpoint(client):
    c, d = client
    assert c.get("/api/v1/fires").status_code == 503
    df = firms.parse(CSV, "NOAA-20", "VIIRS_NOAA20_SP").assign(in_ap=[True, False])
    df.to_parquet(d / "fires.parquet")
    b = c.get("/api/v1/fires", params={"date": "2026-06-29"}).json()
    assert (
        b["type"] == "FeatureCollection" and b["count"] == 1 and b["count_in_ap"] == 1
    )
    f = b["features"][0]
    assert f["geometry"] == {"type": "Point", "coordinates": [80.5, 16.5]}
    assert {k: f["properties"][k] for k in ("frp", "confidence", "source")} == {
        "frp": 5.3,
        "confidence": "n",
        "source": "VIIRS NOAA-20",
    }
    assert c.get("/api/v1/fires").json()["date"] == "2026-07-01"  # the newest day
    assert (
        c.get("/api/v1/fires", params={"date": "2026-01-01"}).json()["features"] == []
    )


def test_satellite_endpoint(client):
    c, d = client
    assert c.get("/api/v1/satellite", params={"product": "no2"}).status_code == 503
    r = gee.rows(
        "no2",
        date(2026, 1, 29),
        "COPERNICUS/S5P/OFFL/L3_NO2",
        {0: 5e-5, 1: 1e-4},
        cells().iloc[:2],
    )
    r.to_parquet(d / "satellite.parquet")
    b = c.get(
        "/api/v1/satellite", params={"date": "2026-01-29", "product": "no2"}
    ).json()
    assert (
        b["unit"] == "µmol/m²"
        and b["source"] == "Sentinel-5P"
        and b["cells_with_value"] == 2
    )
    poly = b["features"][0]["geometry"]
    assert (
        poly["type"] == "Polygon"
        and poly["coordinates"][0][0] == poly["coordinates"][0][-1]
    )
    assert b["features"][1]["properties"] == {
        "date": "2026-01-29",
        "product": "no2",
        "value": 100.0,
        "source": "Sentinel-5P",
    }
    assert (
        c.get(
            "/api/v1/satellite", params={"date": "2026-01-30", "product": "no2"}
        ).status_code
        == 404
    )
    assert c.get("/api/v1/satellite", params={"product": "aod"}).status_code == 503
    assert c.get("/api/v1/satellite", params={"product": "pm25"}).status_code == 422


def test_gee_run_skips_existing_days(tmp_path):
    calls = []

    def fake(product, day):
        calls.append((product, day))
        return "C", {0: 1e-4}

    out = tmp_path / "sat.parquet"
    gee.run([date(2026, 1, 28)], ["no2"], fake, cells(), tmp_path / "raw", out)
    calls.clear()
    t = gee.run(
        [date(2026, 1, 28), date(2026, 1, 29)],
        ["no2"],
        fake,
        cells(),
        tmp_path / "raw",
        out,
        skip_existing=True,
    )
    assert calls == [("no2", date(2026, 1, 29))] and len(t) == 2
