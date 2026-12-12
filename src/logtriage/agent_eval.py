"""Ewaluacja agenta: czy narzędzia (logi, status usług) poprawiają wynik względem
samej klasyfikacji treści zgłoszenia.

Zbiór eval/agent/ to 12 scenariuszy, w których zgłoszenie od człowieka jest niepełne
albo mylące, a przyczyna jest w logach. Dla każdego przypadku sprawdzamy:
- kategorię i priorytet (jak w ewaluacji klasyfikatora),
- czy agent wskazał jako dowód przynajmniej jeden kluczowy wpis logu (key_evidence),
- czy nie powołał się na nieistniejące rekordy (halucynacje dowodów),
- liczbę kroków, koszt i czas.
Ten sam zestaw da się puścić przez zwykły klasyfikator (baseline), żeby porównać.
"""

import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from logtriage.classifier import ClassificationError
from logtriage.evaluation import PRIORITY_RANK
from logtriage.models import Incident
from logtriage.schemas import Category, Priority


class AgentCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str  # id zgłoszenia w eval/agent/tickets.csv
    expected: dict[str, Category | Priority]
    key_evidence: list[str]
    note: str = ""


def load_agent_cases(path: str | Path) -> list[AgentCase]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [AgentCase.model_validate_json(line) for line in lines if line.strip()]


@dataclass
class AgentOutcome:
    case_id: str
    mode: str  # "agent" albo "classify"
    expected: dict[str, str]
    predicted: dict[str, Any] | None = None
    error: str | None = None
    category_ok: bool = False
    priority_ok: bool = False
    priority_off_by: int | None = None
    evidence_ids: list[str] = field(default_factory=list)
    evidence_hit: bool | None = None  # None dla trybu classify (brak dowodów)
    unknown_evidence: list[str] = field(default_factory=list)
    steps: int = 1
    tool_calls: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0


def score_agent_case(case: AgentCase, mode: str, result: Any, error: str | None) -> AgentOutcome:
    """result to AgentResult (tryb agent) albo ClassificationResult (tryb classify)."""
    expected = {k: str(v) for k, v in case.expected.items()}
    outcome = AgentOutcome(case.id, mode, expected)
    if result is None:
        outcome.error = error
        outcome.evidence_hit = False if mode == "agent" else None
        return outcome

    pred = result.report if mode == "agent" else result.classification
    outcome.predicted = {
        "category": str(pred.category),
        "priority": str(pred.priority),
        "confidence": pred.confidence,
        "needs_human_review": pred.needs_human_review,
    }
    outcome.category_ok = outcome.predicted["category"] == expected.get("category")
    outcome.priority_ok = outcome.predicted["priority"] == expected.get("priority")
    if "priority" in expected:
        outcome.priority_off_by = abs(
            PRIORITY_RANK[Priority(outcome.predicted["priority"])]
            - PRIORITY_RANK[Priority(expected["priority"])]
        )
    outcome.cost_usd = result.cost_usd or 0.0
    outcome.latency_s = result.latency_s
    if mode == "agent":
        outcome.evidence_ids = list(pred.evidence_ids)
        outcome.evidence_hit = any(e in pred.evidence_ids for e in case.key_evidence)
        outcome.unknown_evidence = list(result.unknown_evidence)
        outcome.steps = len(result.steps)
        outcome.tool_calls = sum(len(s.tool_calls) for s in result.steps)
    return outcome


def summarize_agent(outcomes: list[AgentOutcome]) -> dict[str, Any]:
    ok = [o for o in outcomes if o.error is None]
    n = len(outcomes)

    def rate(values: list[bool]) -> float | None:
        return round(sum(values) / len(values), 3) if values else None

    p1 = [o for o in outcomes if o.expected.get("priority") == "P1"]
    evidence = [o.evidence_hit for o in outcomes if o.evidence_hit is not None]
    return {
        "cases": n,
        "errors": n - len(ok),
        "category_acc": rate([o.category_ok for o in outcomes]),
        "priority_acc": rate([o.priority_ok for o in outcomes]),
        "both_acc": rate([o.category_ok and o.priority_ok for o in outcomes]),
        "priority_within_1": rate(
            [o.priority_off_by is not None and o.priority_off_by <= 1 for o in outcomes]
        ),
        "p1_recall": rate([o.priority_ok for o in p1]),
        "evidence_hit_rate": rate(evidence),
        "hallucinated_evidence": sum(len(o.unknown_evidence) for o in outcomes),
        "avg_steps": round(statistics.mean(o.steps for o in ok), 2) if ok else None,
        "avg_tool_calls": round(statistics.mean(o.tool_calls for o in ok), 2) if ok else None,
        "cost_total_usd": round(sum(o.cost_usd for o in outcomes), 4),
        "cost_per_case_usd": round(statistics.mean(o.cost_usd for o in ok), 5) if ok else None,
        "latency_avg_s": round(statistics.mean(o.latency_s for o in ok), 2) if ok else None,
    }


def run_agent_eval(
    cases: list[AgentCase],
    incidents: dict[str, Incident],
    mode: str,
    run_one: Callable[[Incident], Any],
    on_progress: Callable[[AgentOutcome], None] | None = None,
) -> list[AgentOutcome]:
    """Uruchamia przypadki po kolei (agent i tak robi kilka wywołań na przypadek)."""
    outcomes = []
    for case in cases:
        incident = incidents.get(case.id)
        if incident is None:
            raise ValueError(f"brak zgłoszenia {case.id} w danych ewaluacji agenta")
        try:
            outcome = score_agent_case(case, mode, run_one(incident), None)
        except ClassificationError as exc:  # AgentError dziedziczy po ClassificationError
            outcome = score_agent_case(case, mode, None, str(exc))
        outcomes.append(outcome)
        if on_progress:
            on_progress(outcome)
    return outcomes
