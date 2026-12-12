"""Wspólny model danych: każdy log i każde zgłoszenie staje się obiektem Incident."""

from datetime import UTC, datetime, tzinfo
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator


class Source(StrEnum):
    """Skąd pochodzi rekord."""

    LOG = "log"
    TICKET = "ticket"


class Severity(StrEnum):
    """Znormalizowany poziom ważności, od najmniej do najbardziej poważnego."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# Różne systemy nazywają poziomy po swojemu. Sprowadzamy je do jednej skali.
SEVERITY_ALIASES: dict[str, Severity] = {
    "debug": Severity.DEBUG,
    "trace": Severity.DEBUG,
    "info": Severity.INFO,
    "notice": Severity.INFO,
    "warn": Severity.WARNING,
    "warning": Severity.WARNING,
    "err": Severity.ERROR,
    "error": Severity.ERROR,
    "crit": Severity.CRITICAL,
    "critical": Severity.CRITICAL,
    "fatal": Severity.CRITICAL,
    "emerg": Severity.CRITICAL,
    # priorytety zgłoszeń w stylu ITIL
    "p1": Severity.CRITICAL,
    "p2": Severity.ERROR,
    "p3": Severity.WARNING,
    "p4": Severity.INFO,
}

# Formaty dat spotykane w danych poza ISO 8601 (który pydantic obsługuje sam).
EXTRA_DATETIME_FORMATS = ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%Y/%m/%d %H:%M:%S")


class Incident(BaseModel):
    """Jeden rekord do analizy, niezależnie od tego, czy przyszedł z logów, czy ze zgłoszeń."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1)
    source: Source
    timestamp: datetime
    service: str = Field(min_length=1)
    severity: Severity
    message: str = Field(min_length=1)
    host: str | None = None
    title: str | None = None
    reporter: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict, repr=False)

    @field_validator("severity", mode="before")
    @classmethod
    def normalize_severity(cls, value: Any) -> Severity:
        key = str(value).strip().lower()
        if key not in SEVERITY_ALIASES:
            raise ValueError(f"nieznany poziom ważności: {value!r}")
        return SEVERITY_ALIASES[key]

    @field_validator("service", mode="before")
    @classmethod
    def normalize_service(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_extra_formats(cls, value: Any) -> Any:
        if isinstance(value, str):
            for fmt in EXTRA_DATETIME_FORMATS:
                try:
                    return datetime.strptime(value.strip(), fmt)
                except ValueError:
                    continue
        return value  # ISO 8601 i epoch (liczba) obsłuży pydantic

    @field_validator("timestamp", mode="after")
    @classmethod
    def to_utc(cls, value: datetime, info: ValidationInfo) -> datetime:
        # Data bez strefy jest w strefie podanej przez loader (context={"tz": ...}),
        # domyślnie w UTC. Wynik zawsze sprowadzamy do UTC, żeby dało się porównywać czasy.
        if value.tzinfo is None:
            zone: tzinfo = (info.context or {}).get("tz") or UTC
            value = value.replace(tzinfo=zone)
        return value.astimezone(UTC)
