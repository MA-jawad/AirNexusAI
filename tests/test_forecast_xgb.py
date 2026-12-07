"""Tests for pipeline/forecast_xgb.py with a stand-in model and weather (no requests).

Run: .venv/bin/python -m pytest tests/test_forecast_xgb.py
"""

import numpy as np
import pandas as pd
import pytest

from pipeline import forecast_xgb as fx

T0 = pd.Timestamp("2026-10-07 13:30", tz="UTC")


class Model:
    """Predicts lag_0 + 10 (enough to check the plumbing)."""

    def predict(self, x):
        return x["lag_0"].to_numpy() + 10


def pm(sid, hours, last=T0):
    t = pd.date_range(end=last, periods=hours, freq="h")
    return pd.DataFrame(
        {"station_id": sid, "time_utc": t, "pm25": np.linspace(20, 30, hours)}
    )


def weather(sid):
    t = pd.date_range(
        T0 - pd.Timedelta(hours=30), T0 + pd.Timedelta(hours=30), freq="h"
    )
    w = pd.DataFrame(
        {"station_id": sid, "time_utc": t}
        | {c: 1.0 for c in fx.VARIABLES}
        | {"u": 0.0, "v": 0.0}
    )
    w.loc[
        w["time_utc"] == T0 + pd.Timedelta(hours=6),
        ["wind_speed_10m", "wind_direction_10m"],
    ] = [3.5, 225.0]
    return w


def test_forecast_only_for_stations_with_data_at_t0(monkeypatch, tmp_path):
    geo = pd.DataFrame({"id": [1, 2]} | {c: 0.0 for c in ["lat", "lon", *fx.fb.STATIC]})
    geo.to_parquet(tmp_path / "station_geography.parquet")
    monkeypatch.setattr(fx.ft, "FEATURES", tmp_path)
    data = pd.concat([pm(1, 30), pm(2, 30, last=T0 - pd.Timedelta(hours=5))])
    w = pd.concat([weather(1), weather(2)])
    out = fx.forecast(data, w, {h: Model() for h in fx.HORIZONS}, T0)
    assert set(out["station_id"]) == {1}  # station 2 stopped 5 h before t0
    six = out[out["horizon_h"] == 6].iloc[0]
    assert six["valid_utc"] == T0 + pd.Timedelta(hours=6)
    assert six["pm25_forecast"] == pytest.approx(six["pm25_now"] + 10, abs=0.11)
    assert (six["wind_speed"], six["wind_direction"]) == (3.5, 225.0)
