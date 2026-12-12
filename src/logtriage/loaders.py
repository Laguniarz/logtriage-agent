"""Loading logs (JSON / JSON Lines) and tickets (CSV) into Incident objects.

Rule: a bad record does not stop loading. It goes to an error list with its record
number, and the valid records go through (decision C1 in DECISIONS.md).

Time zones: timestamps without a zone are read in log_tz for logs (servers usually log
in UTC) and in ticket_tz for tickets (people write "10.12.2026 03:25" in local time).
Both come from Settings.
"""

import csv
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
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


def load_file(
    path: str | Path, log_tz: str = DEFAULT_LOG_TZ, ticket_tz: str = DEFAULT_TICKET_TZ
) -> LoadResult:
    """Loads one file, choosing the loader by extension."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".json", ".jsonl"):
        return load_logs_json(path, log_tz)
    if suffix == ".csv":
        return load_tickets_csv(path, ticket_tz)
    raise ValueError(f"unsupported file format: {path.suffix} ({path.name})")


def load_many(
    paths: Iterable[str | Path],
    log_tz: str = DEFAULT_LOG_TZ,
    ticket_tz: str = DEFAULT_TICKET_TZ,
) -> LoadResult:
    """Loads several files and returns incidents sorted by time."""
    result = LoadResult()
    for path in paths:
        result.extend(load_file(path, log_tz, ticket_tz))
    result.incidents.sort(key=lambda incident: incident.timestamp)
    return result
