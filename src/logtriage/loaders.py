"""Loading logs (JSON / JSON Lines / syslog text) and tickets (CSV) into Incident objects.

Rule: a bad record does not stop loading. It goes to an error list with its record
number, and the valid records go through (decision C1 in DECISIONS.md).

Time zones: timestamps without a zone are read in log_tz for logs (servers usually log
in UTC) and in ticket_tz for tickets (people write "10.12.2026 03:25" in local time).
Both come from Settings.

Syslog lines ("Dec 10 06:55:46 host sshd[24200]: message") have no year and no severity.
The year is given or inferred (this year, or last year if the date would be in the future),
and the severity is guessed from keywords, which is good enough for triage and documented
as a heuristic.
"""

import csv
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from logtriage.config import DEFAULT_LOG_TZ, DEFAULT_TICKET_TZ
from logtriage.models import Incident, Source


@dataclass(frozen=True)
class LoadError:
    file: str
    record: int  # 1-based record number (for CSV: data row, header excluded)
    error: str


@dataclass
class LoadResult:
    incidents: list[Incident] = field(default_factory=list)
    errors: list[LoadError] = field(default_factory=list)

    def extend(self, other: "LoadResult") -> None:
        self.incidents.extend(other.incidents)
        self.errors.extend(other.errors)


def _first(record: dict[str, Any], *keys: str) -> Any:
    """Value of the first present, non-empty key (different names for the same field)."""
    for key in keys:
        value = record.get(key)
        if value not in (None, ""):
            return value
    return None


def _build(tz: str, **fields: Any) -> Incident:
    """Builds an Incident, dropping missing fields so pydantic reports them as required."""
    data = {key: value for key, value in fields.items() if value is not None}
    return Incident.model_validate(data, context={"tz": ZoneInfo(tz)})


def _short_error(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


def log_record_to_incident(
    record: dict[str, Any], default_id: str, tz: str = DEFAULT_LOG_TZ
) -> Incident:
    """Maps one log entry to an Incident. Raises ValidationError for bad data."""
    return _build(
        tz,
        id=str(_first(record, "id", "event_id") or default_id),
        source=Source.LOG,
        timestamp=_first(record, "timestamp", "ts", "time", "@timestamp"),
        service=_first(record, "service", "app", "component"),
        severity=_first(record, "level", "severity", "lvl"),
        message=_first(record, "message", "msg"),
        host=_first(record, "host", "hostname"),
        raw=record,
    )


def ticket_row_to_incident(
    row: dict[str, Any], default_id: str, tz: str = DEFAULT_TICKET_TZ
) -> Incident:
    """Maps one CSV ticket row to an Incident."""
    return _build(
        tz,
        id=str(_first(row, "ticket_id", "id") or default_id),
        source=Source.TICKET,
        timestamp=_first(row, "created_at", "opened", "timestamp"),
        service=_first(row, "service", "affected_service"),
        severity=_first(row, "priority", "severity"),
        message=_first(row, "description", "details"),
        title=_first(row, "title", "summary"),
        reporter=_first(row, "reporter", "opened_by"),
        raw=dict(row),
    )


def _read_json_records(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    data = json.loads(text)
    return data if isinstance(data, list) else [data]


def load_logs_json(path: str | Path, tz: str = DEFAULT_LOG_TZ) -> LoadResult:
    path = Path(path)
    result = LoadResult()
    for number, record in enumerate(_read_json_records(path), start=1):
        if not isinstance(record, dict):
            result.errors.append(LoadError(path.name, number, "record is not a JSON object"))
            continue
        try:
            result.incidents.append(log_record_to_incident(record, f"{path.stem}-{number}", tz))
        except ValidationError as exc:
            result.errors.append(LoadError(path.name, number, _short_error(exc)))
    return result


def load_tickets_csv(path: str | Path, tz: str = DEFAULT_TICKET_TZ) -> LoadResult:
    path = Path(path)
    result = LoadResult()
    with path.open(encoding="utf-8", newline="") as handle:
        for number, row in enumerate(csv.DictReader(handle), start=1):
            try:
                result.incidents.append(ticket_row_to_incident(row, f"{path.stem}-{number}", tz))
            except ValidationError as exc:
                result.errors.append(LoadError(path.name, number, _short_error(exc)))
    return result


SYSLOG_LINE = re.compile(
    r"^(?P<ts>[A-Z][a-z]{2} +\d{1,2} \d{2}:\d{2}:\d{2}) (?P<host>\S+) "
    r"(?P<proc>[\w./-]+)(?:\[\d+\])?: (?P<msg>.+)$"
)
# Checked in order; the first match wins. Everything else is INFO.
SYSLOG_SEVERITY = (
    ("critical", re.compile(r"\b(panic|emerg|segfault|out of memory)\b", re.I)),
    ("error", re.compile(r"\b(error|fatal|failed to|cannot|can't)\b", re.I)),
    (
        "warning",
        re.compile(
            r"failed password|invalid user|authentication failure|break-in|"
            r"did not receive identification|\bwarn",
            re.I,
        ),
    ),
)


def _syslog_severity(message: str) -> str:
    return next((level for level, rx in SYSLOG_SEVERITY if rx.search(message)), "info")


def _syslog_year(month_day: str, tz: str) -> int:
    """This year, unless that puts the entry more than a day in the future."""
    now = datetime.now(ZoneInfo(tz))
    stamp = datetime.strptime(f"{now.year} {month_day}", "%Y %b %d %H:%M:%S")
    future = stamp.replace(tzinfo=ZoneInfo(tz)) > now + timedelta(days=1)
    return now.year - 1 if future else now.year


def load_syslog(path: str | Path, tz: str = DEFAULT_LOG_TZ, year: int | None = None) -> LoadResult:
    """Classic syslog text (e.g. /var/log/auth.log). The service is the process name."""
    path = Path(path)
    result = LoadResult()
    with path.open(encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle, start=1):
            match = SYSLOG_LINE.match(line.rstrip("\n"))
            if match is None:
                if line.strip():
                    result.errors.append(LoadError(path.name, number, "not a syslog line"))
                continue
            month_day = " ".join(match["ts"].split())
            stamp = f"{year or _syslog_year(month_day, tz)} {month_day}"
            timestamp = datetime.strptime(stamp, "%Y %b %d %H:%M:%S").isoformat()
            try:
                incident = _build(
                    tz,
                    id=f"{path.stem}-{number}",
                    source=Source.LOG,
                    timestamp=timestamp,
                    service=match["proc"],
                    severity=_syslog_severity(match["msg"]),
                    message=match["msg"],
                    host=match["host"],
                    raw={"line": line.rstrip("\n")},
                )
            except ValidationError as exc:
                result.errors.append(LoadError(path.name, number, _short_error(exc)))
                continue
            result.incidents.append(incident)
    return result


def load_file(
    path: str | Path,
    log_tz: str = DEFAULT_LOG_TZ,
    ticket_tz: str = DEFAULT_TICKET_TZ,
    syslog_year: int | None = None,
) -> LoadResult:
    """Loads one file, choosing the loader by extension."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".json", ".jsonl"):
        return load_logs_json(path, log_tz)
    if suffix == ".log":
        return load_syslog(path, log_tz, syslog_year)
    if suffix == ".csv":
        return load_tickets_csv(path, ticket_tz)
    raise ValueError(f"unsupported file format: {path.suffix} ({path.name})")


def load_many(
    paths: Iterable[str | Path],
    log_tz: str = DEFAULT_LOG_TZ,
    ticket_tz: str = DEFAULT_TICKET_TZ,
    syslog_year: int | None = None,
) -> LoadResult:
    """Loads several files and returns incidents sorted by time."""
    result = LoadResult()
    for path in paths:
        result.extend(load_file(path, log_tz, ticket_tz, syslog_year))
    result.incidents.sort(key=lambda incident: incident.timestamp)
    return result
