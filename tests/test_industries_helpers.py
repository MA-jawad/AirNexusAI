"""Shared fixture: a small data folder for API tests (stations, AQI, hourly)."""

import pytest

from tests.test_api import aqi_rows, hourly_rows, station_rows


@pytest.fixture
def data_dir(tmp_path):
    station_rows().to_parquet(tmp_path / "stations.parquet")
    aqi_rows().to_parquet(tmp_path / "aqi_hourly.parquet")
    hourly_rows().to_parquet(tmp_path / "hourly.parquet")
    return tmp_path
