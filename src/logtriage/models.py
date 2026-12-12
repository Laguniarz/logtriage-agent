"""Common data model: every log entry and every ticket becomes an Incident."""

from datetime import UTC, datetime, tzinfo
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator


class Source(StrEnum):
    """Where a record comes from."""

    LOG = "log"
    TICKET = "ticket"


class Severity(StrEnum):
    """Normalised severity, from least to most serious."""

    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# Every system names its levels differently. We map them onto one scale.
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
    # ITIL-style ticket priorities
    "p1": Severity.CRITICAL,
    "p2": Severity.ERROR,
    "p3": Severity.WARNING,
    "p4": Severity.INFO,
}

# Date formats seen in the data besides ISO 8601 (which pydantic handles itself).
EXTRA_DATETIME_FORMATS = ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%Y/%m/%d %H:%M:%S")


class Incident(BaseModel):
    """One record to analyse, whether it came from logs or from tickets."""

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
            raise ValueError(f"unknown severity: {value!r}")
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
        return value  # ISO 8601 and epoch numbers are handled by pydantic

    @field_validator("timestamp", mode="after")
    @classmethod
    def to_utc(cls, value: datetime, info: ValidationInfo) -> datetime:
        # A timestamp without a zone is in the zone given by the loader
        # (context={"tz": ...}), UTC by default. Everything is stored in UTC.
        if value.tzinfo is None:
            zone: tzinfo = (info.context or {}).get("tz") or UTC
            value = value.replace(tzinfo=zone)
        return value.astimezone(UTC)
