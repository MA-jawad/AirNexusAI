"""Weekly data.gov.in check (task 15): no network; a fake `get` stands in for httpx.get.

Run: .venv/bin/python -m pytest tests/test_datagov_check.py
"""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from pipeline import datagov_check as dg

KEY = "secret-test-key-123"
NOW = datetime(2026, 11, 8, 6, 30, tzinfo=timezone.utc)


class Answer:
    def __init__(self, status: int, body: dict | str):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body)


def fake(answer=None, error=None):
    calls = []

    def get(url, params, timeout):
        calls.append(params)
        if error:
            raise error
        return answer

    get.calls = calls
    return get


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(dg, "LOG_FILE", tmp_path / "datagov_check.log")
    monkeypatch.setattr(dg, "STATE_FILE", tmp_path / "datagov_check.json")
    monkeypatch.setattr(dg, "RAW_DIR", tmp_path / "raw")
    return tmp_path


def test_logs_when_data_comes_back(files):
    rows = [
        {"station": "Gulzarpet, Anantapur - APPCB", "pollutant_id": "PM2.5", "last_update": "08-11-2026 11:00:00"},
        {"station": "Secretariat, Amaravati - APPCB", "pollutant_id": "PM2.5", "last_update": "08-11-2026 12:00:00"},
    ]
    line = dg.weekly(KEY, now=NOW, get=fake(Answer(200, {"records": rows, "total": 2})))
    assert line.startswith("data: YES (2 records, 2 stations")
    log = (files / "datagov_check.log").read_text()
    assert "2026-11-08 12:00 IST" in log and "data: YES" in log


@pytest.mark.parametrize(
    "answer, error, expected",
    [
        (Answer(502, ""), None, "data: no (HTTP 502, 0 records)"),
        (Answer(200, {"records": [], "total": 0}), None, "data: no (HTTP 200, 0 records)"),
        (None, httpx.ReadTimeout("timed out"), "data: no (no answer: ReadTimeout"),
    ],
)
def test_logs_when_there_is_no_data(answer, error, expected):
    assert dg.weekly(KEY, now=NOW, get=fake(answer, error)).startswith(expected)


def test_at_most_once_a_week(files):
    get = fake(Answer(502, ""))
    assert dg.weekly(KEY, now=NOW, get=get) is not None
    assert dg.weekly(KEY, now=NOW + timedelta(days=6, hours=23), get=get) is None
    assert dg.weekly(KEY, now=NOW + timedelta(days=7), get=get) is not None
    assert len(get.calls) == 2
    assert len((files / "datagov_check.log").read_text().splitlines()) == 2


def test_the_key_is_never_kept(files):
    dg.weekly(KEY, now=NOW, get=fake(Answer(403, f'{{"message": "bad key {KEY}"}}')))
    kept = "".join(p.read_text() for p in files.rglob("*") if p.is_file())
    assert KEY not in kept and "***" in kept


def test_missing_key_logs_without_a_request():
    get = fake(Answer(200, {}))
    assert "missing" in dg.weekly("", now=NOW, get=get)
    assert get.calls == []
