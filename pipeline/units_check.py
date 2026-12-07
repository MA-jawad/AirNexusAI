"""Export raw 15-min readings for a manual comparison with the CPCB CCR portal.

For each station, the IST day file from the OpenAQ archive -> readings in the time window ->
one row per reading with the value as delivered (OpenAQ label) AND after our unit rules
(pipeline.clean_openaq.UNIT_RULES). The empty `cpcb_value` and `cpcb_unit` columns are for
values copied by hand from the portal (15-min data, same From/To times).

Run from the project root (defaults = the 1 Oct 2026 check in docs/data_pipeline.md):
    .venv/bin/python -m pipeline.units_check
    .venv/bin/python -m pipeline.units_check --date 2026-09-15 --stations 5628 --start 06:00 --end 12:00
"""

import argparse
from pathlib import Path

import pandas as pd

from pipeline.clean_openaq import ALIASES, HISTORY_GLOB, PROCESSED_DIR, UNIT_RULES

HISTORY_DIR = HISTORY_GLOB.parents[3]  # data/raw/openaq/history
DEFAULT_PARAMETERS = ["pm25", "no", "no2", "nox", "so2", "co"]
IST = "Asia/Kolkata"


def day_file(location_id: int, day: str) -> Path:
    y, m, d = day.split("-")
    return (
        HISTORY_DIR
        / f"locationid={location_id}/year={y}/month={m}/location-{location_id}-{y}{m}{d}.csv.gz"
    )


def readings(
    location_id: int, day: str, start: str, end: str, parameters: list[str]
) -> pd.DataFrame:
    """Readings whose 15 minutes lie inside [start, end] IST on `day`."""
    raw = pd.read_csv(day_file(location_id, day), dtype={"units": str})
    t_end = pd.to_datetime(raw["datetime"], format="ISO8601").dt.tz_convert(IST)
    t_start = t_end - pd.Timedelta(minutes=15)
    lo, hi = (pd.Timestamp(f"{day} {t}", tz=IST) for t in (start, end))
    keep = raw["parameter"].isin(parameters) & (t_start >= lo) & (t_end <= hi)
    raw, t_start, t_end = raw[keep], t_start[keep], t_end[keep]

    rules = raw.apply(lambda r: UNIT_RULES[(r["parameter"], r["units"])], axis=1)
    return pd.DataFrame(
        {
            "station_id": ALIASES.get(location_id, location_id),
            "location_id": location_id,
            "location": raw["location"],
            "sensor_id": raw["sensors_id"],
            "parameter": raw["parameter"],
            "reading_start_ist": t_start.dt.strftime("%Y-%m-%d %H:%M"),
            "reading_end_ist": t_end.dt.strftime("%Y-%m-%d %H:%M"),
            "reading_end_utc": t_end.dt.tz_convert("UTC").dt.strftime("%Y-%m-%d %H:%M"),
            "value_as_delivered": raw["value"],
            "unit_as_delivered": raw["units"],
            "value_after_rules": raw["value"] * rules.str[1],
            "unit_after_rules": rules.str[0],
            "rule": rules.str[2],
            "cpcb_value": None,
            "cpcb_unit": None,
        }
    )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date", default="2026-10-01", help="IST day, YYYY-MM-DD")
    ap.add_argument("--stations", type=int, nargs="+", default=[5609, 3409492])
    ap.add_argument("--start", default="08:00", help="IST, HH:MM")
    ap.add_argument("--end", default="21:00", help="IST, HH:MM")
    ap.add_argument("--parameters", nargs="+", default=DEFAULT_PARAMETERS)
    args = ap.parse_args()

    out = pd.concat(
        readings(s, args.date, args.start, args.end, args.parameters)
        for s in args.stations
    ).sort_values(["station_id", "parameter", "reading_end_ist"])
    path = PROCESSED_DIR / f"units_check_{args.date}.csv"
    out.to_csv(path, index=False)
    counts = out.groupby(["station_id", "parameter"]).size().unstack(fill_value=0)
    print(f"{path}: {len(out)} readings\n{counts.to_string()}")


if __name__ == "__main__":
    main()
