"""Narzędzia agenta (function calling).

Każde narzędzie ma: model pydantic opisujący wejście (z niego powstaje schemat JSON dla API
i walidacja), opis dla modelu oraz funkcję w Pythonie. Narzędzia nie rzucają wyjątków do
pętli agenta: błąd wraca do modelu jako tool_result z is_error=True, żeby mógł się poprawić.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from anthropic import transform_schema
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from logtriage.models import Incident, Severity

SEVERITY_ORDER = list(Severity)
MAX_RESULT_CHARS = 6000  # nie zalewamy kontekstu modelu ogromnymi wynikami


# ---------- wejścia narzędzi ----------


class SearchLogsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        description="Słowa kluczowe, np. 'db pool timeout'. Wielkość liter bez znaczenia."
    )
    service: str | None = Field(
        default=None, description="Ogranicz do jednej usługi, np. 'db-primary'."
    )
    around: datetime | None = Field(
        default=None, description="Środek okna czasowego, ISO 8601 UTC, np. czas incydentu."
    )
    minutes: int = Field(
        default=30, ge=1, le=1440, description="Połowa szerokości okna w minutach."
    )
    min_severity: Severity | None = Field(default=None, description="Minimalny poziom ważności.")
    limit: int = Field(default=10, ge=1, le=30, description="Maksymalna liczba wyników.")

    @field_validator("around")
    @classmethod
    def assume_utc(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value


class ServiceStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: str = Field(description="Nazwa usługi, np. 'payment-api'.")


class IncidentSummaryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    incident_id: str = Field(description="Id analizowanego incydentu.")
    title: str = Field(description="Krótki tytuł, do 80 znaków.")
    impact: str = Field(description="Wpływ na użytkowników i biznes.")
    root_cause: str = Field(description="Prawdopodobna przyczyna źródłowa.")
    timeline: list[str] = Field(description="Najważniejsze zdarzenia: 'HH:MM UTC - opis'.")
    actions: list[str] = Field(description="Zalecane następne kroki.")


# ---------- implementacja ----------


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_model: type[BaseModel]
    run: Callable[[Any], str]

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": transform_schema(self.input_model),
            "strict": True,  # API gwarantuje, że argumenty pasują do schematu
        }


class ToolBox:
    """Narzędzia działające na wczytanych rekordach i (mockowanym) statusie usług."""

    def __init__(
        self,
        records: list[Incident],
        service_status: dict[str, dict[str, Any]],
        reports_dir: Path = Path("reports"),
    ) -> None:
        self.records = records
        self.service_status = service_status
        self.reports_dir = reports_dir
        self.known_ids = {r.id for r in records}
        self.tools = {
            tool.name: tool
            for tool in (
                Tool(
                    "search_logs",
                    "Przeszukuje wczytane logi i zgłoszenia po słowach kluczowych. Zwraca rekordy "
                    "z id, czasem, usługą, poziomem i treścią, najlepiej dopasowane najpierw. "
                    "Użyj, aby znaleźć przyczynę i powiązane zdarzenia w oknie czasowym incydentu.",
                    SearchLogsInput,
                    self.search_logs,
                ),
                Tool(
                    "get_service_status",
                    "Zwraca aktualny status usługi z monitoringu (operational/degraded/down), "
                    "metryki, zależności (depends_on) i datę ostatniego wdrożenia.",
                    ServiceStatusInput,
                    self.get_service_status,
                ),
                Tool(
                    "create_incident_summary",
                    "Zapisuje podsumowanie incydentu (raport dla dyżurnego) do pliku Markdown. "
                    "Wywołaj dokładnie raz, na końcu analizy, gdy znasz przyczynę.",
                    IncidentSummaryInput,
                    self.create_incident_summary,
                ),
            )
        }

    def definitions(self) -> list[dict[str, Any]]:
        return [tool.definition() for tool in self.tools.values()]

    def execute(self, name: str, raw_input: dict[str, Any]) -> tuple[str, bool]:
        """Uruchamia narzędzie. Zwraca (treść wyniku, czy_błąd)."""
        tool = self.tools.get(name)
        if tool is None:
            return f"Nieznane narzędzie: {name}", True
        try:
            args = tool.input_model.model_validate(raw_input)
        except ValidationError as exc:
            return f"Błędne argumenty: {exc.errors(include_url=False)}", True
        try:
            output = tool.run(args)
        except Exception as exc:  # narzędzie nie może wywrócić agenta
            return f"Błąd narzędzia {name}: {exc}", True
        if len(output) > MAX_RESULT_CHARS:
            output = output[:MAX_RESULT_CHARS] + "\n... (wynik obcięty)"
        return output, False

    # --- search_logs ---

    def search_logs(self, args: SearchLogsInput) -> str:
        terms = [t for t in re.split(r"\W+", args.query.lower()) if t]
        if not terms:
            return "Puste zapytanie."
        hits: list[tuple[int, Incident]] = []
        for record in self.records:
            if args.service and record.service != args.service.strip().lower():
                continue
            if args.around and abs(record.timestamp - args.around) > timedelta(
                minutes=args.minutes
            ):
                continue
            if args.min_severity and SEVERITY_ORDER.index(record.severity) < SEVERITY_ORDER.index(
                args.min_severity
            ):
                continue
            haystack = " ".join(
                filter(None, [record.message, record.title, record.service, record.host])
            ).lower()
            score = sum(term in haystack for term in terms)
            if score:
                hits.append((score, record))
        hits.sort(key=lambda h: (-h[0], h[1].timestamp))
        rows = [
            {
                "id": r.id,
                "timestamp": r.timestamp.isoformat(),
                "source": r.source,
                "service": r.service,
                "severity": r.severity,
                "host": r.host,
                "message": r.message,
            }
            for _, r in hits[: args.limit]
        ]
        return json.dumps({"total_matches": len(hits), "results": rows}, ensure_ascii=False)

    # --- get_service_status ---

    def get_service_status(self, args: ServiceStatusInput) -> str:
        name = args.service.strip().lower()
        status = self.service_status.get(name)
        if status is None:
            known = ", ".join(sorted(self.service_status))
            return json.dumps({"service": name, "error": f"nieznana usługa; znane: {known}"})
        return json.dumps({"service": name, **status}, ensure_ascii=False)

    # --- create_incident_summary ---

    def create_incident_summary(self, args: IncidentSummaryInput) -> str:
        safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", args.incident_id)
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        path = self.reports_dir / f"{safe_id}.md"
        lines = [
            f"# {args.title}",
            "",
            f"**Incydent:** {args.incident_id}",
            "",
            "## Wpływ",
            args.impact,
            "",
            "## Prawdopodobna przyczyna",
            args.root_cause,
            "",
            "## Oś czasu",
            *[f"- {item}" for item in args.timeline],
            "",
            "## Zalecane działania",
            *[f"{n}. {item}" for n, item in enumerate(args.actions, start=1)],
            "",
        ]
        path.write_text("\n".join(lines), encoding="utf-8")
        return json.dumps({"saved_to": str(path)})


def load_service_status(path: str | Path) -> dict[str, dict[str, Any]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
