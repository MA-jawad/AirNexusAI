"""Tests for pipeline/clean_history.py: the merge of OpenAQ and CPCB readings.

Run: .venv/bin/python -m pytest tests/test_clean_history.py
"""

import gzip

import pandas as pd
import pytest

from pipeline import clean_history as ch

IST = pd.Timedelta(minutes=330)


def openaq_day(root, location_id, day, rows):
    """One OpenAQ archive day file. rows: (sensor_id, IST "HH:MM", parameter, units, value)."""
    y, m, d = day.split("-")
    path = (
        root
        / f"locationid={location_id}/year={y}/month={m}/location-{location_id}-{y}{m}{d}.csv.gz"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["location_id,sensors_id,location,datetime,lat,lon,parameter,units,value"]
    for sensor, hhmm, parameter, units, value in rows:
        lines.append(f'{location_id},{sensor},"X - APPCB",{day}T{hhmm}:00+05:30,16.5,80.5,'
                     f"{parameter},{units},{value}")  # fmt: skip
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def cpcb(rows, site=1406, station=5408):
    """CPCB readings as pipeline.cpcb_manual writes them. rows: (IST stamp, parameter, value)."""
    units = {"co": "mg/m³", "temperature": "°C"}
    return pd.DataFrame(
        [
            (station, -(site * 100 + 1), p, units.get(p, "µg/m³"), v, pd.Timestamp(t) - IST, site)
            for t, p, v in rows
        ],
        columns=["location_id", "sensor_id", "parameter", "raw_unit", "raw_value",
                 "reading_utc", "cpcb_site_id"],
    )  # fmt: skip


def run_merge(tmp_path):
    raw = tmp_path / "openaq"
    # Overlap outside the 2026 window: CPCB wins. 15:00 is OpenAQ-only (a mixed hour).
    openaq_day(raw, 5408, "2025-03-15", [(1, "14:00", "pm25", "µg/m³", 99),
                                         (1, "15:00", "pm25", "µg/m³", 30)])  # fmt: skip
    # In the 2026 window OpenAQ wins; CPCB CO only where OpenAQ has none.
    openaq_day(raw, 5408, "2026-02-01", [(1, "10:00", "pm25", "µg/m³", 41.6),
                                         (2, "11:00", "co", "ppb", 0.62)])  # fmt: skip
    # OpenAQ one slot late (Jul 2026): its 10:00 reading is really CPCB's 09:45.
    openaq_day(raw, 6276317, "2026-07-01", [(3, "10:00", "pm25", "µg/m³", 25)])
    readings = pd.concat([
        cpcb([("2025-03-15 14:00", "pm25", 40), ("2025-03-15 14:15", "pm25", 40),
              ("2025-03-15 15:15", "pm25", 32)]),
        cpcb([("2026-02-01 10:00", "pm25", 41), ("2026-02-01 11:00", "co", 0),
              ("2026-02-01 11:15", "co", 0), ("2026-02-01 12:00", "co", 1),
              ("2026-02-01 12:00", "temperature", 28)]),
        cpcb([("2024-05-01 10:00", "pm25", 55)], site=5666, station=3409373),
        cpcb([("2025-05-01 10:00", "pm25", 35)], site=5666, station=3409373),
    ])  # fmt: skip
    cpcb_path = tmp_path / "cpcb.parquet"
    readings.to_parquet(cpcb_path, index=False)
    stations = tmp_path / "ap_stations.csv"
    pd.DataFrame(
        {
            "location_id": [5408, 6276317, 3409373],
            "name": ["A", "N", "V"],
            "station": ["A", "N", "V"],
            "city": ["A", "N", "V"],
            "latitude": 16.5,
            "longitude": 80.5,
        }
    ).to_csv(stations, index=False)
    out = tmp_path / "out"
    ch.main(raw / "locationid=*/year=*/month=*/*.gz", cpcb_path, stations, out)
    hourly = pd.read_parquet(out / "hourly.parquet")
    hourly["ist"] = (
        hourly["time_utc"].dt.tz_convert("Asia/Kolkata").dt.strftime("%Y-%m-%d %H:%M")
    )
    return hourly.set_index(["station_id", "parameter", "ist"]), out


@pytest.fixture
def merged(tmp_path):
    return run_merge(tmp_path)


def test_cpcb_wins_outside_the_2026_window(merged):
    h, _ = merged
    row = h.loc[(5408, "pm25", "2025-03-15 14:00")]
    assert row["value"] == 40 and row["source"] == "cpcb" and row["n_readings"] == 2
    mixed = h.loc[(5408, "pm25", "2025-03-15 15:00")]
    assert mixed["value"] == 31 and mixed["source"] == "mixed"


def test_openaq_wins_in_the_2026_window_and_damaged_cpcb_is_flagged(merged):
    h, _ = merged
    assert h.loc[(5408, "pm25", "2026-02-01 10:00"), "value"] == pytest.approx(41.6)
    # 11:00: OpenAQ's CO covers the hour, so CPCB's whole-number CO (0) is dropped.
    co_11 = h.loc[(5408, "co", "2026-02-01 11:00")]
    assert co_11["value"] == pytest.approx(0.62) and co_11["source"] == "openaq"
    assert co_11["flag"] == "ok"
    # 12:00: CPCB alone; CO is damaged by the truncation, temperature isn't.
    assert h.loc[(5408, "co", "2026-02-01 12:00"), "flag"] == "suspect_period"
    assert h.loc[(5408, "temperature", "2026-02-01 12:00"), "flag"] == "ok"


def test_openaq_late_period_moved_back_15_min(merged):
    h, _ = merged
    assert h.loc[(6276317, "pm25", "2026-07-01 09:00"), "value"] == 25
    assert (6276317, "pm25", "2026-07-01 10:00") not in h.index


def test_site_5666_merged_from_its_start(merged):
    h, _ = merged
    vaik = h.loc[3409373].reset_index()
    assert vaik["ist"].tolist() == ["2024-05-01 10:00", "2025-05-01 10:00"]


def test_held_back_site_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(ch, "HELD_BACK", [(5666, "2025-01-01 00:00")])
    h, _ = run_merge(tmp_path)
    assert h.loc[3409373].reset_index()["ist"].tolist() == ["2025-05-01 10:00"]


def test_outputs(merged):
    _, out = merged
    readings = pd.read_parquet(out / "readings.parquet")
    assert set(readings["source"]) == {"cpcb", "openaq"}
    report = pd.read_csv(out / "merge_report.csv").set_index("station_id")
    assert report.loc[6276317, "openaq_moved_back"] == 1
    assert report.loc[5408, "both_openaq_kept"] == 2  # PM2.5 10:00 and CO 11:00
    assert report.loc[5408, "problem_dropped"] == 1  # CPCB's CO at 11:15
