"""Tests for pipeline/aqi.py (CPCB National AQI).

Run: .venv/bin/python -m pytest tests/test_aqi.py
"""

import numpy as np
import pandas as pd
import pytest

from pipeline import aqi as aq


def hourly_rows(parameter, values, station_id=5408, start="2026-01-01", flag="ok"):
    """Rows shaped like hourly.parquet; None in `values` = no row for that hour."""
    times = pd.date_range(start, periods=len(values), freq="h", tz="UTC")
    rows = pd.DataFrame(
        {
            "station_id": station_id,
            "time_utc": times,
            "parameter": parameter,
            "value": values,
            "flag": flag,
            "valid": True,
        }
    )
    return rows[rows["value"].notna()]


def at(aqi, hour, start="2026-01-01"):
    """The AQI row of `hour` hours after `start`."""
    t = pd.Timestamp(start, tz="UTC") + pd.Timedelta(hours=hour)
    return aqi.set_index("time_utc").loc[t]


def test_sub_index_matches_cpcb_calculator_example():
    # The worked example inside CPCB's AQI-Calculator.xls (NSIT, Delhi).
    assert aq.sub_index([121], "pm10")[0] == pytest.approx(114, abs=0.01)
    assert aq.sub_index([34], "pm25")[0] == pytest.approx(56.667, abs=0.001)
    assert aq.sub_index([8], "no2")[0] == pytest.approx(10)
    assert aq.sub_index([57], "o3")[0] == pytest.approx(57)
    assert aq.sub_index([34], "nh3")[0] == pytest.approx(8.5)


@pytest.mark.parametrize(
    "pollutant, conc, expected",
    [
        ("pm25", 30, 50),
        ("pm25", 45, 75),  # middle of 30-60 -> middle of 50-100 (continuous bands)
        ("pm25", 250, 400),
        ("pm25", 380, 500),  # above 250 the 300-400 slope (100/130) continues
        ("pm10", 510, 500),
        ("co", 1.5, 75),  # mg/m³
        ("so2", 0, 0),
    ],
)
def test_sub_index_band_edges_and_top_band(pollutant, conc, expected):
    assert aq.sub_index([conc], pollutant)[0] == pytest.approx(expected)


def test_sub_index_keeps_nan():
    assert np.isnan(aq.sub_index([np.nan], "pm25")[0])


def test_category_uses_rounded_aqi():
    aqi = pd.Series([0, 50, 51, 100, 101, 200, 201, 300, 301, 400, 401, 612, None])
    assert aq.category(aqi.astype("Int16")).tolist() == [
        "Good", "Good", "Satisfactory", "Satisfactory", "Moderate", "Moderate", "Poor",
        "Poor", "Very Poor", "Very Poor", "Severe", "Severe", np.nan,
    ]  # fmt: skip


def three_pollutants(n_hours, pm25=45.0, no2=20.0, so2=10.0, **kw):
    return pd.concat(
        [
            hourly_rows("pm25", [pm25] * n_hours, **kw),
            hourly_rows("no2", [no2] * n_hours, **kw),
            hourly_rows("so2", [so2] * n_hours, **kw),
        ]
    )


def test_24h_mean_needs_16_hours():
    aqi = aq.compute_aqi(three_pollutants(20))
    # 15 hours of data: no sub-index at all, so no row for that hour
    assert aqi["time_utc"].min() == pd.Timestamp("2026-01-01 15:00", tz="UTC")
    assert at(aqi, 15)["aqi"] == 75  # 16th hour: PM2.5 45 -> 75
    assert at(aqi, 15)["prominent"] == "pm25"
    assert at(aqi, 15)["category"] == "Satisfactory"


def test_24h_window_is_hours_t_minus_23_to_t():
    pm25 = [30.0] * 24 + [90.0] * 24
    h = pd.concat(
        [
            hourly_rows("pm25", pm25),
            hourly_rows("no2", [20.0] * 48),
            hourly_rows("so2", [10.0] * 48),
        ]
    )
    aqi = aq.compute_aqi(h)
    assert at(aqi, 23)["conc_pm25"] == pytest.approx(30)
    assert at(aqi, 24)["conc_pm25"] == pytest.approx((23 * 30 + 90) / 24)
    assert at(aqi, 47)["conc_pm25"] == pytest.approx(90)


def test_aqi_needs_three_pollutants_including_pm():
    no_pm = pd.concat([hourly_rows(p, [20.0] * 24) for p in ["no2", "so2", "o3"]])
    only_two = pd.concat([hourly_rows(p, [20.0] * 24) for p in ["pm10", "no2"]])
    a = at(aq.compute_aqi(no_pm), 23)
    b = at(aq.compute_aqi(only_two), 23)
    assert pd.isna(a["aqi"]) and a["reason"] == "no_pm" and a["n_subindices"] == 3
    assert pd.isna(b["aqi"]) and b["reason"] == "lt_3_pollutants"
    assert b["si_pm10"] == pytest.approx(20)  # sub-indices are kept even without an AQI


def test_o3_uses_current_8h_mean_or_highest_inside_24h():
    # 8 hours at 160, then 16 hours at 40: the current 8-h mean is 40; the highest 8-h mean
    # inside the 24 h (the other rule) is 160 -> 188.2
    o3 = [160.0] * 8 + [40.0] * 16
    h = pd.concat([three_pollutants(24), hourly_rows("o3", o3)])
    row = at(aq.compute_aqi(h), 23)
    assert row["conc_o3"] == pytest.approx(40) and row["si_o3"] == pytest.approx(40)
    assert row["aqi"] == 75 and row["prominent"] == "pm25"
    other = at(aq.compute_aqi(h, eight_hour="max_in_24h"), 23)
    assert other["conc_o3"] == pytest.approx(160)
    assert other["si_o3"] == pytest.approx(100 + (160 - 100) * 100 / 68)
    assert other["aqi"] == 188 and other["prominent"] == "o3"
    with pytest.raises(ValueError):
        aq.compute_aqi(h, eight_hour="max")


def test_8h_mean_needs_6_of_8_hours():
    # 16 hours at 40 then 8 hours where only 5 have data (at 160)
    o3 = [40.0] * 16 + [160.0, None, 160.0, None, 160.0, None, 160.0, 160.0]
    h = pd.concat([three_pollutants(24), hourly_rows("o3", o3)])
    assert pd.isna(at(aq.compute_aqi(h), 23)["conc_o3"])  # current window: 5 of 8
    other = at(aq.compute_aqi(h, eight_hour="max_in_24h"), 23)
    assert other["conc_o3"] < 160  # windows with 5 of 8 hours don't count


def test_eight_hour_rule_impact():
    o3 = [160.0] * 8 + [40.0] * 16
    h = pd.concat([three_pollutants(24), hourly_rows("o3", o3)])
    aqi = aq.compute_aqi(h)
    impact = aq.eight_hour_rule_impact(h, aqi)
    assert impact["other_rule"] == "max_in_24h"
    assert impact["pct_aqi_changed"] > 0 and impact["mean_diff"] < 0


def test_gas_spikes_excluded_but_pm_spikes_kept():
    so2 = hourly_rows("so2", [10.0] * 24)
    so2_spike = hourly_rows("so2", [800.0], start="2026-01-01 23:00", flag="spike")
    pm25 = hourly_rows("pm25", [45.0] * 23)
    pm25_spike = hourly_rows("pm25", [300.0], start="2026-01-01 23:00", flag="spike")
    h = pd.concat(
        [so2.iloc[:23], so2_spike, pm25, pm25_spike, hourly_rows("no2", [20.0] * 24)]
    )
    row = at(aq.compute_aqi(h), 23)
    assert row["conc_so2"] == pytest.approx(10)  # spike dropped
    assert row["conc_pm25"] == pytest.approx((23 * 45 + 300) / 24)  # spike kept
    with_spike = at(aq.compute_aqi(h, exclude_gas_spikes=False), 23)
    assert with_spike["conc_so2"] == pytest.approx((23 * 10 + 800) / 24)


def test_invalid_rows_are_ignored():
    h = three_pollutants(24)
    h.loc[(h["parameter"] == "pm25") & (h["time_utc"].dt.hour < 10), "valid"] = False
    row = at(aq.compute_aqi(h), 23)
    assert pd.isna(row["si_pm25"])  # only 14 valid PM2.5 hours left
    assert row["reason"] == "no_pm"


def test_spike_rule_impact_counts_changed_days():
    # daily AQI = the 24 h up to 16:00 IST: the row of 15:00-16:00 IST, labelled 09:30 UTC
    t0 = "2025-12-31 23:30"  # hour labels on IST clock hours
    so2_spikes = hourly_rows("so2", [400.0] * 2, start="2026-01-01 07:30", flag="spike")
    pm = hourly_rows("pm25", [45.0] * 11, start=t0)  # PM2.5 sub-index 75
    so2 = hourly_rows("so2", [40.0] * 8, start=t0)
    no2 = hourly_rows("no2", [20.0] * 11, start=t0)
    h = pd.concat(
        [pm, so2, so2_spikes, no2, hourly_rows("so2", [40.0], start="2026-01-01 09:30")]
    )
    h = pd.concat([h, h.assign(time_utc=h["time_utc"] - pd.Timedelta(hours=11))])
    changed, summary = aq.spike_rule_impact(
        aq.compute_aqi(h), aq.compute_aqi(h, exclude_gas_spikes=False)
    )
    assert summary["station_days_compared"] == 1
    assert summary["station_days_category_changed"] == 1
    assert changed[["category_without", "category_with"]].iloc[0].tolist() == [
        "Moderate", "Satisfactory"
    ]  # fmt: skip


def test_nh3_not_in_our_aqi_but_reported():
    # NH3 at 1,000 µg/m³ (sub-index 250) would top PM2.5 at 45 (75) if it counted.
    hourly = pd.concat(
        [
            hourly_rows("pm25", [45.0] * 24),
            hourly_rows("no2", [20.0] * 24),
            hourly_rows("so2", [10.0] * 24),
            hourly_rows("nh3", [1000.0] * 24),
        ]
    )
    aqi = aq.compute_aqi(hourly)
    last = at(aqi, 23)
    assert last["aqi"] == 75 and last["prominent"] == "pm25"
    assert "si_nh3" not in aqi

    per_station, summary = aq.nh3_impact(hourly, aqi)
    assert summary["nh3_highest_subindex"] == 9  # hours 15..23 have 16+ hours of data
    assert summary["aqi_changed"] == 9
    assert per_station["si_nh3_max"].iat[0] == 250
