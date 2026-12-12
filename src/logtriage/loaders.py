"""Wczytywanie logów (JSON / JSON Lines) i zgłoszeń (CSV) do listy obiektów Incident.

Zasada: błędny rekord nie zatrzymuje wczytywania. Trafia do listy błędów z numerem
rekordu, a poprawne rekordy przechodzą dalej (decyzja C1 w DECISIONS.md).

Strefy czasowe: daty bez strefy w logach traktujemy jako UTC (serwery zwykle logują w UTC),
a w zgłoszeniach jako czas lokalny (ludzie piszą „10.12.2026 03:25” po polsku).
Obie strefy da się zmienić: LOGTRIAGE_LOG_TZ i LOGTRIAGE_TICKET_TZ.
"""

import csv
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from logtriage.config import DEFAULT_LOG_TZ, DEFAULT_TICKET_TZ
from logtriage.models import Incident, Source


@dataclass(frozen=True)
class LoadError:
    file: str
    record: int  # numer rekordu liczony od 1 (dla CSV: wiersz danych, bez nagłówka)
    error: str


@dataclass
class LoadResult:
    incidents: list[Incident] = field(default_factory=list)
    errors: list[LoadError] = field(default_factory=list)

    def extend(self, other: "LoadResult") -> None:
        self.incidents.extend(other.incidents)
        self.errors.extend(other.errors)


def _first(record: dict[str, Any], *keys: str) -> Any:
    """Zwraca wartość pierwszego istniejącego i niepustego klucza (różne nazwy tego samego pola)."""
    for key in keys:
        value = record.get(key)
        if value not in (None, ""):
            return value
    return None


def _build(tz: str, **fields: Any) -> Incident:
    """Tworzy Incident, pomijając brakujące pola, żeby pydantic zgłosił je jako wymagane.

    tz to strefa dla dat zapisanych bez strefy (np. „10.12.2026 03:25”).
    """
    data = {key: value for key, value in fields.items() if value is not None}
    return Incident.model_validate(data, context={"tz": ZoneInfo(tz)})


def _short_error(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())


def log_record_to_incident(
    record: dict[str, Any], default_id: str, tz: str = DEFAULT_LOG_TZ
) -> Incident:
    """Mapuje jeden wpis logu na Incident. Rzuca ValidationError, gdy dane są błędne."""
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
    """Mapuje jeden wiersz CSV ze zgłoszeniem na Incident."""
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
            result.errors.append(LoadError(path.name, number, "rekord nie jest obiektem JSON"))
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
    path: str | Path, log_tz: str | None = None, ticket_tz: str | None = None
) -> LoadResult:
    """Wczytuje jeden plik. Strefy domyślne: z LOGTRIAGE_LOG_TZ / LOGTRIAGE_TICKET_TZ."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in (".json", ".jsonl"):
        return load_logs_json(path, log_tz or _env_tz("LOGTRIAGE_LOG_TZ", DEFAULT_LOG_TZ))
    if suffix == ".csv":
        return load_tickets_csv(
            path, ticket_tz or _env_tz("LOGTRIAGE_TICKET_TZ", DEFAULT_TICKET_TZ)
        )
    raise ValueError(f"nieobsługiwany format pliku: {path.suffix} ({path.name})")


def _env_tz(name: str, default: str) -> str:
    value = os.getenv(name, default)
    try:
        ZoneInfo(value)  # zła nazwa ma dać czytelny błąd od razu, a nie przy każdym rekordzie
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"{name}: nieznana strefa czasowa {value!r}") from exc
    return value


def load_many(
    paths: Iterable[str | Path], log_tz: str | None = None, ticket_tz: str | None = None
) -> LoadResult:
    """Wczytuje wiele plików i zwraca incydenty posortowane po czasie."""
    result = LoadResult()
    for path in paths:
        result.extend(load_file(path, log_tz, ticket_tz))
    result.incidents.sort(key=lambda incident: incident.timestamp)
    return result
