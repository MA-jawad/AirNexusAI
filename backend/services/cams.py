"""CAMS PM2.5 at the stations for the website's fallback (docs/map_method.md).

When the station feed is more than 3 hours old, the website shows the CAMS model at the
stations, labelled "Model estimate (CAMS), not a measurement". Values come from the newest
CAMS forecast (pipeline/cams.py --set forecast), corrected per station by a linear fit to
the measured PM2.5 (data/models/cams_bias.json, from pipeline.cams --fit-bias; raw CAMS
without it). Nothing
here is written into the measurement tables.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from backend.models.schemas import CamsSet, CamsStation

LABEL = "Model estimate (CAMS), not a measurement"
CREDIT = (
    "CAMS global forecast (Copernicus Atmosphere Monitoring Service) via Open-Meteo, "
    "corrected to the stations' measured PM2.5"
)
HOUR = pd.Timedelta(hours=1)


class CamsUnavailable(RuntimeError):
    pass


class CamsService:
    def __init__(self, data_dir: Path):
        self.forecast = Path(data_dir) / "cams" / "stations_forecast.parquet"
        self.bias = Path(data_dir).parent / "models" / "cams_bias.json"

    def now(self, when: datetime | None = None) -> CamsSet:
        """Each station's CAMS PM2.5 for the IST hour containing `when` (default now)."""
        if not self.forecast.exists():
            raise CamsUnavailable(
                "no CAMS forecast yet: run pipeline.cams --set forecast"
            )
        df = pd.read_parquet(self.forecast)
        df["time_utc"] = pd.to_datetime(df["time_utc"], utc=True)
        when = pd.Timestamp(when or datetime.now(UTC))
        # Our hour labels start at hh:30 UTC (IST clock hours).
        label = (when - pd.Timedelta(minutes=30)).floor("h") + pd.Timedelta(minutes=30)
        rows = df[df["time_utc"] == label].dropna(subset=["pm2_5"])
        if rows.empty:
            raise CamsUnavailable("the CAMS forecast does not cover this hour")
        coef = json.loads(self.bias.read_text()) if self.bias.exists() else None
        out = []
        for r in rows.itertuples():
            fit = None
            if coef:
                fit = coef["stations"].get(str(int(r.station_id)), coef["pooled"])
            model = max(0.0, fit["a"] + fit["b"] * r.pm2_5) if fit else r.pm2_5
            out.append(
                CamsStation(
                    station_id=int(r.station_id),
                    pm25=round(model, 1),
                    pm25_raw=round(float(r.pm2_5), 1),
                    pm10_raw=None if pd.isna(r.pm10) else round(float(r.pm10), 1),
                )
            )
        return CamsSet(
            time_utc=label.to_pydatetime(),
            until_utc=(label + HOUR).to_pydatetime(),
            fetched_utc=pd.Timestamp(rows["fetched_utc"].iat[0]).to_pydatetime(),
            corrected=coef is not None,
            label=LABEL,
            credit=CREDIT,
            stations=out,
        )
