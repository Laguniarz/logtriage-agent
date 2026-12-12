"""Loading JSON, JSON Lines and CSV files."""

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
    assert '"Płatność nieudana"' in first.message  # quoted CSV field read correctly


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
    with pytest.raises(ValueError, match="unsupported"):
        load_file(tmp_path / "data.xml")


def test_ticket_naive_time_is_polish_local_time():
    # '10.12.2026 03:25' typed by a person is Polish local time (UTC+1 in December).
    result = load_tickets_csv(SAMPLES / "tickets.csv")
    inc = next(i for i in result.incidents if i.id == "INC-1002")
    assert inc.timestamp.isoformat() == "2026-12-10T02:25:00+00:00"


def test_log_naive_time_is_utc():
    result = load_logs_json(SAMPLES / "logs.json")
    naive = next(i for i in result.incidents if i.raw.get("ts") == "10.12.2026 02:20:00")
    assert naive.timestamp.isoformat() == "2026-12-10T02:20:00+00:00"


def test_ticket_timezone_parameter_and_summer_time(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text(
        "ticket_id,created_at,service,priority,description\n"
        "T1,01.07.2026 12:00,shop,P3,lato\n"
        "T2,2026-07-01T12:00:00Z,shop,P3,jawna strefa\n",
        encoding="utf-8",
    )
    summer = load_file(path).incidents  # Europe/Warsaw by default, UTC+2 in summer
    assert summer[0].timestamp.hour == 10
    assert summer[1].timestamp.hour == 12  # a timestamp with a zone is not shifted
    assert load_file(path, ticket_tz="UTC").incidents[0].timestamp.hour == 12


def test_log_timezone_parameter():
    result = load_many([SAMPLES / "logs.json"], log_tz="Europe/Warsaw")
    naive = next(i for i in result.incidents if i.raw.get("ts") == "10.12.2026 02:20:00")
    assert naive.timestamp.isoformat() == "2026-12-10T01:20:00+00:00"


def test_loaders_ignore_environment(monkeypatch):
    # Only config.get_settings() reads LOGTRIAGE_*; loaders get the zone as a parameter.
    monkeypatch.setenv("LOGTRIAGE_TICKET_TZ", "UTC")
    result = load_tickets_csv(SAMPLES / "tickets.csv")
    inc = next(i for i in result.incidents if i.id == "INC-1002")
    assert inc.timestamp.isoformat() == "2026-12-10T02:25:00+00:00"


SYSLOG = """\
Dec 10 06:55:46 web-01 sshd[24200]: Invalid user admin from 192.0.2.10
Dec 10 06:55:48 web-01 sshd[24200]: Failed password for invalid user admin from 192.0.2.10 port 22
Dec  9 23:59:59 web-01 kernel: Out of memory: Killed process 4242 (java)
Dec 10 07:00:01 web-01 CRON[311]: pam_unix(cron:session): session opened for user root
Dec 10 07:01:00 web-01 nginx: [error] connect() failed to upstream
this is not syslog
"""


def test_syslog(tmp_path):
    path = tmp_path / "auth.log"
    path.write_text(SYSLOG, encoding="utf-8")
    result = load_file(path, syslog_year=2026)
    assert [i.id for i in result.incidents] == ["auth-1", "auth-2", "auth-3", "auth-4", "auth-5"]
    assert [e.record for e in result.errors] == [6]
    first, _, oom, cron, nginx = result.incidents
    assert first.timestamp.isoformat() == "2026-12-10T06:55:46+00:00"
    assert first.service == "sshd" and first.host == "web-01"
    assert first.severity == Severity.WARNING
    assert oom.severity == Severity.CRITICAL and oom.timestamp.day == 9
    assert cron.severity == Severity.INFO and cron.service == "cron"
    assert nginx.severity == Severity.ERROR and nginx.service == "nginx"


def test_syslog_year_is_inferred_and_never_in_the_future(tmp_path):
    from datetime import UTC, datetime

    path = tmp_path / "auth.log"
    path.write_text(SYSLOG, encoding="utf-8")
    incidents = load_file(path).incidents
    now = datetime.now(UTC)
    assert all(i.timestamp.year in (now.year, now.year - 1) for i in incidents)
    assert all(i.timestamp.timestamp() <= now.timestamp() + 86400 for i in incidents)
