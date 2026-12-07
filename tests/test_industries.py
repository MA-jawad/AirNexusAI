"""Tests for the industries layer: pipeline/industries.py and GET /api/v1/industries.

Run: .venv/bin/python -m pytest tests/test_industries.py
"""

import json

import h3
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.main import create_app
from pipeline import industries as ind
from tests.test_grid import write_grid
from tests.test_industries_helpers import data_dir  # noqa: F401  (fixture)


@pytest.mark.parametrize(
    "tags, area, typ",
    [
        ({"power": "plant", "plant:source": "coal"}, 2.0, "coal_power"),
        ({"power": "plant", "plant:source": "solar"}, 9.0, "solar"),
        ({"power": "plant", "name": "Vizag Thermal Power Station"}, 1.0, "coal_power"),
        ({"power": "plant", "name": "Power Station"}, 0.0, "other_power"),
        ({"man_made": "wastewater_plant"}, 0.0, "wastewater"),
        ({"landuse": "industrial", "industrial": "steelmaking"}, 30.0, "steel"),
        ({"landuse": "industrial", "name": "Ultratech Cement Limited"}, 1.6, "cement"),
        ({"landuse": "industrial", "name": "Jawaharlal Nehru Pharma City"}, 6.0, "chemical_pharma"),
        ({"man_made": "works", "name": "Abhijeet Ferrotech Limited"}, 0.4, "metal_alloy"),
        ({"landuse": "industrial", "industrial": "port", "name": "Krishnapatnam Port"}, 5.0, "port"),
        ({"landuse": "industrial", "name": "Kondapalli Industrial Development Area (IDA)"}, 1.1, "industrial_estate"),
        ({"landuse": "industrial", "industrial": "brickyard"}, 0.01, "brick_kiln"),
        ({"landuse": "industrial"}, 0.5, "industrial_estate"),  # large unnamed area
        ({"landuse": "industrial"}, 0.1, None),  # small unnamed area
        ({"landuse": "industrial", "name": "APSRTC Bus Depot (Steel City)"}, 0.02, None),
        ({"landuse": "industrial", "name": "Airport Road Godowns"}, 0.3, None),
        ({"industrial": "depot"}, 0.0, None),
        ({"man_made": "works", "name": "Rice Mill"}, 0.0, "other_industry"),
    ],
)  # fmt: skip
def test_classify(tags, area, typ):
    got, rule = ind.classify(tags, area)
    assert got == typ and rule


def test_airport_is_not_a_port():
    assert ind.name_type("Airport Road Works")[0] != "port"
    assert ind.name_type("Gangavaram Port")[0] == "port"


@pytest.mark.parametrize(
    "text, mw",
    [("1650 MW", 1650), ("1.5 GW", 1500), ("500 kW", 0.5), ("yes", None), (None, None)],
)
def test_capacity_mw(text, mw):
    assert ind.capacity_mw(text) == (pytest.approx(mw) if mw else None)


@pytest.mark.parametrize(
    "typ, area, cap, tier",
    [
        ("coal_power", 0.1, None, 1),
        ("steel", 30.0, None, 1),
        ("steel", 0.1, None, 2),
        ("cement", 0.0, None, 3),  # a point: size unknown
        ("chemical_pharma", 6.0, None, 1),
        ("chemical_pharma", 0.1, None, 2),
        ("chemical_pharma", 0.01, None, 3),
        ("gas_power", 1.0, 768, 2),
        ("industrial_estate", 3.0, None, 2),
        ("wastewater", 1.0, None, 3),
        ("solar", 20.0, 1000, None),
    ],
)
def test_tiers(typ, area, cap, tier):
    assert ind.tier_of(typ, area, cap) == tier


def site(osm_id, typ, name, lat, lon, area=0.1, **kw):
    return {"osm_id": osm_id, "type": typ, "name": name, "operator": None, "capacity_mw": None,
            "fuel": None, "status": None, "product": None, "commissioning_year": None,
            "lat": lat, "lon": lon, "area_km2": area, "sources": {"type": "test"}, **kw}  # fmt: skip


def test_merge_duplicates_same_type_and_name_nearby():
    s = pd.DataFrame([
        site("w1", "chemical_pharma", "Laurus Labs Pvt Ltd", 17.60, 83.10, 0.18),
        site("w2", "chemical_pharma", "Laurus Labs Pvt. Ltd", 17.605, 83.10, 0.16, operator="Laurus"),
        site("w3", "chemical_pharma", "Laurus Labs", 16.0, 80.0),  # far: another unit
        site("w4", "steel", "Laurus Labs", 17.60, 83.10),  # other type
    ])  # fmt: skip
    m = ind.merge_duplicates(s)
    assert sorted(m["osm_id"]) == ["w1", "w3", "w4"]
    kept = m.set_index("osm_id").loc["w1"]
    assert kept["operator"] == "Laurus" and kept["sources"]["operator"]


def test_match_wri_fills_capacity_year_and_records_the_source():
    s = pd.DataFrame([
        site("w1", "gas_power", "Gautami Combined Cycle Power Plant", 17.039, 82.127, fuel="gas"),
        site("w2", "coal_power", "Simhadri", 17.596, 83.090, capacity_mw=2000.0),
    ])  # fmt: skip
    wri = pd.DataFrame({
        "name": ["GAUTAMI CCCP", "PEDDAPURAM CCGT(Samalkot)", "SIMHADRI"],
        "gppd_idnr": ["IND1", "IND2", "IND3"], "capacity_mw": [468.57, 220.0, 2000.0],
        "primary_fuel": ["Gas", "Gas", "Coal"], "commissioning_year": [2008.0, 2002.0, 2006.0],
        "latitude": [17.0386, 17.0853, 17.5910], "longitude": [82.1286, 82.1283, 83.0917],
    })  # fmt: skip
    m = ind.match_wri(s, wri)
    g, c = m.iloc[0], m.iloc[1]
    assert (
        g["capacity_mw"] == 468.57 and g["commissioning_year"] == 2008
    )  # name match, not nearest
    assert "GAUTAMI CCCP" in g["sources"]["capacity_mw"]
    assert (
        c["capacity_mw"] == 2000.0 and "capacity_mw" not in c["sources"]
    )  # OSM value kept
    assert c["status"] == "listed_operating_2021"


def test_clusters_need_three_sites_of_one_family():
    s = pd.DataFrame([
        site("a", "coal_power", "A", 14.33, 80.12, tier=1),
        site("b", "coal_power", "B", 14.33, 80.14, tier=1),
        site("c", "coal_power", "C", 14.21, 80.09, tier=1),  # 14 km from a: chained in
        site("d", "cement", "D", 14.33, 80.13, tier=1),  # other family
        site("e", "coal_power", "E", 16.60, 80.54, tier=1),  # alone
        site("f", "chemical_pharma", "F", 17.66, 83.08, tier=3),  # tier 3: never clustered
        site("g", "chemical_pharma", "G", 17.66, 83.09, tier=3),
        site("h", "chemical_pharma", "H", 17.67, 83.08, tier=3),
    ])  # fmt: skip
    places = pd.DataFrame({"name": ["Nellore", "Vijayawada"], "kind": ["city", "city"],
                           "lat": [14.44, 16.51], "lon": [79.99, 80.65]})  # fmt: skip
    cid, cl = ind.clusters(s, places)
    assert (
        len(cl) == 1
        and cl.iloc[0]["family"] == "coal_power"
        and cl.iloc[0]["town"] == "Nellore"
    )
    assert cid.notna().tolist() == [True, True, True, False, False, False, False, False]
    ring = json.loads(cl.iloc[0]["outline"])
    assert len(ring) >= 3 and all(
        79.9 < lon < 80.3 and 14.1 < lat < 14.5 for lon, lat in ring
    )


def test_in_ap_keeps_sites_on_grid_cells_and_finds_the_nearest_station():
    cells = pd.DataFrame({"cell": [0, 1], "h3": [h3.latlng_to_cell(16.5, 80.5, 6),
                                                 h3.latlng_to_cell(17.0, 82.0, 6)]})  # fmt: skip
    s = pd.DataFrame([site("w1", "steel", "A", 16.5, 80.5), site("n2", "coal_power", None, 17.0, 82.0),
                      site("w3", "cement", "C", 25.0, 80.0)])  # fmt: skip
    kept = ind.in_ap(s, cells)
    assert kept["osm_id"].tolist() == ["w1", "n2"] and kept["cell"].tolist() == [0, 1]
    stations = pd.DataFrame(
        {"station_id": [9, 8], "latitude": [16.55, 18.0], "longitude": [80.5, 82.0]}
    )
    near = ind.nearest_station(kept, stations)
    assert near["nearest_station_id"].tolist() == [9, 8]
    assert near["nearest_station_km"].iat[0] == pytest.approx(5.6, abs=0.1)


def test_industries_endpoint(data_dir):  # noqa: F811
    write_grid(data_dir)  # cell 0: 45 µg/m³ (Satisfactory), cell 1: 95 (Poor)
    rows = [site("w1", "steel", "A", 16.5, 80.5, 2.0, tier=1, cell=0),
            site("n2", "solar", None, 17.0, 82.0, 0.0, tier=None, cell=1, capacity_mw=1000.0)]  # fmt: skip
    s = pd.DataFrame(rows).assign(
        renewable=[False, True], nearest_station_id=[1, 2], nearest_station_km=[3.0, 25.0],
        no2_ratio=[1.4, None], cluster_id=["steel_metal-1", None],
        sources=[json.dumps({"type": "OSM industrial=steelmaking"}), json.dumps({"type": "x"})],
    )  # fmt: skip
    s["tier"] = s["tier"].astype("Int64")
    s.to_parquet(data_dir / "industries.parquet")
    pd.DataFrame([{"cluster_id": "steel_metal-1", "family": "steel_metal", "n_sites": 3, "types": "steel",
                   "lat": 16.5, "lon": 80.5, "town": "Vijayawada", "town_km": 4.0,
                   "outline": "[[80.4, 16.4], [80.6, 16.4], [80.5, 16.6]]", "site_ids": "w1,w9,w8"}]
                 ).to_parquet(data_dir / "industry_clusters.parquet")  # fmt: skip
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    body = client.get("/api/v1/industries", params={"date": "2026-10-01"}).json()
    a, b = body["sites"]
    assert (a["type"], a["tier"], a["pm25"], a["category"], a["no2_ratio"]) == (
        "steel",
        1,
        45.0,
        "Satisfactory",
        1.4,
    )
    assert (
        a["sources"]["type"] == "OSM industrial=steelmaking"
        and a["cluster_id"] == "steel_metal-1"
    )
    assert (b["renewable"], b["tier"], b["name"], b["capacity_mw"], b["no2_ratio"]) == (
        True,
        None,
        None,
        1000.0,
        None,
    )
    (c,) = body["clusters"]
    assert (
        c["town"] == "Vijayawada"
        and c["site_ids"] == ["w1", "w9", "w8"]
        and len(c["outline"]) == 3
    )
    assert (
        client.get("/api/v1/industries").json()["date"] == "2026-10-02"
    )  # newest grid day


def test_industries_missing_is_503(data_dir):  # noqa: F811
    client = TestClient(create_app(Settings(data_dir=data_dir)))
    assert client.get("/api/v1/industries").status_code == 503
