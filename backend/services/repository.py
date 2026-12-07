"""Data access interface. The API only talks to this, so the Parquet implementation can be
swapped for PostGIS (same methods, same records) without changing the API.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class StationRecord:
    id: int
    name: str
    station: str
    city: str
    lat: float
    lon: float
    first_hour_utc: datetime | None
    last_reading_utc: datetime | None


@dataclass(frozen=True)
class AqiRecord:
    station_id: int
    time_utc: datetime
    aqi: int | None
    category: str | None
    prominent: str | None
    reason: str | None
    sub_index: dict[str, float | None] = field(default_factory=dict)


@dataclass(frozen=True)
class HourlyValue:
    station_id: int
    time_utc: datetime
    parameter: str
    value: float
    unit: str


class AirQualityRepository(Protocol):
    def stations(self) -> list[StationRecord]:
        """All stations (merged IDs), with data coverage."""
        ...

    def latest_aqi(self) -> list[AqiRecord]:
        """Per station, the newest hour that has an AQI."""
        ...

    def aqi_between(
        self, start: datetime, end: datetime, station_id: int | None = None
    ) -> list[AqiRecord]:
        """AQI rows with start <= time_utc <= end (one station or all)."""
        ...

    def hourly_between(
        self, station_id: int, start: datetime, end: datetime, parameters: list[str]
    ) -> list[HourlyValue]:
        """Hourly values that the AQI may use (valid, gas spikes left out)."""
        ...
