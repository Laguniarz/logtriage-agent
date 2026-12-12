"""Agent evaluation: do the tools (log search, service status) improve the result
compared with classifying the ticket text alone?

eval/agent/ holds 12 scenarios where the human ticket is incomplete or misleading and the
root cause is in the logs. Every scenario can be run in two modes, each with any model:
- "agent": the tool-using agent,
- "classify": a single classification call that sees only the ticket.
Running both modes on the same model separates the effect of the tools from the effect of
a stronger model. Repeats show how stable the results are.

Per case we score category and priority, whether the agent cited at least one key log
entry (key_evidence), whether it cited records that do not exist, steps, cost and time.

eval/agent-hard/ adds scenarios that are not the agent's best case: the cause is not in the
logs at all (the right answer is to ask a human, not to invent a cause), or it is buried in
unrelated errors. There we also score the review flag and citations of red herrings
(distractors): records that look suspicious but have nothing to do with the incident.
"""

import statistics
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from logtriage.classifier import ClassificationError
from logtriage.evaluation import PRIORITY_RANK
from logtriage.models import Incident
from logtriage.schemas import Category, Priority

MODES = ("agent", "classify")


class AgentExpected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Category | None = None
    priority: Priority | None = None
    needs_human_review: bool | None = None


class AgentCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str  # ticket id in the scenario's tickets.csv
    expected: AgentExpected
    key_evidence: list[str] = []  # empty: the cause is not in the logs
    # For real logs with hundreds of relevant lines: every record whose message contains
    # this text counts as key evidence (resolved against the loaded data).
    key_evidence_contains: str | None = None
    distractors: list[str] = []  # red herrings that must not be cited as evidence
    note: str = ""


def resolve_evidence(case: AgentCase, incidents: dict[str, Incident]) -> AgentCase:
    """Expands key_evidence_contains into record ids."""
    if not case.key_evidence_contains:
        return case
    text = case.key_evidence_contains
    found = [i.id for i in incidents.values() if i.source == "log" and text in i.message]
    if not found:
        raise ValueError(f"{case.id}: no record contains {text!r}")
    return case.model_copy(update={"key_evidence": [*case.key_evidence, *found]})


def load_agent_cases(path: str | Path) -> list[AgentCase]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [AgentCase.model_validate_json(line) for line in lines if line.strip()]


@dataclass
class AgentOutcome:
    case_id: str
    mode: str  # "agent" or "classify"
    model: str
    run: int
    expected: dict[str, Any]
    predicted: dict[str, Any] | None = None
    error: str | None = None
    category_ok: bool | None = None  # None: not scored for this case
    priority_ok: bool | None = None
    review_ok: bool | None = None
    priority_off_by: int | None = None
    evidence_ids: list[str] = field(default_factory=list)
    evidence_hit: bool | None = None  # None in classify mode or when there is no key evidence
    unknown_evidence: list[str] = field(default_factory=list)
    distractors_cited: list[str] = field(default_factory=list)
    steps: int = 1
    tool_calls: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0


def score_agent_case(
    case: AgentCase, mode: str, model: str, run: int, result: Any, error: str | None
) -> AgentOutcome:
    """result is an AgentResult (agent mode) or a ClassificationResult (classify mode)."""
    expected = case.expected.model_dump(mode="json", exclude_none=True)
    outcome = AgentOutcome(case.id, mode, model, run, expected)
    scored_evidence = mode == "agent" and bool(case.key_evidence)
    if result is None:
        outcome.error = error
        # a failed call counts as wrong for everything that is scored
        outcome.category_ok = False if "category" in expected else None
        outcome.priority_ok = False if "priority" in expected else None
        outcome.review_ok = False if "needs_human_review" in expected else None
        outcome.evidence_hit = False if scored_evidence else None
        return outcome

    pred = result.report if mode == "agent" else result.classification
    outcome.predicted = {
        "category": str(pred.category),
        "priority": str(pred.priority),
        "confidence": pred.confidence,
        "needs_human_review": pred.needs_human_review,
    }
    if "category" in expected:
        outcome.category_ok = outcome.predicted["category"] == expected["category"]
    if "priority" in expected:
        outcome.priority_ok = outcome.predicted["priority"] == expected["priority"]
    if "needs_human_review" in expected:
        outcome.review_ok = pred.needs_human_review == expected["needs_human_review"]
    if "priority" in expected:
        outcome.priority_off_by = abs(
            PRIORITY_RANK[Priority(outcome.predicted["priority"])]
            - PRIORITY_RANK[Priority(expected["priority"])]
        )
    outcome.cost_usd = result.cost_usd or 0.0
    outcome.latency_s = result.latency_s
    if mode == "agent":
        outcome.evidence_ids = list(pred.evidence_ids)
        if scored_evidence:
            outcome.evidence_hit = any(e in pred.evidence_ids for e in case.key_evidence)
        outcome.unknown_evidence = list(result.unknown_evidence)
        outcome.distractors_cited = [e for e in pred.evidence_ids if e in case.distractors]
        outcome.steps = len(result.steps)
        outcome.tool_calls = sum(len(s.tool_calls) for s in result.steps)
    return outcome


def _rate(values: list[bool | None]) -> float | None:
    scored = [v for v in values if v is not None]
    return round(sum(scored) / len(scored), 3) if scored else None


def _all_ok(o: AgentOutcome) -> bool | None:
    """Every scored field right; None when the case scores neither category nor priority."""
    scored = [v for v in (o.category_ok, o.priority_ok) if v is not None]
    return all(scored) if scored else None


def _rates(outcomes: list[AgentOutcome]) -> dict[str, float | None]:
    p1 = [o for o in outcomes if o.expected.get("priority") == "P1"]
    return {
        "category_acc": _rate([o.category_ok for o in outcomes]),
        "priority_acc": _rate([o.priority_ok for o in outcomes]),
        "both_acc": _rate([_all_ok(o) for o in outcomes]),
        "p1_recall": _rate([o.priority_ok for o in p1]),
        "review_acc": _rate([o.review_ok for o in outcomes]),
    }


def summarize_agent(outcomes: list[AgentOutcome]) -> dict[str, Any]:
    """Pooled metrics over all runs, plus the min-max spread between runs."""
    ok = [o for o in outcomes if o.error is None]
    runs = sorted({o.run for o in outcomes})
    per_run = [_rates([o for o in outcomes if o.run == r]) for r in runs]

    by_case: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for o in ok:
        assert o.predicted is not None
        by_case[o.case_id].add((o.predicted["category"], o.predicted["priority"]))
    evidence = [o.evidence_hit for o in outcomes if o.evidence_hit is not None]

    summary: dict[str, Any] = {
        "cases": len({o.case_id for o in outcomes}),
        "runs": len(runs),
        "calls": len(outcomes),
        "errors": len(outcomes) - len(ok),
        **_rates(outcomes),
        "priority_within_1": _rate(
            [o.priority_off_by is not None and o.priority_off_by <= 1 for o in outcomes]
        ),
        "evidence_hit_rate": _rate([bool(e) for e in evidence]),
        "hallucinated_evidence": sum(len(o.unknown_evidence) for o in outcomes),
        "distractor_evidence": sum(len(o.distractors_cited) for o in outcomes),
        "consistency": _rate([len(v) == 1 for v in by_case.values()]) if len(runs) > 1 else None,
        "avg_steps": round(statistics.mean(o.steps for o in ok), 2) if ok else None,
        "avg_tool_calls": round(statistics.mean(o.tool_calls for o in ok), 2) if ok else None,
        "cost_total_usd": round(sum(o.cost_usd for o in outcomes), 4),
        "cost_per_case_usd": round(statistics.mean(o.cost_usd for o in ok), 5) if ok else None,
        "latency_avg_s": round(statistics.mean(o.latency_s for o in ok), 2) if ok else None,
    }
    if len(runs) > 1:
        summary["spread"] = {
            key: [min(v for v in vals if v is not None), max(v for v in vals if v is not None)]
            for key in per_run[0]
            if (vals := [r[key] for r in per_run]) and any(v is not None for v in vals)
        }
    return summary


def run_agent_eval(
    cases: list[AgentCase],
    incidents: dict[str, Incident],
    mode: str,
    model: str,
    run_one: Callable[[Incident], Any],
    repeats: int = 1,
    workers: int = 1,
    on_progress: Callable[[AgentOutcome], None] | None = None,
) -> list[AgentOutcome]:
    """Runs every case `repeats` times. Results keep the case order within each run."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    missing = [c.id for c in cases if c.id not in incidents]
    if missing:
        raise ValueError(f"tickets missing from the agent eval data: {missing}")
    cases = [resolve_evidence(c, incidents) for c in cases]
    jobs = [(case, run) for run in range(1, repeats + 1) for case in cases]

    def work(job: tuple[AgentCase, int]) -> AgentOutcome:
        case, run = job
        try:
            outcome = score_agent_case(case, mode, model, run, run_one(incidents[case.id]), None)
        except ClassificationError as exc:  # AgentError is a ClassificationError
            outcome = score_agent_case(case, mode, model, run, None, str(exc))
        if on_progress:
            on_progress(outcome)
        return outcome

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(work, jobs))
