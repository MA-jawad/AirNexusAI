"""News & Updates page: automatic updates from our own data, plus news headlines.

Updates (computed on request, nothing stored):
- feed: is station data live? When it is older than 3 h, says that the map shows the CAMS
  model estimate (not a measurement);
- aqi: a station's AQI rose above 200 ("Poor" and worse, CPCB) in the newest 7 days of data;
- station: a station that started reporting in the last 30 days, or went silent while others
  report;
- fire: a day with many NASA FIRMS fire detections in AP (>= FIRE_DAY) in the last 14 days;
- forecast: a station forecast of PM2.5 above 90 µg/m³ ("Poor") for an hour still ahead.
News: data/processed/news.parquet (pipeline/news.py), headline, source, time and link only.
Nothing here feeds routing or a model.
"""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.models.schemas import NewsItem, NewsSet
from backend.services.cams import CamsUnavailable

POOR_AQI = 200
POOR_PM25 = 90
FIRE_DAY = 100  # fire detections in AP in one IST day
UPDATE_DAYS = 7
NEWS_DAYS = 60
OURS = "AP Air Quality (our data)"


def ist(t) -> str:
    return pd.Timestamp(t).tz_convert("Asia/Kolkata").strftime("%d %b, %H:%M IST")


class NewsService:
    def __init__(self, service, data_dir: Path, cams=None):
        self.service = service  # AirQualityService: stations and status
        self.data_dir = Path(data_dir)
        self.cams = cams
        places = self.data_dir / "news_places.parquet"
        self.places = pd.read_parquet(places) if places.exists() else None

    def district_of(self, lat: float, lon: float) -> str | None:
        """The district of the nearest named AP place within 30 km."""
        if self.places is None:
            return None
        p = self.places[self.places["kind"] != "district"]
        d = np.hypot((p["lat"] - lat) * 111, (p["lon"] - lon) * 107)
        i = int(np.argmin(d.to_numpy()))
        return p["district"].iat[i] or None if d.iat[i] <= 30 else None

    # ------------------------------------------------------------------ updates

    def updates(self, now: datetime) -> list[NewsItem]:
        stations = {s.id: s for s in self.service.stations().stations}
        status = self.service.status(now)
        out: list[NewsItem] = []

        def item(
            key,
            category,
            title,
            detail,
            when,
            station=None,
            lat=None,
            lon=None,
            template=None,
            **params,
        ):
            if station is not None:
                lat, lon = station.lat, station.lon
            out.append(NewsItem(
                id=f"update-{category}-{key}", type="update", category=category, title=title,
                template=template, params={k: str(v) for k, v in params.items()},
                detail=detail, time_utc=pd.Timestamp(when).to_pydatetime(), source=OURS, link=None,
                place=f"{station.city} · {station.station}" if station else None,
                district=self.district_of(lat, lon) if lat is not None else None, lat=lat, lon=lon,
            ))  # fmt: skip

        # Feed status.
        if status.latest_data_utc is None:
            item("none", "feed", "No station data yet", "", now, template="none")
        elif status.feed_delayed:
            cams_note = ""
            if self.cams is not None:
                try:
                    self.cams.now(now)
                    cams_note = (" The map and the Home page show the CAMS model estimate instead: "
                                 "a model, not a measurement.")  # fmt: skip
                except CamsUnavailable:  # no CAMS: just say the data is old
                    cams_note = ""
            item("paused", "feed", "Live station data paused",
                 f"The newest reading is from {ist(status.latest_data_utc)}, "
                 f"{status.latest_data_age_hours:.0f} hours ago.{cams_note}", now, template="paused",
                 when_utc=status.latest_data_utc.isoformat(), hours=f"{status.latest_data_age_hours:.0f}",
                 cams="1" if cams_note else "")  # fmt: skip
        else:
            item("live", "feed", "Live station data up to date",
                 f"Newest reading {ist(status.latest_data_utc)}; {status.stations_active} stations active.", now,
                 template="live", when_utc=status.latest_data_utc.isoformat(), n=status.stations_active)  # fmt: skip

        # Stations: new and silent.
        newest = status.latest_data_utc
        for s in stations.values():
            if s.first_hour_utc and now - s.first_hour_utc <= timedelta(days=30):
                item(f"new-{s.id}", "station", f"New station: {s.city} · {s.station}",
                     f"Reporting since {ist(s.first_hour_utc)}.", s.first_hour_utc, s, template="new",
                     name=f"{s.city} · {s.station}", when_utc=s.first_hour_utc.isoformat())  # fmt: skip
            if (s.status == "stale" and s.last_reading_utc and newest
                    and newest - s.last_reading_utc <= timedelta(days=UPDATE_DAYS)):  # fmt: skip
                item(f"silent-{s.id}", "station", f"Station silent: {s.city} · {s.station}",
                     f"No reading since {ist(s.last_reading_utc)}, while other stations report.",
                     s.last_reading_utc, s, template="silent", name=f"{s.city} · {s.station}",
                     when_utc=s.last_reading_utc.isoformat())  # fmt: skip

        # AQI above 200 (Poor or worse): the first hour of each episode.
        aqi = self._aqi(newest)
        for r in aqi.itertuples():
            s = stations.get(r.station_id)
            if s:
                item(f"poor-{r.station_id}-{r.time_utc:%Y%m%d%H}", "aqi",
                     f"{s.city}: AQI {int(r.aqi)} ({r.category})",
                     f"{s.station}: the 24-hour AQI rose above 200 at {ist(r.time_utc + pd.Timedelta(hours=1))}; "
                     f"main pollutant {r.prominent or 'unknown'}.", r.time_utc, s, template="poor",
                     city=s.city, aqi=int(r.aqi), cat=r.category, name=s.station, p=r.prominent or "–",
                     when_utc=(r.time_utc + pd.Timedelta(hours=1)).isoformat())  # fmt: skip

        # Big fire days.
        for r in self._fire_days(now):
            item(f"fire-{r['day']}", "fire", f"Many fires in AP: {r['n']} detections on {r['day']:%d %b}",
                 "NASA FIRMS (VIIRS) fire and heat-source detections inside AP that day; smoke can "
                 "raise PM2.5 downwind.", r["time"], lat=r["lat"], lon=r["lon"], template="fire",
                 n=r["n"], day_date=f"{r['day']:%Y-%m-%d}")  # fmt: skip

        # Forecast warnings.
        for r in self._forecast_warnings(now).itertuples():
            s = stations.get(r.station_id)
            if s:
                item(f"fc-{r.station_id}-{r.valid_utc:%Y%m%d%H}", "forecast",
                     f"Forecast: PM2.5 Poor at {s.city}",
                     f"About {r.pm25_forecast:.0f} µg/m³ expected for {ist(r.valid_utc)} "
                     f"({r.horizon_h} h ahead). A forecast, not a measurement.", r.issued_utc, s, template="forecast",
                     city=s.city, v=f"{r.pm25_forecast:.0f}", h=r.horizon_h, when_utc=r.valid_utc.isoformat())  # fmt: skip
        return out

    def _aqi(self, newest) -> pd.DataFrame:
        files = [self.data_dir / f for f in ("aqi_hourly.parquet", "aqi_live.parquet")]
        parts = [pd.read_parquet(f, columns=["station_id", "time_utc", "aqi", "category", "prominent"])
                 for f in files if f.exists()]  # fmt: skip
        if not parts or newest is None:
            return pd.DataFrame(
                columns=["station_id", "time_utc", "aqi", "category", "prominent"]
            )
        a = pd.concat(parts).drop_duplicates(["station_id", "time_utc"], keep="last")
        a["time_utc"] = pd.to_datetime(a["time_utc"], utc=True)
        a = a[
            a["time_utc"] >= pd.Timestamp(newest) - pd.Timedelta(days=UPDATE_DAYS + 1)
        ]
        a = a.sort_values(["station_id", "time_utc"])
        prev = a.groupby("station_id")["aqi"].shift(1)
        up = a[(a["aqi"] > POOR_AQI) & ~(prev > POOR_AQI)]
        return up[
            up["time_utc"] >= pd.Timestamp(newest) - pd.Timedelta(days=UPDATE_DAYS)
        ]

    def _fire_days(self, now) -> list[dict]:
        f = self.data_dir / "fires.parquet"
        if not f.exists():
            return []
        d = pd.read_parquet(f, columns=["date", "acq_utc", "lat", "lon", "in_ap"])
        d = d[d["in_ap"]]
        d["date"] = pd.to_datetime(d["date"])
        d = d[
            d["date"]
            >= pd.Timestamp(now).tz_convert(None).normalize() - pd.Timedelta(days=14)
        ]
        out = []
        for day, g in d.groupby("date"):
            if len(g) >= FIRE_DAY:
                out.append({"day": day, "n": len(g), "time": pd.to_datetime(g["acq_utc"], utc=True).max(),
                            "lat": float(g["lat"].median()), "lon": float(g["lon"].median())})  # fmt: skip
        return out

    def _forecast_warnings(self, now) -> pd.DataFrame:
        f = self.data_dir / "forecast_stations.parquet"
        if not f.exists():
            return pd.DataFrame(
                columns=[
                    "station_id",
                    "valid_utc",
                    "pm25_forecast",
                    "horizon_h",
                    "issued_utc",
                ]
            )
        fc = pd.read_parquet(f)
        fc = fc[
            (fc["pm25_forecast"] > POOR_PM25) & (fc["valid_utc"] > pd.Timestamp(now))
        ]
        return fc.sort_values("horizon_h").drop_duplicates("station_id")

    # ------------------------------------------------------------------ news

    def news(self, now: datetime) -> list[NewsItem]:
        f = self.data_dir / "news.parquet"
        if not f.exists():
            return []
        d = pd.read_parquet(f)
        d = d[
            pd.to_datetime(d["published_utc"], utc=True)
            >= pd.Timestamp(now) - pd.Timedelta(days=NEWS_DAYS)
        ]
        return [
            NewsItem(
                id=f"news-{r.id}",
                type="news",
                category="news",
                title=r.title,
                detail=None,
                time_utc=pd.Timestamp(r.published_utc).to_pydatetime(),
                source=r.source,
                link=r.link,
                place=r.place if isinstance(r.place, str) else None,
                district=r.district
                if isinstance(r.district, str) and r.district
                else None,
                lat=None if pd.isna(r.lat) else float(r.lat),
                lon=None if pd.isna(r.lon) else float(r.lon),
            )
            for r in d.itertuples()
        ]

    def items(
        self, kind: str | None, district: str | None, now: datetime | None = None
    ) -> NewsSet:
        now = now or datetime.now(UTC)
        items = (self.updates(now) if kind in (None, "update") else []) + (
            self.news(now) if kind in (None, "news") else []
        )
        districts = sorted({i.district for i in items if i.district})
        if district:
            items = [i for i in items if i.district == district]
        items.sort(key=lambda i: i.time_utc, reverse=True)
        all_districts = (
            sorted(self.places.loc[self.places["kind"] == "district", "name"].unique())
            if self.places is not None else districts
        )  # fmt: skip
        return NewsSet(now_utc=now, items=items, districts=all_districts)
