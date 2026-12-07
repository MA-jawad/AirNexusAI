"""Tests for pipeline/openmeteo_weather.py (no requests are made).

Run: .venv/bin/python -m pytest tests/test_openmeteo_weather.py
"""

import gzip
import json
from datetime import date

import pandas as pd
import pytest

from pipeline import openmeteo_weather as om


def test_weight_follows_open_meteo_rules():
    assert (
        om.weight(1, date(2026, 1, 1), date(2026, 1, 14)) == 1
    )  # 14 days, 10 variables
    assert om.weight(1, date(2026, 1, 1), date(2026, 1, 28)) == 2
    assert om.weight(10, date(2025, 1, 1), date(2025, 12, 31)) == pytest.approx(
        260.7, 0.01
    )


def test_budget_waits_until_old_calls_leave_the_window(tmp_path):
    b = om.Budget(tmp_path / "ledger.csv")
    now = 1_000_000.0
    b.spent = [(now - 3500, 3000.0), (now - 100, 900.0)]  # 3,900 in the last hour
    assert b.wait_for(50, now) == 0
    assert b.wait_for(200, now) == pytest.approx(101)  # until the 3,000 is an hour old
    b.spent = [(now - 80000, 7900.0)]  # daily budget nearly used
    assert b.wait_for(200, now) == pytest.approx(86400 - 80000 + 1)
    b.record(5.0, "x")
    assert (
        om.Budget(tmp_path / "ledger.csv").spent[0][1] == 5.0
    )  # ledger survives restarts


def test_backfill_leaves_room_for_the_live_loop(tmp_path):
    now = 1_000_000.0
    live, backfill = om.Budget(tmp_path / "l.csv"), om.Budget(tmp_path / "l.csv", reserve=om.LIVE_RESERVE)
    live.spent = backfill.spent = [(now - 80000, 7300.0)]
    assert live.wait_for(200, now) == 0  # the hourly forecast still fits
    assert backfill.wait_for(200, now) > 0  # the backfill waits for the day to move on


def test_chunks_per_batch_and_year():
    locs = pd.DataFrame({"id": range(12), "lat": 16.0, "lon": 80.0})
    c = om.chunks("grid", locs, date(2017, 3, 1))
    assert [(x["batch"], x["year"]) for x in c] == [
        (0, 2016),
        (0, 2017),
        (1, 2016),
        (1, 2017),
    ]
    assert c[0]["start"] == om.FIRST_DAY and c[1]["end"] == date(2017, 3, 1)
    assert len(c[2]["locations"]) == 2


def test_grid_points_are_era5_points_over_ap():
    g = om.grid_locations()
    assert 250 < len(g) < 320
    assert ((g["lat"] / om.GRID_STEP) % 1 == 0).all() and (
        (g["lon"] / 0.25) % 1 == 0
    ).all()


def test_clean_builds_parquet(tmp_path, monkeypatch):
    monkeypatch.setattr(om, "RAW_DIR", tmp_path / "raw")
    hours = ["2026-01-01T00:00", "2026-01-01T01:00"]
    body = {
        "latitude": 16.5, "longitude": 80.5, "elevation": 30.0,
        "hourly": {"time": hours} | {v: [1.0, None] for v in om.VARIABLES},
    }  # fmt: skip
    rec = {"params": {"latitude": "16.5000,17.0000", "longitude": "80.5000,82.0000",
                      "end_date": "2026-01-01"},
           "ids": [5408, 5628], "response": [body, body]}  # fmt: skip
    path = tmp_path / "raw" / "stations" / "stations_b00_2026.json.gz"
    path.parent.mkdir(parents=True)
    with gzip.open(path, "wt") as f:
        json.dump(rec, f)
    om.clean("stations", tmp_path / "out")
    h = pd.read_parquet(tmp_path / "out" / "stations_hourly_2026.parquet")
    assert h["id"].tolist() == [5408, 5408, 5628, 5628]
    assert str(h["time_utc"].dt.tz) == "UTC" and h["temperature_2m"].isna().sum() == 2
    loc = pd.read_parquet(tmp_path / "out" / "stations_locations.parquet")
    assert loc["elevation_m"].tolist() == [30.0, 30.0] and loc["lat"].tolist() == [
        16.5,
        17.0,
    ]
