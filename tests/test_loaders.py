"""Testy wczytywania plików JSON, JSON Lines i CSV."""

import json
from pathlib import Path

import pytest

from logtriage.loaders import load_file, load_logs_json, load_many, load_tickets_csv
from logtriage.models import Severity, Source

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"


def test_sample_logs():
    result = load_logs_json(SAMPLES / "logs.json")
    assert len(result.incidents) == 13
    assert [e.record for e in result.errors] == [14, 15, 16]
    assert all(i.source == Source.LOG for i in result.incidents)


def test_sample_tickets():
    result = load_tickets_csv(SAMPLES / "tickets.csv")
    assert len(result.incidents) == 6
    assert [e.record for e in result.errors] == [7, 8]
    first = result.incidents[0]
    assert first.id == "INC-1001"
    assert first.severity == Severity.CRITICAL
    assert '"Płatność nieudana"' in first.message  # cudzysłowy w CSV wczytane poprawnie


def test_missing_field_reported_as_required():
    result = load_logs_json(SAMPLES / "logs.json")
    assert "Field required" in result.errors[-1].error


def test_load_many_sorted_by_time():
    result = load_many([SAMPLES / "tickets.csv", SAMPLES / "logs.json"])
    times = [i.timestamp for i in result.incidents]
    assert times == sorted(times)
    assert len(result.incidents) == 19
    assert len(result.errors) == 5


def test_jsonl(tmp_path):
    path = tmp_path / "app.jsonl"
    lines = [
        {"ts": "2026-12-10T01:00:00Z", "level": "info", "service": "a", "msg": "ok"},
        {"ts": "2026-12-10T01:01:00Z", "level": "error", "service": "a", "msg": "fail"},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    result = load_file(path)
    assert [i.id for i in result.incidents] == ["app-1", "app-2"]
    assert not result.errors


def test_non_object_record(tmp_path):
    path = tmp_path / "weird.json"
    path.write_text(
        '[1, {"ts": "2026-12-10T01:00:00Z", "level": "info", "service": "a", "msg": "ok"}]'
    )
    result = load_file(path)
    assert len(result.incidents) == 1
    assert result.errors[0].record == 1


def test_unsupported_format(tmp_path):
    with pytest.raises(ValueError, match="nieobsługiwany"):
        load_file(tmp_path / "data.xml")


def test_ticket_naive_time_is_polish_local_time():
    # „10.12.2026 03:25” wpisane przez człowieka to czas polski (UTC+1 w grudniu).
    result = load_tickets_csv(SAMPLES / "tickets.csv")
    inc = next(i for i in result.incidents if i.id == "INC-1002")
    assert inc.timestamp.isoformat() == "2026-12-10T02:25:00+00:00"


def test_log_naive_time_is_utc():
    result = load_logs_json(SAMPLES / "logs.json")
    naive = next(i for i in result.incidents if i.raw.get("ts") == "10.12.2026 02:20:00")
    assert naive.timestamp.isoformat() == "2026-12-10T02:20:00+00:00"


def test_timezone_from_env_and_summer_time(tmp_path, monkeypatch):
    path = tmp_path / "t.csv"
    path.write_text(
        "ticket_id,created_at,service,priority,description\n"
        "T1,01.07.2026 12:00,shop,P3,lato\n"
        "T2,2026-07-01T12:00:00Z,shop,P3,jawna strefa\n",
        encoding="utf-8",
    )
    summer = load_file(path).incidents  # domyślnie Europe/Warsaw, latem UTC+2
    assert summer[0].timestamp.hour == 10
    assert summer[1].timestamp.hour == 12  # data ze strefą nie jest przesuwana
    monkeypatch.setenv("LOGTRIAGE_TICKET_TZ", "UTC")
    assert load_file(path).incidents[0].timestamp.hour == 12


def test_unknown_timezone_is_clear_error(tmp_path, monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_LOG_TZ", "Mars/Olympus")
    with pytest.raises(ValueError, match="LOGTRIAGE_LOG_TZ"):
        load_file(SAMPLES / "logs.json")
