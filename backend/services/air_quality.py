"""What the API returns, built from any AirQualityRepository: station status (active/stale),
display values ("500+"), hourly series and AQI frames for the time slider.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from backend.config import Settings
from backend.models.schemas import (
    AqiAt,
    AqiFrames,
    AqiPoint,
    Series,
    Station,
    StationAqi,
    StationList,
    Status,
)
from backend.services.repository import AirQualityRepository, AqiRecord

HOUR = timedelta(hours=1)
IST = ZoneInfo("Asia/Kolkata")
SERIES_PARAMETERS = ["pm25", "pm10", "no2", "so2", "co", "o3"]
UNITS = {p: "µg/m³" for p in SERIES_PARAMETERS} | {"co": "mg/m³"}
SOURCE = "CPCB/APPCB stations: CPCB portal files and the OpenAQ archive/API; AQI computed with CPCB rules"


def to_hour(t: datetime) -> datetime:
    """The hour label containing t: the start of its IST clock hour, in UTC (hh:30 UTC).

    A time without a time zone is taken as UTC.
    """
    t = t.replace(tzinfo=UTC) if t.tzinfo is None else t
    return t.astimezone(IST).replace(minute=0, second=0, microsecond=0).astimezone(UTC)


def hours(start: datetime, end: datetime) -> list[datetime]:
    n = int((end - start) / HOUR) + 1
    return [start + i * HOUR for i in range(n)]


def aqi_display(aqi: int | None) -> str | None:
    if aqi is None:
        return None
    return "500+" if aqi > 500 else str(aqi)


def aqi_point(r: AqiRecord) -> AqiPoint:
    return AqiPoint(
        time_utc=r.time_utc,
        until_utc=r.time_utc + HOUR,
        aqi=r.aqi,
        aqi_display=aqi_display(r.aqi),
        category=r.category,
        prominent=r.prominent,
        reason=r.reason,
    )


class AirQualityService:
    def __init__(self, repo: AirQualityRepository, settings: Settings):
        self.repo = repo
        self.settings = settings

    def stations(self) -> StationList:
        """Stations with their status and newest AQI.

        `status` comes from the newest reading, not from the AQI: a station that reports again
        after a gap gets no 24-h AQI for hours (the window needs 16 hours of data), yet it is
        not silent. Whether its newest AQI may be shown as the current one is `aqi_current`.
        Both compare with the newest reading of any station, not with the clock: during a
        feed outage the banner says so instead.
        """
        latest = {r.station_id: r for r in self.repo.latest_aqi()}
        records = self.repo.stations()
        reference = max((r.time_utc for r in latest.values()), default=None)
        stale_after = timedelta(hours=self.settings.stale_after_hours)

        def last_seen(s) -> datetime | None:
            r = latest.get(s.id)
            return s.last_reading_utc or (r.time_utc + HOUR if r else None)

        newest = max((t for t in map(last_seen, records) if t), default=None)
        out = []
        for s in records:
            r = latest.get(s.id)
            seen = last_seen(s)
            if seen is None:
                status = "no_data"
            elif newest - seen > stale_after:
                status = "stale"
            else:
                status = "active"
            out.append(
                Station(
                    id=s.id,
                    name=s.name,
                    station=s.station,
                    city=s.city,
                    lat=s.lat,
                    lon=s.lon,
                    status=status,
                    first_hour_utc=s.first_hour_utc,
                    last_reading_utc=s.last_reading_utc,
                    latest=aqi_point(r) if r else None,
                    aqi_current=(
                        status == "active"
                        and r is not None
                        and newest - (r.time_utc + HOUR) <= stale_after
                    ),
                )
            )
        return StationList(
            reference_utc=reference,
            stale_after_hours=self.settings.stale_after_hours,
            stations=out,
        )

    def status(self, now: datetime | None = None) -> Status:
        now = now or datetime.now(UTC)
        stations = self.stations().stations
        readings = [s.last_reading_utc for s in stations if s.last_reading_utc]
        latest = max(readings, default=None)
        age = (now - latest).total_seconds() / 3600 if latest else None
        return Status(
            now_utc=now,
            latest_data_utc=latest,
            latest_data_age_hours=None if age is None else round(age, 1),
            feed_delayed=age is None or age > self.settings.feed_delayed_after_hours,
            stations_active=sum(s.status == "active" for s in stations),
            stations_stale=sum(s.status == "stale" for s in stations),
            notice=self.settings.notice,
            source=SOURCE,
        )

    def _window(self, end: datetime, days: int) -> tuple[datetime, datetime]:
        days = max(1, min(days, self.settings.max_days))
        end = to_hour(end)
        return end - (days * 24 - 1) * HOUR, end

    def _latest_hour(self, station_id: int) -> datetime:
        """The newest hour to show for one station: the hour of its newest AQI.

        A station that reports without a current AQI (back after a gap) gets its newest hour
        with values instead, so its panel does not end days ago.
        """
        st = next(s for s in self.stations().stations if s.id == station_id)
        end = st.latest.time_utc if st.latest else None
        if st.status == "active" and not st.aqi_current and st.last_reading_utc:
            upto = to_hour(st.last_reading_utc)
            since = upto - timedelta(hours=self.settings.stale_after_hours)
            rows = self.repo.hourly_between(station_id, since, upto, SERIES_PARAMETERS)
            newest = max((v.time_utc for v in rows), default=None)
            if newest is not None and (end is None or newest > end):
                end = newest
        return end or datetime.now(UTC)

    def series(self, station_id: int, end: datetime | None, days: int) -> Series:
        """Hourly values, AQI and sub-indices of one station; KeyError if unknown."""
        if station_id not in {s.id for s in self.repo.stations()}:
            raise KeyError(station_id)
        if end is None:
            end = self._latest_hour(station_id)
        start, end = self._window(end, days)
        times = hours(start, end)
        index = {t: i for i, t in enumerate(times)}

        values = {p: [None] * len(times) for p in SERIES_PARAMETERS}
        for v in self.repo.hourly_between(station_id, start, end, SERIES_PARAMETERS):
            values[v.parameter][index[v.time_utc]] = round(v.value, 3)
        aqi = [None] * len(times)
        prominent = [None] * len(times)
        sub_index = {p: [None] * len(times) for p in SERIES_PARAMETERS}
        for r in self.repo.aqi_between(start, end, station_id):
            i = index[r.time_utc]
            aqi[i], prominent[i] = r.aqi, r.prominent
            for p in SERIES_PARAMETERS:
                sub_index[p][i] = r.sub_index.get(p)
        return Series(
            station_id=station_id,
            start_utc=start,
            end_utc=end,
            times_utc=times,
            units=UNITS,
            values=values,
            aqi=aqi,
            sub_index=sub_index,
            prominent=prominent,
        )

    def aqi_at(self, time: datetime) -> AqiAt:
        t = to_hour(time)
        rows = {r.station_id: r for r in self.repo.aqi_between(t, t)}
        stations = []
        for s in self.repo.stations():
            r = rows.get(s.id)
            stations.append(
                StationAqi(
                    id=s.id,
                    aqi=r.aqi if r else None,
                    aqi_display=aqi_display(r.aqi) if r else None,
                    category=r.category if r else None,
                    prominent=r.prominent if r else None,
                )
            )
        return AqiAt(time_utc=t, until_utc=t + HOUR, stations=stations)

    def frames(self, end: datetime | None, days: int) -> AqiFrames:
        """AQI of every station for every hour of a window (for the time slider)."""
        if end is None:
            end = self.stations().reference_utc or datetime.now(UTC)
        start, end = self._window(end, days)
        times = hours(start, end)
        index = {t: i for i, t in enumerate(times)}
        ids = [s.id for s in self.repo.stations()]
        row = {sid: i for i, sid in enumerate(ids)}
        grid: list[list[int | None]] = [[None] * len(times) for _ in ids]
        for r in self.repo.aqi_between(start, end):
            grid[row[r.station_id]][index[r.time_utc]] = r.aqi
        return AqiFrames(
            start_utc=start, end_utc=end, times_utc=times, station_ids=ids, aqi=grid
        )
