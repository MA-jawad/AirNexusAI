"""OpenAQ /latest fallback for stations whose /measurements fail (docs/live_fallback.md).

- A /latest value fills an hour the measured readings lack, marked source = "openaq_latest".
- It never touches an hour that holds measured readings, complete or not.
- Measured readings that arrive later replace it.
- The daily map, the forecast's training data and the typical daily cycle leave these hours out.

Run: .venv/bin/python -m pytest tests/test_live_latest_fallback.py
"""

import pandas as pd
import pytest

from ml import forecast_features as fb
from pipeline import clean_openaq as co
from pipeline import grid_pm25, pm25_cycle
from pipeline import openaq_latest as ol

LOC, SENSOR = 5408, 1
SENSORS = pd.DataFrame(
    {"location_id": [LOC], "sensor_id": [SENSOR], "parameter": ["pm25"], "units": ["µg/m³"]}
)
UTC = pd.Timestamp


def measured(values, start):
    """15-min PM2.5 readings from /measurements (stamps = reading starts, UTC, no zone)."""
    times = pd.date_range(start, periods=len(values), freq="15min")
    return pd.DataFrame(
        {
            "location_id": LOC,
            "sensor_id": SENSOR,
            "parameter": "pm25",
            "raw_unit": "µg/m³",
            "raw_value": values,
            "reading_utc": times,
            "kind": ol.MEASURED,
        }
    )


def latest(*pairs):
    """/latest answers (stamp, value) parsed the way the hourly run does."""
    newest = pd.DataFrame(
        {
            "sensor_id": SENSOR,
            "location_id": LOC,
            "newest_utc": [pd.Timestamp(t) for t, _ in pairs],
            "latest_value": [v for _, v in pairs],
        }
    )
    return ol.latest_fallback(newest, SENSORS, {LOC})


@pytest.fixture
def history():
    # 24 h of history up to 5 Oct 18:15 UTC (the archive ends at 6 Oct 00:00 IST).
    raw = measured([40.0] * 96, "2026-10-04 18:30").drop(columns="kind")
    return co.add_flags(co.hourly_means(co.readings_connection(raw)))


@pytest.fixture
def live():
    # Live measured readings: three complete IST hours (labels 18:30, 19:30, 20:30 UTC).
    return ol.append_readings(measured([], "2026-10-05 18:30"), measured([40.0] * 12, "2026-10-05 18:30"))


def hour(table, label):
    return table[(table["parameter"] == "pm25") & (table["time_utc"] == UTC(label, tz="UTC"))]


def test_latest_fallback_parses_latest_rows():
    newest = pd.DataFrame(
        {
            "sensor_id": [SENSOR, 2, 3],
            "location_id": [LOC, LOC, 9999],
            "newest_utc": [UTC("2026-10-05 21:45")] * 3,
            "latest_value": [99.0, None, 50.0],
        }
    )
    sensors = pd.concat([SENSORS, SENSORS.assign(sensor_id=2), SENSORS.assign(sensor_id=3, location_id=9999)])
    out = ol.latest_fallback(newest, sensors, {LOC})
    assert out[ol.RAW_COLUMNS].to_dict("records") == [
        {
            "location_id": LOC,
            "sensor_id": SENSOR,
            "parameter": "pm25",
            "raw_unit": "µg/m³",
            "raw_value": 99.0,
            "reading_utc": UTC("2026-10-05 21:45"),
        }
    ]  # no value -> dropped; location not failing -> dropped
    assert (out["kind"] == ol.LATEST).all()


def test_latest_value_fills_an_hour_the_measurements_lack(live, history):
    # Two runs' /latest values: 21:45 (hour 21:30) and 22:45 (hour 22:30, still open).
    readings = ol.append_readings(live, latest(("2026-10-05 21:45", 99.0), ("2026-10-05 22:45", 77.0)))
    assert len(readings) == len(live) + 2
    hourly, _, _ = ol.build_live_tables(readings, history)

    filled = hour(hourly, "2026-10-05 21:30")
    assert filled["value"].tolist() == [99.0]
    assert filled["n_readings"].tolist() == [1]
    assert filled["source"].tolist() == [co.LATEST_ONLY_SOURCE]
    assert filled["valid"].tolist() == [True]  # the app shows it; the source column marks it
    # The measured hours are untouched and keep their own source.
    for label in ("2026-10-05 18:30", "2026-10-05 19:30", "2026-10-05 20:30"):
        h = hour(hourly, label)
        assert h["value"].tolist() == [40.0] and h["n_readings"].tolist() == [4]
        assert h["source"].tolist() == ["openaq"]
    assert hour(hourly, "2026-10-05 22:30").empty  # newest hour held back as usual


def test_latest_value_leaves_complete_and_partly_measured_hours_alone(history):
    # Hours 18:30 and 20:30 complete; hour 19:30 measured but incomplete (its 20:15 reading is missing).
    m = measured([40.0 + i % 3 for i in range(12)], "2026-10-05 18:30")
    live = ol.append_readings(measured([], "2026-10-05 18:30"), m[m["reading_utc"] != UTC("2026-10-05 20:15")])
    before, _, _ = ol.build_live_tables(live, history)
    # /latest values: one at a measured stamp, one at the missing stamp of the partly measured hour.
    readings = ol.append_readings(live, latest(("2026-10-05 18:45", 500.0), ("2026-10-05 20:15", 500.0)))
    pd.testing.assert_frame_equal(readings, live)
    after, _, _ = ol.build_live_tables(readings, history)
    pd.testing.assert_frame_equal(after, before)
    assert co.LATEST_ONLY_SOURCE not in set(after["source"])


def test_measured_readings_later_replace_the_latest_value(live, history):
    readings = ol.append_readings(live, latest(("2026-10-05 21:45", 99.0)))
    # The endpoint recovers: the full hour 21:30 (and the next one) arrives.
    readings = ol.append_readings(readings, measured([42.0] * 8, "2026-10-05 21:30"))
    assert (readings["kind"] == ol.MEASURED).all()
    hourly, _, _ = ol.build_live_tables(readings, history)
    h = hour(hourly, "2026-10-05 21:30")
    assert h["value"].tolist() == [42.0] and h["n_readings"].tolist() == [4]
    assert h["source"].tolist() == ["openaq"]


def test_an_hour_is_never_mixed(live):
    readings = ol.append_readings(live, latest(("2026-10-05 21:45", 99.0)))
    readings = ol.append_readings(readings, measured([42.0], "2026-10-05 21:30"))  # one measured reading
    hour_kinds = readings.groupby(ol.ist_hour(readings["reading_utc"]))["kind"].nunique()
    assert (hour_kinds == 1).all()
    assert readings[readings["kind"] == ol.LATEST].empty


def test_held_until_ignores_latest_values(live):
    readings = ol.append_readings(live, latest(("2026-10-06 03:45", 99.0)))
    stations = pd.DataFrame({"station_id": [LOC], "last_reading_utc": [UTC("2026-10-05 18:15", tz="UTC")]})
    held = ol.held_until(SENSORS, stations, readings)
    assert held[SENSOR] == UTC("2026-10-05 21:15")  # the newest measured reading, so it backfills


# --------------------------------------------------------------------------- map and model readers


@pytest.fixture
def processed(tmp_path):
    """hourly.parquet (station 1) + live_hourly.parquet: station 1 measured, station 2 /latest only."""

    def rows(station, start, n, source):
        t = pd.date_range(start, periods=n, freq="h", tz="UTC")
        return pd.DataFrame(
            {
                "station_id": station,
                "time_utc": t,
                "parameter": "pm25",
                "value": [30.0 + i % 5 for i in range(n)],
                "flag": "ok",
                "valid": True,
                "n_readings": 4 if source != co.LATEST_ONLY_SOURCE else 1,
                "source": source,
            }
        ).astype({"station_id": "int32", "n_readings": "int8"})

    rows(1, "2026-10-02 18:30", 72, "openaq").to_parquet(tmp_path / "hourly.parquet", index=False)
    pd.concat([rows(1, "2026-10-05 18:30", 48, "openaq"), rows(2, "2026-10-05 18:30", 48, co.LATEST_ONLY_SOURCE)]).to_parquet(
        tmp_path / "live_hourly.parquet", index=False
    )
    return tmp_path


def test_map_and_model_readers_drop_latest_only_hours(processed):
    assert set(grid_pm25.hourly_pm25(processed)["station_id"]) == {1}
    assert set(fb.hourly_pm25(processed)["station_id"]) == {1}
    cycle = pm25_cycle.day_ratios([processed / "hourly.parquet", processed / "live_hourly.parquet"])
    assert set(cycle["station_id"]) == {1}


def test_not_latest_only_helper():
    df = pd.DataFrame({"source": ["openaq", co.LATEST_ONLY_SOURCE, None, "cpcb", "mixed"]})
    kept = co.not_latest_only(df)["source"]
    assert len(kept) == 4 and co.LATEST_ONLY_SOURCE not in set(kept) and kept.isna().sum() == 1
    assert len(co.not_latest_only(pd.DataFrame({"x": [1]}))) == 1
