"""Tests for pipeline/weather_qa.py on a few made-up readings.

Run: .venv/bin/python -m pytest tests/test_weather_qa.py
"""

import pandas as pd

from pipeline import weather_qa as wq


def readings(parameter, values, station_id=1, start="2025-01-01 00:00", in_range=True):
    times = pd.date_range(start, periods=len(values), freq="15min") - pd.Timedelta(
        minutes=330
    )
    return pd.DataFrame(
        {
            "station_id": station_id,
            "parameter": parameter,
            "reading_utc": times,
            "raw_value": values,
            "value": values,
            "in_range": in_range,
        }
    )


def hourly_of(r, invalid=()):
    """hourly.parquet rows for the readings; `invalid` = (station, parameter) not valid."""
    h = r.assign(
        time_utc=(r["reading_utc"] + pd.Timedelta(minutes=330)).dt.floor("h")
        - pd.Timedelta(minutes=330)
    )[["station_id", "parameter", "time_utc"]].drop_duplicates()
    h["time_utc"] = h["time_utc"].dt.tz_localize("UTC")
    bad = pd.Series(list(zip(h["station_id"], h["parameter"]))).isin(invalid)
    h["valid"] = ~bad.to_numpy()
    return h


def test_flags_raw_and_after_cleaning(tmp_path):
    days = 4 * 24 * 3  # three days of 15-min readings
    pressure = readings("pressure", [1002.0] * days, in_range=False)  # hPa label wrong
    converted = readings("pressure", [1002.0] * days, station_id=3)
    converted["value"] = [750 + i % 7 for i in range(days)]  # converted by the cleaning
    r = pd.concat(
        [
            pressure,
            converted,
            readings("rainfall", [float(i % 90) for i in range(days)]),  # running total
            readings("relativehumidity", [60.0, 101.0] * (days // 2)),
            readings("temperature", [65.0] * days, station_id=2, in_range=False),
        ],
        ignore_index=True,
    )
    r.loc[r["raw_value"] > 100, "in_range"] = r["parameter"] != "relativehumidity"
    path = tmp_path / "readings.parquet"
    r.to_parquet(path, index=False)
    hourly = tmp_path / "hourly.parquet"
    hourly_of(r, invalid=[(1, "rainfall")]).to_parquet(hourly, index=False)

    qa = wq.main(path, hourly, tmp_path).set_index(["station_id", "parameter"])
    assert "hPa values under mmHg label 100 %" in qa.loc[(1, "pressure"), "flags"]
    assert "hPa values" in qa.loc[(3, "pressure"), "flags"]
    assert qa.loc[(3, "pressure"), "flags_after"] == ""
    assert qa.loc[(3, "pressure"), "pct_kept"] == 100
    assert "running total?" in qa.loc[(1, "rainfall"), "flags"]
    assert qa.loc[(1, "rainfall"), "flags_after"] == "nothing kept"
    assert "RH > 100 % in 50.0 %" in qa.loc[(1, "relativehumidity"), "flags"]
    assert "RH > 100" not in qa.loc[(1, "relativehumidity"), "flags_after"]
    assert "out of range 100 %" in qa.loc[(2, "temperature"), "flags"]
    faults = pd.read_csv(tmp_path / "weather_faults.csv")
    assert faults.loc[faults["station_id"] == 2, "days"].iat[0] == 3
