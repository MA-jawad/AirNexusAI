"""Tests for pipeline/clean_openaq.py on small made-up archive files.

Run: .venv/bin/python -m pytest tests/test_clean_openaq.py
"""

import gzip

import numpy as np
import pandas as pd
import pytest

from pipeline import clean_openaq as co

HEADER = ["location_id", "sensors_id", "location", "datetime", "lat", "lon", "parameter",
          "units", "value"]  # fmt: skip


def write_day(root, location_id, day, rows, old_style=False):
    """One archive day file. rows: (sensor_id, IST "HH:MM", parameter, units, value).

    old_style mimics 2018-2022 files (only the location name quoted); new files quote all.
    """
    y, m, d = day.split("-")
    path = (
        root
        / f"locationid={location_id}/year={y}/month={m}/location-{location_id}-{y}{m}{d}.csv.gz"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    q = lambda f: f'"{f}"'
    lines = [",".join(HEADER if old_style else map(q, HEADER))]
    for sensor, hhmm, parameter, units, value in rows:
        fields = [location_id, sensor, q(f"Test, City - APPCB-{location_id}"),
                  f"{day}T{hhmm}:00+05:30", 16.5, 80.5, parameter, units, value]  # fmt: skip
        if not old_style:
            fields = [f if i == 2 else q(f) for i, f in enumerate(fields)]
        lines.append(",".join(map(str, fields)))
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def load_hourly(root):
    return co.hourly_means(
        co.load_readings(str(root / "locationid=*/year=*/month=*/*.gz"))
    )


def make_hourly(
    parameter,
    values,
    station_id=5408,
    start="2025-01-01",
    unit="µg/m³",
    source="openaq",
):
    """Hourly rows as hourly_means() returns them, one per value, starting at `start` UTC."""
    n = len(values)
    return pd.DataFrame(
        {
            "station_id": station_id,
            "parameter": parameter,
            "time_utc": pd.date_range(start, periods=n, freq="h", tz="UTC"),
            "unit": unit,
            "value": values,
            "n_readings": 4,
            "n_rejected": 0,
            "source_location_id": station_id,
            "sensor_id": 1,
            "source": source,
        }
    )


def test_readings_go_to_ist_clock_hours_starting_at_reading(tmp_path):
    # Hours are IST clock hours stored in UTC: 00:00-01:00 IST is labelled 18:30 UTC the day
    # before. A reading's stamp marks the START of its 15 minutes (as in CPCB's 1-hour
    # files), so 00:00..00:45 IST make the 00:00 hour and 01:00 starts the next one.
    write_day(tmp_path, 5408, "2025-03-15", [
        (1, "00:00", "pm25", "µg/m³", 10), (1, "00:15", "pm25", "µg/m³", 20),
        (1, "00:30", "pm25", "µg/m³", 30), (1, "00:45", "pm25", "µg/m³", 40),
        (1, "01:00", "pm25", "µg/m³", 50),
    ])  # fmt: skip
    h = load_hourly(tmp_path).set_index("time_utc")
    assert h.loc[pd.Timestamp("2025-03-14 18:30", tz="UTC"), "value"] == 25
    assert h.loc[pd.Timestamp("2025-03-14 19:30", tz="UTC"), "value"] == 50
    assert h["n_readings"].tolist() == [4, 1]


def test_units_fixed_per_sensor_and_amaravati_merged(tmp_path):
    write_day(tmp_path, 5596, "2021-01-01", [
        (11, "08:45", "co", "µg/m³", 800), (12, "08:45", "no2", "µg/m³", 20),
    ], old_style=True)  # fmt: skip
    write_day(tmp_path, 5408, "2025-03-15", [
        (21, "08:45", "co", "ppb", 0.5), (22, "08:45", "no2", "ppb", 18),
        (23, "08:45", "nox", "ppb", 0.02),
    ])  # fmt: skip
    h = load_hourly(tmp_path).set_index(["source_location_id", "parameter"])
    assert set(h["station_id"]) == {5408}
    assert h.loc[(5596, "co"), "value"] == pytest.approx(0.8)  # µg/m³ -> mg/m³
    assert h.loc[(5408, "co"), "value"] == pytest.approx(0.5)  # "ppb" label ignored
    assert h.loc[(5408, "no2"), "value"] == 18
    assert h.loc[(5596, "co"), "unit"] == h.loc[(5408, "co"), "unit"] == "mg/m³"
    assert h.loc[(5408, "nox"), "unit"] == "ppb"
    assert h.loc[(5408, "nox"), "value"] == pytest.approx(20)  # ppm -> ppb


def test_unknown_unit_label_stops_the_run(tmp_path):
    write_day(tmp_path, 5408, "2025-03-15", [(1, "08:45", "pm25", "ppm", 1)])
    with pytest.raises(ValueError, match="no unit rule"):
        load_hourly(tmp_path)


def test_out_of_range_readings_left_out_of_hourly_mean(tmp_path):
    write_day(tmp_path, 5408, "2025-03-15", [
        (1, "08:00", "pm10", "µg/m³", 50), (1, "08:15", "pm10", "µg/m³", 99999),
        (1, "08:30", "pm10", "µg/m³", 60), (1, "08:45", "pm10", "µg/m³", -5),
        (1, "10:30", "pm10", "µg/m³", 1e27),
    ])  # fmt: skip
    h = co.add_flags(load_hourly(tmp_path))
    good, junk = h.iloc[0], h.iloc[1]
    assert (good["value"], good["n_readings"], good["n_rejected"]) == (55, 2, 2)
    assert good["flag"] == "ok"
    assert (
        np.isnan(junk["value"]) and junk["flag"] == "out_of_range" and not junk["valid"]
    )


def test_stuck_needs_six_equal_hours_in_a_row():
    six = make_hourly("pm25", [30, 41.2, 41.2, 41.2, 41.2, 41.2, 41.2, 35])
    five = make_hourly("pm25", [30, 41.2, 41.2, 41.2, 41.2, 41.2, 35], station_id=5609)
    h = co.add_flags(pd.concat([six, five]))
    assert h[h["station_id"] == 5408]["flag"].tolist() == ["ok"] + ["stuck"] * 6 + [
        "ok"
    ]
    assert (h[h["station_id"] == 5609]["flag"] == "ok").all()
    assert not h[h["flag"] == "stuck"]["valid"].any()


def test_stuck_run_broken_by_missing_hour():
    h = make_hourly("pm25", [41.2] * 6)
    h = h.drop(index=3)  # gap: 3 + 2 hours, never 6 in a row
    assert (co.add_flags(h)["flag"] == "ok").all()


def test_spike_flagged_but_kept_valid():
    rng = np.random.default_rng(0)
    values = 40 + rng.normal(0, 3, 30)
    values[15] = 400
    h = co.add_flags(make_hourly("pm25", values))
    assert h["flag"].tolist() == ["ok"] * 15 + ["spike"] + ["ok"] * 14
    assert h["valid"].all()


def test_pm25_above_pm10_flags_both_rows():
    pm25 = make_hourly("pm25", [80, 30])
    pm10 = make_hourly("pm10", [60, 60])
    h = co.add_flags(pd.concat([pm25, pm10]))
    first_hour = h["time_utc"] == h["time_utc"].min()
    assert (h[first_hour]["flag"] == "pm25_gt_pm10").all()
    assert (h[~first_hour]["flag"] == "ok").all()
    assert h["valid"].all()


def test_unknown_unit_is_never_valid():
    h = co.add_flags(make_hourly("pm25", [20.0, 30.0], unit="unknown"))
    assert (h["flag"] == "unit_unknown").all() and not h["valid"].any()


def test_nox_converted_to_ppb_per_source(tmp_path):
    # OpenAQ labels NOx "ppb" but delivers ppm; CPCB's "ppb" is right (10 Oct 2026).
    write_day(tmp_path, 5408, "2025-03-15", [(9, "00:00", "nox", "ppb", 0.0123)])
    h = load_hourly(tmp_path)
    assert h["value"].iat[0] == pytest.approx(12.3) and h["unit"].iat[0] == "ppb"
    assert co.unit_rules("cpcb")[("nox", "ppb")][1] == 1.0


def test_source_period_flags_only_hours_of_that_source(monkeypatch):
    period = co.SuspectPeriod(
        "2025-01-01 00:00", "2025-01-01 02:00", "t", source="cpcb"
    )
    monkeypatch.setattr(co, "SUSPECT_PERIODS", [period])
    h = co.add_flags(
        pd.concat(
            [
                make_hourly("co", [0.5, 0.6], source="cpcb", unit="mg/m³"),
                make_hourly("co", [0.5, 0.6], station_id=5609, unit="mg/m³"),
            ]
        )
    )
    flags = h.groupby("source")["flag"].agg(set).to_dict()
    assert flags == {"cpcb": {"suspect_period"}, "openaq": {"ok"}}


def test_main_writes_outputs_and_merges_station_list(tmp_path):
    raw = tmp_path / "raw"
    write_day(
        raw, 5596, "2021-01-01", [(11, "08:45", "pm25", "µg/m³", 50)], old_style=True
    )
    write_day(raw, 5408, "2025-03-15", [(21, "08:45", "pm25", "µg/m³", 40)])
    stations_csv = tmp_path / "ap_stations.csv"
    pd.DataFrame(
        {
            "location_id": [5408, 5596],
            "name": ["Secretariat, Amaravati - APPCB"] * 2,
            "station": ["Secretariat"] * 2,
            "city": ["Amaravati"] * 2,
            "latitude": [16.515] * 2,
            "longitude": [80.518] * 2,
        }
    ).to_csv(stations_csv, index=False)
    out = tmp_path / "out"

    co.main(raw / "locationid=*/year=*/month=*/*.gz", stations_csv, out)

    for name in ["hourly.parquet", "stations.parquet", "unit_rules.csv",
                 "units_evidence.csv", "clean_report.csv"]:  # fmt: skip
        assert (out / name).exists(), name
    st = pd.read_parquet(out / "stations.parquet")
    assert st["station_id"].tolist() == [5408]
    assert st["source_location_ids"].iat[0] == "5408,5596"
    assert st["n_hours_pm25"].iat[0] == 2
    assert st["last_reading_utc"].iat[0] == pd.Timestamp("2025-03-15 03:15", tz="UTC")


def test_suspect_period_is_invalid_for_pollutants_only():
    co_2018 = make_hourly("co", [31.0, 29.0], start="2018-04-01", unit="mg/m³")
    rh_2018 = make_hourly(
        "relativehumidity", [60.0, 62.0], start="2018-04-01", unit="%"
    )
    co_later = make_hourly("co", [0.7, 0.6], start="2018-04-16", unit="mg/m³")
    h = co.add_flags(pd.concat([co_2018, rh_2018, co_later]))
    suspect = h["flag"] == "suspect_period"
    assert set(h[suspect]["time_utc"].dt.day) == {1}
    assert set(h[suspect]["parameter"]) == {"co"}
    assert not h[suspect]["valid"].any()
    assert (h[~suspect]["flag"] == "ok").all()


def test_suspect_period_can_target_one_station_and_parameter(monkeypatch):
    period = co.SuspectPeriod(
        "2025-01-01 01:00", "2025-01-01 03:00", "test", 5609, ("pm10",)
    )
    monkeypatch.setattr(co, "SUSPECT_PERIODS", [period])
    h = co.add_flags(
        pd.concat(
            [
                make_hourly("pm10", [50.0, 60.0, 70.0, 80.0], station_id=5609),
                make_hourly("pm25", [20.0, 21.0, 22.0, 23.0], station_id=5609),
                make_hourly("pm10", [50.0, 60.0, 70.0, 80.0], station_id=5628),
            ]
        )
    )
    suspect = h[h["flag"] == "suspect_period"]
    assert (
        list(zip(suspect["station_id"], suspect["parameter"])) == [(5609, "pm10")] * 2
    )
    assert suspect["time_utc"].dt.hour.tolist() == [1, 2]


def cpcb_readings_connection(rows):
    """Connection with table `readings` from CPCB-style rows: (station, IST stamp, parameter,
    unit label, value)."""
    con = co.duckdb.connect()
    raw = pd.DataFrame(
        [
            (s, -1, p, u, v, pd.Timestamp(t) - pd.Timedelta(minutes=330))
            for s, t, p, u, v in rows
        ],
        columns=["location_id", "sensor_id", "parameter", "raw_unit", "raw_value",
                 "reading_utc"],
    )  # fmt: skip
    con.register("raw_df", raw)
    con.execute("CREATE TABLE raw AS SELECT * FROM raw_df")
    co.prepare_readings(con, source="cpcb")
    return con


def series(station, start, parameter, unit, values):
    stamps = pd.date_range(start, periods=len(values), freq="15min")
    return [(station, t, parameter, unit, v) for t, v in zip(stamps, values)]


def test_pressure_converted_from_hpa_only_at_listed_stations():
    rows = [
        (6458518, "2026-08-01 10:00", "pressure", "mmHg", 1000.0),
        (6458518, "2026-08-01 10:15", "pressure", "mmHg", 752.0),
        (3409400, "2026-08-01 10:00", "pressure", "mmHg", 1000.0),
    ]
    con = cpcb_readings_connection(rows)
    r = con.sql("SELECT station_id, value, in_range FROM readings ORDER BY ALL").df()
    assert r["value"].tolist() == pytest.approx([1000.0, 750.062, 752.0])
    assert r["in_range"].tolist() == [False, True, True]


def test_weather_fault_days_rain_counter_and_night_radiation():
    rain = 4 * 24  # one day of 15-min readings
    counter = [0.0] * 40 + [2.0] * 12 + [5.0] * 44  # rises, then holds 5 mm for 11 h
    real = [0.0] * 40 + [1.0, 0.5, 2.0, 0.0] * 3 + [0.0] * 44
    night_offset = [30.0] * 20 + [300.0] * 56 + [30.0] * 20  # 25 W/m² before 05:00 IST
    rows = (
        # station 1: a counter on its only wet day -> a counter station
        series(1, "2026-07-01", "rainfall", "mm", counter)
        + series(1, "2026-07-02", "rainfall", "mm", [0.0] * rain)
        # station 2: one counter-like day among five real wet days -> that day only
        + series(2, "2026-07-01", "rainfall", "mm", counter)
        + [x for d in range(2, 7) for x in series(2, f"2026-07-0{d}", "rainfall", "mm", real)]
        + series(3, "2026-07-01", "solar_radiation", "W/mt2", night_offset)
        + series(3, "2026-07-02", "solar_radiation", "W/mt2", [0.0] * 20 + [300.0] * 76)
    )  # fmt: skip
    f = co.weather_fault_days(cpcb_readings_connection(rows))
    got = {(s, str(d.date()), r) for s, d, r in zip(f.station_id, f.ist_date, f.rule)}
    assert got == {
        (1, "2026-07-01", "rain_counter_station"),
        (1, "2026-07-02", "rain_counter_station"),
        (2, "2026-07-01", "rain_counter"),
        (3, "2026-07-01", "radiation_at_night"),
    }


def test_weather_faults_flag_hours():
    rain = make_hourly("rainfall", [0.0] * 48, start="2026-06-30 18:30", unit="mm")
    rh = make_hourly("relativehumidity", [99.0, 99.5, 98.0], unit="%")
    rh.loc[1, "n_rejected"] = 1  # one reading above 100 % in the hour
    fault_days = pd.DataFrame(
        {
            "station_id": [5408],
            "parameter": ["rainfall"],
            "ist_date": [pd.Timestamp("2026-07-01")],
            "rule": ["rain_counter"],
        }
    )
    h = co.add_flags(pd.concat([rain, rh]), fault_days)
    bad = h[h["flag"] == "weather_fault"]
    assert not bad["valid"].any()
    rain_bad = bad[bad["parameter"] == "rainfall"]["time_utc"]
    assert len(rain_bad) == 24  # the IST day 1 Jul: 30 Jun 18:30 - 1 Jul 17:30 UTC
    assert rain_bad.min() == pd.Timestamp("2026-06-30 18:30", tz="UTC")
    assert bad[bad["parameter"] == "relativehumidity"]["value"].tolist() == [99.5]
