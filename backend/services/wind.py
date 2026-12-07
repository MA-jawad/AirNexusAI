"""Wind for the map (pipeline/wind.py): the 0.05° wind field over AP for one hour, one IST
day or a forecast hour, and each station's wind now and 6/12/24 h ahead."""

import threading
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from backend.models.schemas import (
    StationForecastWind,
    StationsWind,
    StationWind,
    StationWindNow,
    WindField,
    WindValue,
)
from backend.services.grid import GridRepository
from pipeline import wind as wd

HORIZONS = (6, 12, 24)


class WindUnavailable(RuntimeError):
    pass


def hour_label(t: datetime) -> pd.Timestamp:
    """The IST clock hour holding t, as its UTC start label (hh:30)."""
    t = pd.Timestamp(t)
    t = t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")
    return (t - pd.Timedelta(minutes=30)).floor("h") + pd.Timedelta(minutes=30)


def describe(p: pd.DataFrame) -> tuple[str, dict[str, int]]:
    counts = p.groupby(["source", "kind"]).size()
    n = {f"{s} · {k}": int(c) for (s, k), c in counts.items()}
    return " + ".join(sorted(p["source"].unique())), n


class WindService:
    def __init__(self, data_dir, grid: GridRepository, weather_dir=wd.WEATHER_DIR):
        self._grid = grid
        self._weather = weather_dir
        self._forecast = data_dir / "forecast_wind.parquet"
        self._lock = threading.Lock()
        self._targets = None  # (cells model, lat, lon)

    def _target(self):
        cells_model = self._grid.cells()
        with self._lock:
            if self._targets is None or self._targets[0] is not cells_model:
                import h3

                ll = [h3.cell_to_latlng(c) for c in cells_model.h3]
                cells = pd.DataFrame({"cell": range(len(ll)), "h3": cells_model.h3,
                                      "lat": [a for a, _ in ll], "lon": [b for _, b in ll]})  # fmt: skip
                self._targets = (cells_model, *wd.target_points(cells, wd.STEP))
        return self._targets[1], self._targets[2]

    def _issued(self) -> pd.Timestamp:
        if not self._forecast.exists():
            raise WindUnavailable("no forecast wind yet: run pipeline.forecast_xgb")
        return pd.read_parquet(self._forecast, columns=["issued_utc"])[
            "issued_utc"
        ].max()

    def _points(self, start, end, forecast_only=False) -> pd.DataFrame:
        if forecast_only:
            return wd.forecast_points(start, end, self._forecast)
        return wd.points(start, end, self._weather, self._forecast)

    def field(
        self, day: date | None, time: datetime | None, horizon: int | None
    ) -> WindField:
        lat, lon = self._target()
        mode, t, d = "hour", None, None
        if horizon is not None:
            mode, t = "forecast", self._issued() + pd.Timedelta(hours=horizon)
            p = self._points(t, t, forecast_only=True)
        elif time is not None or day is None:
            t = hour_label(time) if time is not None else self._issued()
            p = self._points(t, t)
        else:
            mode, d = "day", day
            start = pd.Timestamp(day).tz_localize("Asia/Kolkata").tz_convert("UTC")
            p = wd.mean_wind(self._points(start, start + pd.Timedelta(hours=23)))
        if p.empty:
            raise LookupError("no wind data for this time")
        if mode != "day":
            p = p.groupby(["kind", "id"], as_index=False).first()
        f = wd.field(p, lat, lon)
        mu, mv = wd.to_uv(f.speed, f.direction)
        ms, md = wd.from_uv(mu.mean(), mv.mean())
        source, n = describe(p)
        st = p[p["kind"] == "station"]
        ss, sd = wd.from_uv(st["u"], st["v"])
        return WindField(
            mode=mode, time_utc=t.to_pydatetime() if t is not None else None, date=d,
            horizon_h=horizon, source=source, n_sources=n, step_deg=wd.STEP,
            lat=lat.tolist(), lon=lon.tolist(),
            speed=np.round(f.speed, 1).tolist(), direction=np.round(f.direction).tolist(),
            mean=WindValue(speed=round(float(ms), 1), direction=round(float(md))),
            stations=[StationWindNow(station_id=int(i), speed=round(float(a), 1), direction=round(float(b)))
                      for i, a, b in zip(st["id"], ss, sd)],
        )  # fmt: skip

    def stations(self) -> StationsWind:
        t0 = self._issued()
        now = self._points(t0, t0)
        now = now[now["kind"] == "station"].groupby("id").first()
        fc = wd.forecast_points(t0, t0 + timedelta(hours=max(HORIZONS)), self._forecast)
        fc = fc[fc["kind"] == "station"].set_index(["id", "time_utc"])
        ids = sorted(set(now.index) | set(fc.index.get_level_values(0)))
        out = []
        for sid in ids:
            cur = None
            if sid in now.index:
                s, d = wd.from_uv(now.loc[sid, "u"], now.loc[sid, "v"])
                cur = WindValue(speed=round(float(s), 1), direction=round(float(d)))
            rows = []
            for h in HORIZONS:
                valid = t0 + pd.Timedelta(hours=h)
                if (sid, valid) in fc.index:
                    r = fc.loc[(sid, valid)]
                    s, d = wd.from_uv(r["u"], r["v"])
                    rows.append(StationForecastWind(horizon_h=h, valid_utc=valid.to_pydatetime(),
                                                    speed=round(float(s), 1), direction=round(float(d))))  # fmt: skip
            out.append(StationWind(station_id=int(sid), current=cur, forecast=rows))
        source = now["source"].iloc[0] if len(now) else "none"
        return StationsWind(
            issued_utc=t0.to_pydatetime(), current_source=source, stations=out
        )
