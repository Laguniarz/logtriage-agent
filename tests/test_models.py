"""Testy normalizacji w modelu Incident."""

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from logtriage.models import Incident, Severity, Source


def make(**overrides):
    data = {
        "id": "x-1",
        "source": "log",
        "timestamp": "2026-12-10T02:00:00Z",
        "service": "payment-api",
        "severity": "error",
        "message": "boom",
    }
    data.update(overrides)
    return Incident(**data)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("WARN", Severity.WARNING),
        ("warning", Severity.WARNING),
        ("Fatal", Severity.CRITICAL),
        ("P1", Severity.CRITICAL),
        ("p4", Severity.INFO),
        (" error ", Severity.ERROR),
    ],
)
def test_severity_aliases(raw, expected):
    assert make(severity=raw).severity == expected


def test_unknown_severity_rejected():
    with pytest.raises(ValidationError, match="nieznany poziom"):
        make(severity="SEVERE")


@pytest.mark.parametrize(
    "raw",
    [
        "2026-12-10T02:00:00Z",
        "2026-12-10T03:00:00+01:00",
        "10.12.2026 02:00:00",
        "10.12.2026 02:00",
        int(datetime(2026, 12, 10, 2, 0, tzinfo=UTC).timestamp()),
    ],
)
def test_timestamps_normalized_to_utc(raw):
    assert make(timestamp=raw).timestamp == datetime(2026, 12, 10, 2, 0, tzinfo=UTC)


def test_bad_timestamp_rejected():
    with pytest.raises(ValidationError):
        make(timestamp="wczoraj wieczorem")


def test_service_normalized():
    assert make(service="  Payment-API ").service == "payment-api"


def test_empty_message_rejected():
    with pytest.raises(ValidationError):
        make(message="   ")


def test_unknown_field_rejected():
    with pytest.raises(ValidationError):
        make(colour="red")


def test_incident_is_immutable():
    incident = make()
    with pytest.raises(ValidationError):
        incident.message = "changed"
    assert incident.source == Source.LOG
