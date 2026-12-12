"""Pętla agenta: Claude wywołuje narzędzia, my je wykonujemy, aż model zwróci raport.

Ręczna pętla (zamiast gotowego Tool Runnera z SDK), bo chcemy kontrolować:
limit kroków, logowanie każdego kroku do pliku, koszt i weryfikację dowodów.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic
from anthropic import transform_schema
from pydantic import ValidationError

from logtriage.classifier import TRANSIENT_ERRORS, ClassificationError
from logtriage.config import Settings, get_settings
from logtriage.models import Incident
from logtriage.pricing import cost_usd
from logtriage.prompts import AGENT_PROMPTS, build_user_message
from logtriage.schemas import TriageReport
from logtriage.tools import ToolBox

log = logging.getLogger(__name__)

REPORT_SCHEMA = transform_schema(TriageReport)
DEFAULT_MAX_STEPS = 8


def _short(data: dict[str, Any], limit: int = 110) -> str:
    """Argumenty narzędzia do logu: pełne są w runs/*.json, tu tylko początek."""
    text = json.dumps(data, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


class AgentError(ClassificationError):
    """Agent nie doszedł do poprawnego raportu."""


@dataclass
class Step:
    """Jeden krok pętli: jedno wywołanie API i narzędzia, które model w nim zlecił."""

    number: int
    stop_reason: str
    input_tokens: int
    output_tokens: int
    tool_calls: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class AgentResult:
    incident_id: str
    report: TriageReport
    steps: list[Step]
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    latency_s: float
    unknown_evidence: list[str]  # id podane przez model, których nie ma w danych (halucynacje)
    trace_path: Path | None


class TriageAgent:
    def __init__(
        self,
        toolbox: ToolBox,
        settings: Settings | None = None,
        client: anthropic.Anthropic | None = None,
        max_steps: int = DEFAULT_MAX_STEPS,
        runs_dir: Path | None = Path("runs"),
    ) -> None:
        self.toolbox = toolbox
        self.settings = settings or get_settings()
        if self.settings.prompt_version not in AGENT_PROMPTS:
            raise ValueError(f"nieznana wersja promptu: {self.settings.prompt_version}")
        self.system_prompt = AGENT_PROMPTS[self.settings.prompt_version]
        self.client = client or anthropic.Anthropic(max_retries=self.settings.max_retries)
        self.max_steps = max_steps
        self.runs_dir = runs_dir

    def run(self, incident: Incident) -> AgentResult:
        started = time.perf_counter()
        messages: list[dict[str, Any]] = [{"role": "user", "content": build_user_message(incident)}]
        tools = self.toolbox.definitions()
        steps: list[Step] = []

        for number in range(1, self.max_steps + 1):
            try:
                response = self.client.messages.create(
                    model=self.settings.agent_model,
                    max_tokens=self.settings.max_tokens,
                    system=self.system_prompt,
                    tools=tools,
                    messages=messages,
                    output_config={
                        "effort": self.settings.effort,
                        "format": {"type": "json_schema", "schema": REPORT_SCHEMA},
                    },
                )
            except TRANSIENT_ERRORS as exc:
                self._save_trace(incident, steps, error=str(exc))
                raise AgentError(f"{incident.id}: API niedostępne ({type(exc).__name__})") from exc

            step = Step(
                number,
                response.stop_reason,
                response.usage.input_tokens,
                response.usage.output_tokens,
            )
            steps.append(step)
            # Odpowiedź modelu dodajemy w całości (z blokami myślenia), bez zmian.
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "tool_use":
                results = []
                for block in response.content:
                    if block.type != "tool_use":
                        continue
                    output, is_error = self.toolbox.execute(block.name, block.input)
                    step.tool_calls.append(
                        {
                            "tool": block.name,
                            "input": block.input,
                            "is_error": is_error,
                            "output_chars": len(output),
                        }
                    )
                    log.info(
                        "krok %d: %s(%s)%s",
                        number,
                        block.name,
                        _short(block.input),
                        " -> BŁĄD" if is_error else "",
                    )
                    results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": output,
                            "is_error": is_error,
                        }
                    )
                # Wszystkie wyniki w jednej wiadomości (obsługa równoległych wywołań).
                messages.append({"role": "user", "content": results})
                continue

            if response.stop_reason == "end_turn":
                report = self._parse_report(response, incident, steps)
                return self._finish(incident, report, steps, response.model, started)

            self._save_trace(incident, steps, error=f"stop_reason={response.stop_reason}")
            raise AgentError(f"{incident.id}: nieoczekiwany stop_reason={response.stop_reason}")

        self._save_trace(incident, steps, error="limit kroków")
        raise AgentError(f"{incident.id}: przekroczono limit {self.max_steps} kroków")

    def _parse_report(self, response: Any, incident: Incident, steps: list[Step]) -> TriageReport:
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            return TriageReport.model_validate_json(text)
        except ValidationError as exc:
            self._save_trace(incident, steps, error=f"walidacja raportu: {exc.error_count()}")
            raise AgentError(f"{incident.id}: raport niezgodny ze schematem") from exc

    def _finish(
        self,
        incident: Incident,
        report: TriageReport,
        steps: list[Step],
        model: str,
        started: float,
    ) -> AgentResult:
        input_tokens = sum(s.input_tokens for s in steps)
        output_tokens = sum(s.output_tokens for s in steps)
        unknown = [e for e in report.evidence_ids if e not in self.toolbox.known_ids]
        if unknown:
            log.warning("%s: model podał nieistniejące dowody: %s", incident.id, unknown)
        result = AgentResult(
            incident_id=incident.id,
            report=report,
            steps=steps,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd(model, input_tokens, output_tokens),
            latency_s=round(time.perf_counter() - started, 2),
            unknown_evidence=unknown,
            trace_path=None,
        )
        result.trace_path = self._save_trace(incident, steps, report=report)
        return result

    def _save_trace(
        self,
        incident: Incident,
        steps: list[Step],
        report: TriageReport | None = None,
        error: str | None = None,
    ) -> Path | None:
        """Zapisuje przebieg (kroki, narzędzia, tokeny, wynik) jako JSON do katalogu runs/."""
        if self.runs_dir is None:
            return None
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        path = self.runs_dir / f"{incident.id}-{stamp}.json"
        trace = {
            "incident_id": incident.id,
            "model": self.settings.agent_model,
            "effort": self.settings.effort,
            "prompt_version": self.settings.prompt_version,
            "steps": [s.__dict__ for s in steps],
            "report": report.model_dump(mode="json") if report else None,
            "error": error,
        }
        path.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
        return path
