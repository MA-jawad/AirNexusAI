"""Tests for pipeline/openaq_latest.py without network: readings -> live tables.

Run: .venv/bin/python -m pytest tests/test_openaq_latest.py
"""

import pandas as pd
import pytest

from pipeline import clean_openaq as co
from pipeline import openaq_latest as ol


def readings(sensor_id, parameter, unit, values, start, location_id=5408):
    """15-min readings (timestamps = reading starts, UTC without zone) every 15 minutes."""
    times = pd.date_range(start, periods=len(values), freq="15min")
    return pd.DataFrame(
        {
            "location_id": location_id,
            "sensor_id": sensor_id,
            "parameter": parameter,
            "raw_unit": unit,
            "raw_value": values,
            "reading_utc": times,
        }
    )


def history_from(raw: pd.DataFrame) -> pd.DataFrame:
    """A small 'hourly.parquet' built with the history's own code."""
    return co.add_flags(co.hourly_means(co.readings_connection(raw)))


def test_append_readings_drops_duplicates_keeping_the_newest_fetch():
    old = readings(1, "pm25", "µg/m³", [10.0, 20.0], "2026-10-06 00:15").assign(
        fetched_at_utc=1
    )
    new = readings(1, "pm25", "µg/m³", [21.0, 30.0], "2026-10-06 00:30").assign(
        fetched_at_utc=2
    )
    both = ol.append_readings(old, new)
    assert both["raw_value"].tolist() == [10.0, 21.0, 30.0]


def test_boundary_hour_pools_history_and_live_readings():
    # History holds two readings of the hour 00:00-01:00 IST (label 18:30 UTC), live the
    # other two.
    hist = history_from(readings(1, "pm25", "µg/m³", [10.0, 10.0], "2026-10-05 18:30"))
    live = co.hourly_means(
        co.readings_connection(
            readings(1, "pm25", "µg/m³", [20.0, 20.0], "2026-10-05 19:00")
        )
    )
    pooled = ol.pool_boundary_hours(hist, live)
    row = pooled.set_index("time_utc").loc[pd.Timestamp("2026-10-05 18:30", tz="UTC")]
    assert row["value"] == pytest.approx(15.0)
    assert row["n_readings"] == 4


def test_live_tables_have_the_history_format_and_an_aqi():
    start = "2026-10-05 00:15"
    hours = 4 * 40  # 40 hours of 15-min readings
    raw = pd.concat(
        [
            readings(1, "pm25", "µg/m³", [45.0 + i % 3 for i in range(hours)], start),
            readings(2, "pm10", "µg/m³", [90.0 + i % 5 for i in range(hours)], start),
            readings(3, "no2", "ppb", [20.0 + i % 3 for i in range(hours)], start),
        ]
    )
    cut = pd.Timestamp("2026-10-05 18:30")  # 6 Oct 00:00 IST, where the archive ends
    history = history_from(raw[raw["reading_utc"] <= cut])
    live_raw = raw[raw["reading_utc"] > cut]
    live_hourly, aqi_live, live_stations = ol.build_live_tables(live_raw, history)

    assert list(live_hourly.columns) == list(history.columns)
    assert live_hourly.dtypes.to_dict() == history.dtypes.to_dict()
    assert live_hourly["time_utc"].min() == pd.Timestamp("2026-10-05 18:30", tz="UTC")
    assert set(live_hourly["flag"]) <= set(co.FLAGS)
    # The first live hour's 24-h window reaches back into the history.
    assert (
        aqi_live["aqi"].notna().all()
        and aqi_live["time_utc"].min() == live_hourly["time_utc"].min()
    )
    assert live_stations.set_index("station_id")["last_reading_utc"].iat[
        0
    ] == pd.Timestamp(live_raw["reading_utc"].max(), tz="UTC")


def test_newest_hour_held_back_until_its_last_reading_is_in():
    # Readings stamped 00:00..00:45 IST make the 00:00 hour (label 18:30 UTC); a feed that
    # stops at 01:15 IST leaves the 01:00 hour incomplete, so it isn't shown yet.
    start = "2026-10-04 18:30"  # 5 Oct 00:00 IST
    raw = pd.concat(
        [
            readings(1, "pm25", "µg/m³", [40.0] * 4 * 24, start),
            readings(2, "pm10", "µg/m³", [80.0 + i % 4 for i in range(4 * 24)], start),
            readings(3, "no2", "ppb", [20.0 + i % 3 for i in range(4 * 24)], start),
        ]
    )
    history = history_from(raw[raw["reading_utc"] < pd.Timestamp("2026-10-05 12:30")])
    live_raw = raw[raw["reading_utc"] >= pd.Timestamp("2026-10-05 12:30")]
    complete, _, _ = ol.build_live_tables(live_raw, history)
    assert complete["time_utc"].max() == pd.Timestamp("2026-10-05 17:30", tz="UTC")

    partial = live_raw[live_raw["reading_utc"] <= pd.Timestamp("2026-10-05 17:45")]
    hourly, aqi, stations = ol.build_live_tables(partial, history)
    assert hourly["time_utc"].max() == pd.Timestamp("2026-10-05 16:30", tz="UTC")
    assert aqi["time_utc"].max() == pd.Timestamp("2026-10-05 16:30", tz="UTC")
    assert stations["last_reading_utc"].iat[0] == pd.Timestamp(
        "2026-10-05 17:45", tz="UTC"
    )


def test_held_until_takes_the_later_of_history_and_live():
    sensors = pd.DataFrame(
        {
            "location_id": [5408, 5596],
            "sensor_id": [1, 2],
            "parameter": ["pm25", "pm25"],
        }
    )
    stations = pd.DataFrame(
        {
            "station_id": [5408],
            "last_reading_utc": [pd.Timestamp("2026-10-05 18:30", tz="UTC")],
        }
    )
    live = pd.DataFrame(
        {"sensor_id": [1], "reading_utc": [pd.Timestamp("2026-10-07 14:30")]}
    )
    held = ol.held_until(sensors, stations, live)
    assert held[1] == pd.Timestamp("2026-10-07 14:30")
    assert held[2] == pd.Timestamp("2026-10-05 18:30")  # alias 5596 -> station 5408


def test_long_failing_locations_are_tried_once_a_day(tmp_path):
    t0 = pd.Timestamp("2026-10-10 00:00", tz="UTC")
    state = ol.update_failing({}, set(), {7, 8}, t0)  # both fail
    assert state[7] == {"since": t0, "last_try": t0}
    later = t0 + pd.Timedelta(days=6)
    assert not ol.slowed(state[7], later)  # < 7 days: still every hour
    state = ol.update_failing(state, {8}, {7}, later)  # 8 works again
    assert 8 not in state and state[7]["since"] == t0
    week = t0 + pd.Timedelta(days=7, hours=1)
    state = ol.update_failing(state, set(), {7}, week)
    assert ol.slowed(state[7], week + pd.Timedelta(hours=23))  # checked once a day
    assert not ol.slowed(state[7], week + pd.Timedelta(hours=24))
    path = tmp_path / "failing.json"
    ol.save_failing(state, path)
    assert (
        ol.load_failing(path) == state and ol.load_failing(tmp_path / "none.json") == {}
    )
