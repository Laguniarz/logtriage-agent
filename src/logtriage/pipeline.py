"""Two-stage triage: cheap classification for every incident, the agent only where it pays off.

Stage 1 classifies every incident with one call (Haiku by default, ~$0.0004).
Stage 2 sends an incident to the tool-using agent (Opus by default, ~$0.09) when the
escalation policy says so: low confidence, a review flag, or a high priority.

The policy is measured, not guessed: simulate_escalation() replays saved classification
results and shows, for a given policy, what share of tickets would reach the agent, how
accurate the rest stays and how many real P1s would never be looked at by the agent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from logtriage.agent import AgentResult
from logtriage.classifier import ClassificationError, ClassificationResult
from logtriage.models import Incident
from logtriage.schemas import Classification, Priority, TriageReport


@dataclass(frozen=True)
class EscalationPolicy:
    """When a classification is not good enough on its own."""

    min_confidence: float = 0.7
    priorities: tuple[Priority, ...] = (Priority.P1,)
    on_review_flag: bool = True

    def __post_init__(self) -> None:
        if not 0.0 <= self.min_confidence <= 1.0:
            raise ValueError("min_confidence must be between 0 and 1")

    def reason(self, c: Classification) -> str | None:
        """Why the incident should go to the agent, or None if the classification stands."""
        if c.priority in self.priorities:
            return f"priority {c.priority}"
        if c.confidence < self.min_confidence:
            return f"confidence {c.confidence:.2f}"
        if self.on_review_flag and c.needs_human_review:
            return "review flag"
        return None

    def reason_for(self, predicted: dict[str, Any]) -> str | None:
        """The same rule applied to a saved prediction (a dict from eval/results)."""
        return self.reason(Classification.model_validate({**_FILLER, **predicted}))


# Fields a saved prediction does not keep but Classification requires.
_FILLER = {"probable_cause": "-", "suggested_actions": []}


@dataclass
class PipelineResult:
    incident_id: str
    classification: ClassificationResult
    escalation: str | None = None  # why the agent was called
    agent: AgentResult | None = None
    agent_error: str | None = None  # the agent failed, the classification stands

    @property
    def final(self) -> Classification | TriageReport:
        return self.agent.report if self.agent else self.classification.classification

    @property
    def stage(self) -> str:
        return "agent" if self.agent else "classify"

    @property
    def cost_usd(self) -> float:
        cost = self.classification.cost_usd or 0.0
        if self.agent:
            cost += self.agent.cost_usd or 0.0
        return cost


class Pipeline:
    def __init__(
        self,
        classify: Callable[[Incident], ClassificationResult],
        investigate: Callable[[Incident], AgentResult],
        policy: EscalationPolicy | None = None,
    ) -> None:
        self.classify = classify
        self.investigate = investigate
        self.policy = policy or EscalationPolicy()

    def run(self, incident: Incident) -> PipelineResult:
        """Raises ClassificationError only when stage 1 fails. An agent failure is reported
        in the result and the stage 1 answer is kept, so one bad agent run loses nothing."""
        first = self.classify(incident)
        result = PipelineResult(incident.id, first, self.policy.reason(first.classification))
        if result.escalation is None:
            return result
        try:
            result.agent = self.investigate(incident)
        except ClassificationError as exc:  # AgentError is a ClassificationError
            result.agent_error = str(exc)
        return result


def simulate_escalation(
    outcomes: list[dict[str, Any]], policy: EscalationPolicy, agent_cost_usd: float
) -> dict[str, Any]:
    """Replays saved classification outcomes (eval/results/*.json) under a policy.

    No API calls. "Kept" are the tickets the classification answers alone; their accuracy
    is what users get without the agent. p1_not_escalated counts real P1 incidents that the
    agent would never see, which is the number that matters most on call.
    """
    scored = [o for o in outcomes if o.get("predicted") and not o.get("error")]
    if not scored:
        return {}
    escalated = [o for o in scored if policy.reason_for(o["predicted"])]
    kept = [o for o in scored if not policy.reason_for(o["predicted"])]

    def correct(o: dict[str, Any]) -> bool:
        return all(v for v in (o.get("category_ok"), o.get("priority_ok")) if v is not None)

    classify_cost = sum(o.get("cost_usd") or 0.0 for o in scored) / len(scored)
    share = len(escalated) / len(scored)
    return {
        "n": len(scored),
        "escalated_share": round(share, 3),
        "kept_accuracy": round(sum(map(correct, kept)) / len(kept), 3) if kept else None,
        "p1_not_escalated": sum(1 for o in kept if o["expected"].get("priority") == "P1"),
        "cost_per_ticket_usd": round(classify_cost + share * agent_cost_usd, 4),
    }


def simulate_cascade(
    classify_outcomes: list[dict[str, Any]],
    agent_outcomes: list[dict[str, Any]],
    policy: EscalationPolicy,
) -> dict[str, Any]:
    """Combines saved classification and agent outcomes for the same cases and runs.

    For every (case, run) the classification answer is kept unless the policy escalates it,
    in which case the agent's answer for that case and run is used and both costs count.
    """
    agent = {(o["case_id"], o["run"]): o for o in agent_outcomes}
    rows = []
    for first in classify_outcomes:
        if not first.get("predicted"):
            continue
        second = agent.get((first["case_id"], first["run"]))
        escalate = bool(policy.reason_for(first["predicted"])) and second is not None
        final = second if escalate and second and not second.get("error") else first
        cost = (first.get("cost_usd") or 0.0) + ((second or {}).get("cost_usd") or 0.0) * escalate
        rows.append((first["expected"], final, escalate, cost))
    if not rows:
        return {}
    p1 = [final for expected, final, _, _ in rows if expected.get("priority") == "P1"]
    return {
        "n": len(rows),
        "escalated_share": round(sum(r[2] for r in rows) / len(rows), 3),
        "category_acc": round(sum(bool(r[1].get("category_ok")) for r in rows) / len(rows), 3),
        "both_acc": round(
            sum(bool(r[1].get("category_ok") and r[1].get("priority_ok")) for r in rows)
            / len(rows),
            3,
        ),
        "p1_recall": round(sum(bool(f.get("priority_ok")) for f in p1) / len(p1), 3)
        if p1
        else None,
        "cost_per_ticket_usd": round(sum(r[3] for r in rows) / len(rows), 4),
    }
