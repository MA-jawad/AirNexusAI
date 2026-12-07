"""CPCB National AQI per station and hour, from data/processed/hourly.parquet.

Method (details and sources in docs/aqi_method.md):
- PM2.5, PM10, NO2, SO2: running mean of the 24 hours t-23..t (at least 16 hours).
- NH3 is one of CPCB's AQI pollutants but not in ours (decision 10 Oct 2026): only the CPCB
  files have it, not the live feed. nh3_impact() reports what it would change.
- CO, O3: the current 8-hour running mean, t-7..t (at least 6 of the 8 hours), like CPCB's
  published hourly AQI (decision 11 Oct 2026). Option: EIGHT_HOUR_RULE "max_in_24h", the
  highest such mean inside the 24 hours (at least 16 hours of data), as CPCB's written method
  reads. eight_hour_rule_impact() reports what the choice changes.
- Sub-index: piecewise linear in the CPCB breakpoints, exactly as CPCB's AQI calculator.
- AQI = highest sub-index, only when there are >= 3 sub-indices including PM2.5 or PM10.
Inputs: hourly rows with valid = True, minus spike hours of the gases in GAS_SPIKES_EXCLUDED.

time_utc has the meaning it has in hourly.parquet: the AQI at time_utc uses data up to
time_utc + 1 h. Hours are IST clock hours, so e.g. the 15:00-16:00 IST row (time_utc 09:30)
gives the AQI for the 24 h up to 16:00 IST.

Output: data/processed/aqi_hourly.parquet, plus aqi_spike_rule_impact.csv, which lists the
station-days whose daily AQI category changes because of GAS_SPIKES_EXCLUDED, and
aqi_nh3_impact.csv (per station: hours where NH3 would have been the highest sub-index).

Run from the project root:
    .venv/bin/python -m pipeline.aqi
"""

import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PROCESSED_DIR = ROOT / "data" / "processed"
LOG_FILE = ROOT / "data" / "logs" / "aqi.log"
IST = "Asia/Kolkata"

# Concentration at the top of each band, for AQI bands 0-50, 50-100, 100-200, 200-300,
# 300-400; above the last breakpoint the 300-400 slope continues (no cap at 500).
# Units µg/m³, CO mg/m³. Source: CPCB AQI calculator (cpcb.gov.in, AQI-Calculator.xls).
INDEX_BP = [0, 50, 100, 200, 300, 400]
CONC_BP = {
    "pm25": [0, 30, 60, 90, 120, 250],
    "pm10": [0, 50, 100, 250, 350, 430],
    "no2": [0, 40, 80, 180, 280, 400],
    "so2": [0, 40, 80, 380, 800, 1600],
    "nh3": [0, 200, 400, 800, 1200, 1800],
    "co": [0, 1, 2, 10, 17, 34],
    "o3": [0, 50, 100, 168, 208, 748],
}
AVG_24H = ["pm25", "pm10", "no2", "so2", "nh3"]
AVG_8H = ["co", "o3"]
CPCB_POLLUTANTS = AVG_24H + AVG_8H  # CPCB's AQI pollutants that our stations measure
# Ours: without NH3 (decision 10 Oct 2026, docs/aqi_method.md). The list order is also the
# tie-break order for the prominent pollutant.
POLLUTANTS = [p for p in CPCB_POLLUTANTS if p != "nh3"]
PM = ["pm25", "pm10"]

MIN_HOURS_24H = 16  # CPCB: "a minimum of 16 hours' data is considered necessary"
MIN_HOURS_8H = 6  # our choice (CPCB gives none): 75 % of 8 hours

# CO and O3: "current" = the 8-h mean ending at t (what CPCB's published AQI matches);
# "max_in_24h" = the highest 8-h mean inside the 24 h (CPCB's written method). See
# docs/aqi_method.md for the scores of both against CPCB's AQI.
EIGHT_HOUR_RULES = ("current", "max_in_24h")
EIGHT_HOUR_RULE = "current"
MIN_SUBINDICES = 3

# Decision 9 Oct 2026 (docs/data_pipeline.md): spike hours of these gases are left out of the
# AQI (mostly daily SO2 analyser calibration); PM spikes stay in (Diwali, fires are real).
GAS_SPIKES_EXCLUDED = ["so2", "no2", "co", "o3"]

CATEGORIES = ["Good", "Satisfactory", "Moderate", "Poor", "Very Poor", "Severe"]
CATEGORY_TOP = [
    50,
    100,
    200,
    300,
    400,
]  # highest (rounded) AQI of each category but Severe

# CPCB's daily bulletin uses the 24 h up to 4 PM IST: the AQI row of the hour 15:00-16:00 IST.
BULLETIN_END_IST = 16

log = logging.getLogger("aqi")


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"
    )
    for handler in (logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def sub_index(conc, pollutant: str) -> np.ndarray:
    """CPCB sub-index of averaged concentrations (NaN stays NaN)."""
    c = np.asarray(conc, dtype=float)
    bp = CONC_BP[pollutant]
    si = np.interp(c, bp, INDEX_BP)
    slope = (INDEX_BP[-1] - INDEX_BP[-2]) / (bp[-1] - bp[-2])
    above = c > bp[-1]
    si[above] = INDEX_BP[-1] + (c[above] - bp[-1]) * slope
    si[np.isnan(c)] = np.nan
    return si


def category(aqi: pd.Series) -> pd.Series:
    """CPCB category of a rounded AQI (NaN -> NaN)."""
    bins = [-np.inf, *CATEGORY_TOP, np.inf]
    return pd.cut(aqi, bins=bins, labels=CATEGORIES).astype("str").where(aqi.notna())


def aqi_inputs(
    hourly: pd.DataFrame, exclude_gas_spikes: bool = True, pollutants=POLLUTANTS
) -> pd.DataFrame:
    """Usable hourly values, wide: (station_id, time_utc) x pollutant."""
    use = hourly["valid"] & hourly["parameter"].isin(pollutants)
    if exclude_gas_spikes:
        use &= ~(
            (hourly["flag"] == "spike") & hourly["parameter"].isin(GAS_SPIKES_EXCLUDED)
        )
    return (
        hourly[use]
        .pivot(index=["station_id", "time_utc"], columns="parameter", values="value")
        .reindex(columns=pollutants)
    )


def averaged_concentrations(
    wide: pd.DataFrame, eight_hour: str = EIGHT_HOUR_RULE
) -> pd.DataFrame:
    """24-h means and 8-h means per station on a regular hourly grid (NaN if too few)."""
    if eight_hour not in EIGHT_HOUR_RULES:
        raise ValueError(f"unknown 8-hour rule {eight_hour!r}")
    parts = []
    for station_id, g in wide.groupby(level="station_id"):
        g = g.droplevel("station_id").asfreq("h")  # missing hours become NaN rows
        conc = pd.DataFrame(index=g.index)
        for p in [p for p in AVG_24H if p in g]:
            conc[p] = g[p].rolling(24, min_periods=MIN_HOURS_24H).mean()
        for p in [p for p in AVG_8H if p in g]:
            mean_8h = g[p].rolling(8, min_periods=MIN_HOURS_8H).mean()
            if eight_hour == "current":
                conc[p] = mean_8h
                continue
            # the 8-h windows inside the 24 hours t-23..t end at t-16..t
            max_8h = mean_8h.rolling(17, min_periods=1).max()
            hours_24h = g[p].notna().rolling(24, min_periods=1).sum()
            conc[p] = max_8h.where(hours_24h >= MIN_HOURS_24H)
        conc.insert(0, "station_id", station_id)
        parts.append(conc)
    return pd.concat(parts).rename_axis("time_utc").reset_index()


def compute_aqi(
    hourly: pd.DataFrame,
    exclude_gas_spikes: bool = True,
    pollutants=POLLUTANTS,
    eight_hour: str = EIGHT_HOUR_RULE,
) -> pd.DataFrame:
    """One row per station and hour with at least one sub-index."""
    conc = averaged_concentrations(
        aqi_inputs(hourly, exclude_gas_spikes, pollutants), eight_hour
    )
    si = pd.DataFrame(
        {f"si_{p}": sub_index(conc[p], p) for p in pollutants}, index=conc.index
    )
    n = si.notna().sum(axis=1)
    has_pm = si[[f"si_{p}" for p in PM]].notna().any(axis=1)
    ok = has_pm & (n >= MIN_SUBINDICES)

    out = conc[["station_id", "time_utc"]].copy()
    out["aqi"] = np.floor(si.max(axis=1) + 0.5).where(ok).astype("Int16")
    out["category"] = category(out["aqi"])
    out["prominent"] = (
        si[ok].idxmax(axis=1).str.removeprefix("si_").reindex(out.index).astype("str")
    )
    out["prominent"] = out["prominent"].where(ok)
    out["n_subindices"] = n.astype("int8")
    out["reason"] = pd.Series(
        np.select([~has_pm, n < MIN_SUBINDICES], ["no_pm", "lt_3_pollutants"], ""),
        index=out.index,
    ).replace("", None)
    out = out.join(si.astype("float32"))
    out = out.join(conc[pollutants].add_prefix("conc_").astype("float32"))
    out["station_id"] = out["station_id"].astype("int32")
    return out[n > 0].reset_index(drop=True)


def bulletin_days(aqi: pd.DataFrame) -> pd.DataFrame:
    """Daily AQI like CPCB's 4 PM bulletin: the 24-h window ending 16:00 IST."""
    end = (aqi["time_utc"] + pd.Timedelta(hours=1)).dt.tz_convert(IST)
    day = aqi[(end.dt.hour == BULLETIN_END_IST) & (end.dt.minute == 0)].copy()
    day["ist_date"] = (
        (day["time_utc"] + pd.Timedelta(hours=1)).dt.tz_convert(IST).dt.date
    )
    return day


def spike_rule_impact(
    with_rule: pd.DataFrame, without_rule: pd.DataFrame
) -> tuple[pd.DataFrame, dict]:
    """Station-days whose daily (4 PM IST) category changes when gas spikes are dropped."""
    keys = ["station_id", "ist_date"]
    cols = ["aqi", "category", "prominent"]
    days = (
        bulletin_days(without_rule)
        .set_index(keys)[cols]
        .join(
            bulletin_days(with_rule).set_index(keys)[cols],
            lsuffix="_without",
            rsuffix="_with",
        )
    )
    both = days["aqi_without"].notna() & days["aqi_with"].notna()
    changed = days[both & (days["category_without"] != days["category_with"])]

    hours = without_rule.merge(
        with_rule, on=["station_id", "time_utc"], suffixes=("_without", "_with")
    )
    hours_both = hours["aqi_without"].notna() & hours["aqi_with"].notna()
    hours_changed = hours[
        hours_both & (hours["category_without"] != hours["category_with"])
    ]
    days_any_hour = (  # the IST day an hour starts in
        hours_changed["time_utc"]
        .dt.tz_convert(IST)
        .dt.date.groupby(hours_changed["station_id"])
        .nunique()
        .sum()
    )
    summary = {
        "station_days_compared": int(both.sum()),
        "station_days_category_changed": len(changed),
        "station_days_aqi_changed": int(
            (both & (days["aqi_without"] != days["aqi_with"])).sum()
        ),
        "station_days_aqi_availability_changed": int(
            (days["aqi_without"].notna() != days["aqi_with"].notna()).sum()
        ),
        "station_hours_compared": int(hours_both.sum()),
        "station_hours_category_changed": len(hours_changed),
        "station_days_with_any_hour_changed": int(days_any_hour),
    }
    return changed.reset_index(), summary


def nh3_impact(hourly: pd.DataFrame, aqi: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """What NH3 would change if it were in the AQI, per station and in total."""
    with_nh3 = compute_aqi(hourly, pollutants=CPCB_POLLUTANTS)
    m = aqi[["station_id", "time_utc", "aqi"]].merge(
        with_nh3[["station_id", "time_utc", "aqi", "prominent", "si_nh3"]],
        on=["station_id", "time_utc"],
        how="outer",
        suffixes=("", "_with_nh3"),
    )
    both = m["aqi"].notna() & m["aqi_with_nh3"].notna()
    m["nh3_highest"] = both & (m["prominent"] == "nh3")
    m["aqi_changed"] = both & (m["aqi"] != m["aqi_with_nh3"])
    m["gains_aqi"] = m["aqi"].isna() & m["aqi_with_nh3"].notna()  # NH3 as 3rd sub-index
    m["has_nh3"] = m["si_nh3"].notna()
    per_station = m.groupby("station_id")[
        ["has_nh3", "nh3_highest", "aqi_changed", "gains_aqi"]
    ].sum()
    per_station["si_nh3_median"] = m.groupby("station_id")["si_nh3"].median().round(1)
    per_station["si_nh3_max"] = m.groupby("station_id")["si_nh3"].max().round(1)
    summary = {
        "station_hours_with_aqi": int(m["aqi"].notna().sum()),
        "station_hours_with_nh3_subindex": int(m["has_nh3"].sum()),
        "nh3_highest_subindex": int(m["nh3_highest"].sum()),
        "aqi_changed": int(m["aqi_changed"].sum()),
        "would_gain_an_aqi": int(m["gains_aqi"].sum()),
        "si_nh3_median": round(float(m["si_nh3"].median()), 1),
        "si_nh3_p99": round(float(m["si_nh3"].quantile(0.99)), 1),
        "si_nh3_max": round(float(m["si_nh3"].max()), 1),
    }
    return per_station.reset_index(), summary


def eight_hour_rule_impact(hourly: pd.DataFrame, aqi: pd.DataFrame) -> dict:
    """What the other 8-hour rule for CO and O3 would change, against `aqi`."""
    other = next(r for r in EIGHT_HOUR_RULES if r != EIGHT_HOUR_RULE)
    alt = compute_aqi(hourly, eight_hour=other)
    m = aqi[["station_id", "time_utc", "aqi", "category", "prominent"]].merge(
        alt[["station_id", "time_utc", "aqi", "category", "prominent"]],
        on=["station_id", "time_utc"],
        how="outer",
        suffixes=("", "_other"),
    )
    both = m["aqi"].notna() & m["aqi_other"].notna()
    d = (m["aqi"] - m["aqi_other"])[both].astype(float)
    return {
        "rule": EIGHT_HOUR_RULE,
        "other_rule": other,
        "station_hours_both": int(both.sum()),
        "pct_aqi_changed": round(100 * float((d != 0).mean()), 1),
        "pct_category_changed": round(
            100 * float((m["category"] != m["category_other"])[both].mean()), 1
        ),
        "mean_diff": round(float(d.mean()), 1),
        "pct_prominent_co_o3": round(
            100 * float(m.loc[both, "prominent"].isin(AVG_8H).mean()), 1
        ),
        "pct_prominent_co_o3_other": round(
            100 * float(m.loc[both, "prominent_other"].isin(AVG_8H).mean()), 1
        ),
    }


def log_summary(aqi: pd.DataFrame) -> None:
    per_station = aqi.groupby("station_id").agg(
        hours=("time_utc", "size"),
        pct_with_aqi=("aqi", lambda a: round(a.notna().mean() * 100, 1)),
        median_aqi=("aqi", "median"),
    )
    cats = pd.crosstab(aqi["station_id"], aqi["category"], normalize="index")
    per_station = per_station.join(
        cats.reindex(columns=CATEGORIES, fill_value=0).mul(100).round(1)
    )
    log.info(
        "AQI per station (%% of hours with an AQI in each category):\n%s",
        per_station.to_string(),
    )

    latest = (
        aqi.dropna(subset=["aqi"])
        .sort_values("time_utc")
        .groupby("station_id")
        .tail(1)
        .assign(
            ist=lambda d: (d["time_utc"] + pd.Timedelta(hours=1)).dt.tz_convert(IST)
        )
    )
    log.info(
        "latest AQI per station (data up to the IST time shown):\n%s",
        latest[["station_id", "ist", "aqi", "category", "prominent"]].to_string(
            index=False
        ),
    )


def main(processed_dir: Path = PROCESSED_DIR) -> pd.DataFrame:
    hourly = pd.read_parquet(processed_dir / "hourly.parquet")
    aqi = compute_aqi(hourly, exclude_gas_spikes=True)
    aqi.to_parquet(processed_dir / "aqi_hourly.parquet", index=False)
    log.info(
        "aqi_hourly.parquet: %d station-hours, %d with an AQI (%.1f %%)",
        len(aqi),
        aqi["aqi"].notna().sum(),
        aqi["aqi"].notna().mean() * 100,
    )
    log.info("reasons for no AQI: %s", aqi["reason"].value_counts().to_dict())
    log_summary(aqi)

    log.info("8-hour rule for CO/O3: %s", eight_hour_rule_impact(hourly, aqi))

    nh3, nh3_summary = nh3_impact(hourly, aqi)
    nh3.to_csv(processed_dir / "aqi_nh3_impact.csv", index=False)
    log.info("NH3 if it were in the AQI: %s", nh3_summary)

    changed, summary = spike_rule_impact(
        aqi, compute_aqi(hourly, exclude_gas_spikes=False)
    )
    changed.to_csv(processed_dir / "aqi_spike_rule_impact.csv", index=False)
    log.info("impact of excluding gas spikes: %s", summary)
    if len(changed):
        moves = changed.groupby(["category_without", "category_with"]).size()
        log.info("category changes (without rule -> with rule):\n%s", moves.to_string())
        log.info(
            "prominent pollutant on those days without the rule: %s",
            changed["prominent_without"].value_counts().to_dict(),
        )
        log.info(
            "changed station-days by station:\n%s",
            changed["station_id"].value_counts().to_string(),
        )
    return aqi


if __name__ == "__main__":
    setup_logging()
    main()
