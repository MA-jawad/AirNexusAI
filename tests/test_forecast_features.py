"""Tests for ml/forecast_features.py on made-up series (no real data).

Run: .venv/bin/python -m pytest tests/test_forecast_features.py
"""

import numpy as np
import pandas as pd
import pytest

from ml import forecast_features as fb


def series(n, start="2025-12-20 18:30", values=None):
    t = pd.date_range(start, periods=n, freq="h", tz="UTC")
    return pd.DataFrame(
        {"time_utc": t, "pm25": np.arange(n, dtype=float) if values is None else values}
    )


def test_lags_and_targets_line_up():
    s = fb.station_samples(series(100))
    row = s[s["time_utc"] == s["time_utc"].iloc[50]].iloc[0]  # value 50 at hour 50
    assert row["lag_0"] == 50 and row["lag_3"] == 47 and row["lag_23"] == 27
    assert row["y_6"] == 56 and row["y_48"] == 98
    assert row["mean_24h"] == pytest.approx(np.mean(np.arange(27, 51)))
    assert np.isnan(s["y_6"].iloc[-1]) and np.isnan(s["lag_1"].iloc[0])


def test_weather_window_uses_only_the_past():
    pm = series(60)
    w = pd.DataFrame({"time_utc": pm["time_utc"], "temperature_2m": np.arange(60.0),
                      "relative_humidity_2m": 50.0, "wind_speed_10m": 1.0,
                      "boundary_layer_height": 400.0, "pressure_msl": 1000.0,
                      "precipitation": 1.0, "u": 0.0, "v": 1.0})  # fmt: skip
    s = fb.station_samples(pm, w)
    row = s.iloc[40]
    assert row["w_temp_24h"] == pytest.approx(
        np.mean(np.arange(17, 41))
    )  # hours 17..40
    assert row["w_rain_24h"] == pytest.approx(24.0)


def test_era5_hours_move_to_our_ist_hour_labels(tmp_path, monkeypatch):
    t = pd.date_range("2026-01-01 00:00", periods=2, freq="h", tz="UTC")
    w = pd.DataFrame(
        {"id": 1, "time_utc": t}
        | {c: 1.0 for c in fb.WEATHER}
        | {"wind_direction_10m": 90.0}
    )
    w.to_parquet(tmp_path / "stations_hourly_2026.parquet")
    monkeypatch.setattr(fb.ft, "WEATHER_DIR", tmp_path)
    out = fb.station_weather()
    # ERA5 at 00:00 UTC = 05:30 IST, the middle of the IST hour 05:00-06:00 = label 23:30 UTC.
    assert out["time_utc"].iloc[0] == pd.Timestamp("2025-12-31 23:30", tz="UTC")
    assert out["u"].iloc[0] == pytest.approx(-1.0)  # wind from the east blows west
