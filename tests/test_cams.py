"""Tests for CAMS (pipeline/cams.py, backend/services/cams.py).
Run: .venv/bin/python -m pytest tests/test_cams.py
"""

import gzip
import json
import time
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from backend.services import cams as cs
from pipeline import cams as pc


def ledger(path, rows):
    lines = ["time_utc,weight,request"] + [
        f"{datetime.fromtimestamp(t, UTC).isoformat()},{w},{what}"
        for t, w, what in rows
    ]
    path.write_text("\n".join(lines) + "\n")


def test_shared_budget_counts_own_rows_and_the_total(tmp_path):
    now = time.time()
    f = tmp_path / "ledger.csv"
    # The grid download spent 8,000 today; we spent 1,800.
    ledger(f, [(now - 3600 * k, 1000, f"grid_b0{k}_2020.json.gz") for k in range(1, 9)]
           + [(now - 7200, 1800, "cams_b00_2025.json.gz")])  # fmt: skip
    b = pc.SharedBudget(f)
    assert b.wait_for(50, now) == 0  # 1,850 own, 9,850 total: fits
    assert b.wait_for(150, now) > 0  # own cap 1,900
    ledger(f, [(now - 600, 9800, "grid_b00_2020.json.gz")])
    b = pc.SharedBudget(f)
    assert b.wait_for(150, now) > 0  # total cap 9,900, even with no own rows
    b.record(10, "cams_b01_2025.json.gz")
    assert any(w == 10 for _, w in b.mine)  # recorded and re-read


def test_frames_put_hh00_utc_in_the_hour_labelled_30_min_before(tmp_path, monkeypatch):
    locs = pd.DataFrame({"id": [7], "lat": [16.5], "lon": [80.6]})
    monkeypatch.setattr(pc, "station_locations", lambda: locs)
    f = tmp_path / "cams_b00_2026.json.gz"
    body = {
        "hourly": {
            "time": ["2026-10-01T00:00", "2026-10-01T01:00"],
            "pm2_5": [40.0, 42.0],
            "pm10": [60.0, None],
        }
    }
    with gzip.open(f, "wt") as fh:
        json.dump(
            {
                "params": {"latitude": "16.5000", "longitude": "80.6000"},
                "response": [body],
            },
            fh,
        )
    d = pc.frames([f], ["pm2_5", "pm10"])
    assert d["station_id"].tolist() == [7, 7]
    assert d["time_utc"].iat[0] == pd.Timestamp("2026-09-30 23:30", tz="UTC")
    assert d["pm2_5"].tolist() == [40.0, 42.0] and np.isnan(d["pm10"].iat[1])


def test_cams_service_corrects_per_station_and_labels(tmp_path):
    data = tmp_path / "processed"  # the bias file sits in ../models, as in data/
    data.mkdir()
    (data / "cams").mkdir()
    label = pd.Timestamp("2026-10-16 18:30", tz="UTC")
    pd.DataFrame({
        "station_id": [1, 2], "time_utc": [label, label], "pm2_5": [50.0, 50.0], "pm10": [70.0, None],
        "fetched_utc": [pd.Timestamp("2026-10-16 19:25", tz="UTC")] * 2,
    }).to_parquet(data / "cams" / "stations_forecast.parquet")  # fmt: skip
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "cams_bias.json").write_text(json.dumps({
        "pooled": {"a": 20.0, "b": 0.5}, "stations": {"1": {"a": 0.0, "b": 0.8}}}))  # fmt: skip
    out = cs.CamsService(data).now(datetime(2026, 10, 16, 19, 10, tzinfo=UTC))
    assert (
        out.time_utc == label
        and out.label == cs.LABEL
        and "not a measurement" in out.label
    )
    by = {s.station_id: s for s in out.stations}
    assert by[1].pm25 == 40.0 and by[2].pm25 == 45.0  # own fit; pooled for station 2
    assert by[1].pm25_raw == 50.0 and by[2].pm10_raw is None
    with pytest.raises(cs.CamsUnavailable):
        cs.CamsService(data).now(datetime(2026, 11, 1, tzinfo=UTC))


def test_cams_api(tmp_path):
    from fastapi.testclient import TestClient

    from backend.config import Settings
    from backend.main import create_app
    from tests.test_api import aqi_rows, hourly_rows, station_rows

    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    api = TestClient(create_app(Settings(data_dir=tmp_path)))
    assert api.get("/api/v1/cams").status_code == 503  # no forecast file yet
    (tmp_path / "cams").mkdir()
    label = pd.Timestamp("2026-10-17 18:30", tz="UTC")
    pd.DataFrame({"station_id": [1], "time_utc": [label], "pm2_5": [30.0], "pm10": [None],
                  "fetched_utc": [label]}).to_parquet(tmp_path / "cams" / "stations_forecast.parquet")  # fmt: skip
    r = api.get("/api/v1/cams", params={"time": "2026-10-17T19:00:00"})  # no zone = UTC
    assert r.status_code == 200 and r.json()["time_utc"].startswith("2026-10-17T18:30")
    assert (
        api.get("/api/v1/cams", params={"time": "2026-10-20T19:00:00Z"}).status_code
        == 503
    )
