"""Classifier evaluation on the labelled case set (eval/cases.jsonl).

Each case has an incident and an expected result. Expected fields are optional:
a missing category or priority means that aspect is not scored for that case
(e.g. a deliberately ambiguous case).

Besides accuracy, the summary includes confidence calibration: does a confidence of 0.9
really mean the answer is right about 90% of the time? The two-stage idea (escalate
low-confidence answers to the agent) only makes sense if it does.
"""

import json
import statistics
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from logtriage.classifier import ClassificationError, ClassificationResult
from logtriage.models import Incident
from logtriage.schemas import Category, Priority

PRIORITY_RANK = {p: n for n, p in enumerate(Priority)}  # P1=0 ... P4=3
CALIBRATION_BINS = (0.0, 0.5, 0.7, 0.85, 1.0)
ESCALATION_THRESHOLDS = (0.5, 0.6, 0.7, 0.8)


class Expected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Category | None = None
    priority: Priority | None = None
    needs_human_review: bool | None = None


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    tags: list[str] = []
    incident: dict[str, Any]
    expected: Expected

    def to_incident(self) -> Incident:
        return Incident(id=self.id, **self.incident)


def load_cases(path: str | Path) -> list[EvalCase]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return [EvalCase.model_validate_json(line) for line in lines if line.strip()]


@dataclass
class CaseOutcome:
    case_id: str
    run: int
    tags: list[str]
    expected: dict[str, Any]
    predicted: dict[str, Any] | None = None
    error: str | None = None
    cost_usd: float = 0.0
    latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    category_ok: bool | None = None
    priority_ok: bool | None = None
    priority_off_by: int | None = None
    review_ok: bool | None = None


def score(
    case: EvalCase, run: int, result: ClassificationResult | None, error: str | None
) -> CaseOutcome:
    outcome = CaseOutcome(
        case.id, run, case.tags, case.expected.model_dump(mode="json", exclude_none=True)
    )
    if result is None:
        outcome.error = error
        # An error counts as a wrong answer for every scored aspect.
        outcome.category_ok = False if case.expected.category else None
        outcome.priority_ok = False if case.expected.priority else None
        outcome.review_ok = False if case.expected.needs_human_review is not None else None
        return outcome

    pred = result.classification
    outcome.predicted = pred.model_dump(mode="json")
    outcome.cost_usd = result.cost_usd or 0.0
    outcome.latency_s = result.latency_s
    outcome.input_tokens = result.input_tokens
    outcome.output_tokens = result.output_tokens
    if case.expected.category:
        outcome.category_ok = pred.category == case.expected.category
    if case.expected.priority:
        outcome.priority_ok = pred.priority == case.expected.priority
        outcome.priority_off_by = abs(
            PRIORITY_RANK[pred.priority] - PRIORITY_RANK[case.expected.priority]
        )
    if case.expected.needs_human_review is not None:
        outcome.review_ok = pred.needs_human_review == case.expected.needs_human_review
    return outcome


def _rate(values: list[bool | None]) -> float | None:
    scored = [v for v in values if v is not None]
    return round(sum(scored) / len(scored), 3) if scored else None


def calibration_points(outcomes: list[dict[str, Any]]) -> list[tuple[float, bool]]:
    """(confidence, correct) pairs from outcome dicts, also from older saved results.

    "Correct" means every scored aspect (category, priority) was right. Review-only cases
    and failed calls have no confidence and are skipped.
    """
    points = []
    for o in outcomes:
        if o.get("error") or not o.get("predicted"):
            continue
        scored = [v for v in (o.get("category_ok"), o.get("priority_ok")) if v is not None]
        if scored:
            points.append((float(o["predicted"]["confidence"]), all(scored)))
    return points


def calibration(points: list[tuple[float, bool]]) -> dict[str, Any]:
    """Accuracy per confidence bin, expected calibration error (ECE) and escalation options."""
    if not points:
        return {}
    bins = []
    ece = 0.0
    edges = CALIBRATION_BINS
    for low, high in zip(edges, edges[1:], strict=False):
        last = high == edges[-1]
        inside = [(c, ok) for c, ok in points if low <= c < high or (last and c == high)]
        if not inside:
            continue
        conf = statistics.mean(c for c, _ in inside)
        acc = sum(ok for _, ok in inside) / len(inside)
        ece += len(inside) / len(points) * abs(acc - conf)
        bins.append(
            {
                "range": f"{low:.2f}-{high:.2f}",
                "n": len(inside),
                "mean_confidence": round(conf, 3),
                "accuracy": round(acc, 3),
            }
        )
    escalation = []
    for threshold in ESCALATION_THRESHOLDS:
        low_conf = [ok for c, ok in points if c < threshold]
        high_conf = [ok for c, ok in points if c >= threshold]
        escalation.append(
            {
                "threshold": threshold,
                "escalated_share": round(len(low_conf) / len(points), 3),
                "accuracy_kept": round(sum(high_conf) / len(high_conf), 3) if high_conf else None,
                "accuracy_escalated": round(sum(low_conf) / len(low_conf), 3) if low_conf else None,
            }
        )
    return {"n": len(points), "ece": round(ece, 3), "bins": bins, "escalation": escalation}


def _predicted(outcome: CaseOutcome) -> dict[str, Any]:
    """The prediction of a successful call (only called for outcomes without an error)."""
    assert outcome.predicted is not None
    return outcome.predicted


def summarize(outcomes: list[CaseOutcome]) -> dict[str, Any]:
    """Metrics for a whole run."""
    ok = [o for o in outcomes if o.error is None]
    latencies = sorted(o.latency_s for o in ok)

    # P1 is the most important class: a missed critical outage is the most expensive mistake.
    p1_expected = [o for o in outcomes if o.expected.get("priority") == "P1"]
    p1_predicted = [o for o in ok if _predicted(o)["priority"] == "P1"]
    p1_hits = [o for o in p1_expected if o.predicted and o.predicted["priority"] == "P1"]

    by_case: dict[str, set[tuple[str, str]]] = {}
    for o in ok:
        pred = _predicted(o)
        by_case.setdefault(o.case_id, set()).add((pred["category"], pred["priority"]))
    runs_per_case = Counter(o.case_id for o in outcomes)
    repeated = [cid for cid, n in runs_per_case.items() if n > 1]

    tags = sorted({t for o in outcomes for t in o.tags})
    per_tag = {}
    for tag in tags:
        tagged = [o for o in outcomes if tag in o.tags]
        per_tag[tag] = {
            "n": len(tagged),
            "category_acc": _rate([o.category_ok for o in tagged]),
            "priority_acc": _rate([o.priority_ok for o in tagged]),
        }

    confusion = Counter(
        (o.expected["category"], _predicted(o)["category"])
        for o in ok
        if o.expected.get("category") and not o.category_ok
    )

    return {
        "runs": len(outcomes),
        "errors": len(outcomes) - len(ok),
        "category_acc": _rate([o.category_ok for o in outcomes]),
        "priority_acc": _rate([o.priority_ok for o in outcomes]),
        "priority_within_1": _rate(
            [
                None
                if o.priority_ok is None
                else (o.priority_off_by is not None and o.priority_off_by <= 1)
                for o in outcomes
            ]
        ),
        "both_acc": _rate(
            [
                o.category_ok and o.priority_ok
                if o.category_ok is not None and o.priority_ok is not None
                else None
                for o in outcomes
            ]
        ),
        "review_acc": _rate([o.review_ok for o in outcomes]),
        "p1_recall": round(len(p1_hits) / len(p1_expected), 3) if p1_expected else None,
        "p1_precision": (
            round(
                sum(1 for o in p1_predicted if o.expected.get("priority") == "P1")
                / len(p1_predicted),
                3,
            )
            if p1_predicted
            else None
        ),
        "consistency": (
            round(sum(len(by_case.get(c, ())) == 1 for c in repeated) / len(repeated), 3)
            if repeated
            else None
        ),
        "cost_total_usd": round(sum(o.cost_usd for o in outcomes), 4),
        "cost_per_case_usd": round(statistics.mean(o.cost_usd for o in ok), 5) if ok else None,
        "latency_avg_s": round(statistics.mean(latencies), 2) if latencies else None,
        "latency_p95_s": latencies[int(0.95 * (len(latencies) - 1))] if latencies else None,
        "per_tag": per_tag,
        "category_confusions": [
            {"expected": e, "predicted": p, "count": n} for (e, p), n in confusion.most_common()
        ],
        "calibration": calibration(calibration_points([asdict(o) for o in outcomes])),
    }


@dataclass
class EvalRun:
    config: dict[str, Any]
    summary: dict[str, Any]
    outcomes: list[CaseOutcome] = field(default_factory=list)

    def save(self, directory: str | Path) -> Path:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        cfg = self.config
        name = f"{stamp}-{cfg['model']}-{cfg['prompt_version']}-{cfg['effort']}"
        path = directory / f"{name}.json"
        data = {
            "config": self.config,
            "summary": self.summary,
            "outcomes": [asdict(o) for o in self.outcomes],
        }
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return path


def run_eval(
    cases: list[EvalCase],
    classify: Callable[[Incident], ClassificationResult],
    config: dict[str, Any],
    repeats: int = 1,
    workers: int = 4,
    on_progress: Callable[[CaseOutcome], None] | None = None,
) -> EvalRun:
    jobs = [(case, run) for run in range(1, repeats + 1) for case in cases]

    def work(job: tuple[EvalCase, int]) -> CaseOutcome:
        case, run = job
        try:
            outcome = score(case, run, classify(case.to_incident()), None)
        except ClassificationError as exc:
            outcome = score(case, run, None, str(exc))
        if on_progress:
            on_progress(outcome)
        return outcome

    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(pool.map(work, jobs))
    return EvalRun(config=config, summary=summarize(outcomes), outcomes=outcomes)
