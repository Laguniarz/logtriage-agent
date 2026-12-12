"""Two-stage pipeline: escalation policy, fallbacks and the offline simulations."""

import json
from pathlib import Path

import pytest

from logtriage.agent import AgentError
from logtriage.classifier import ClassificationError, ClassificationResult
from logtriage.pipeline import (
    EscalationPolicy,
    Pipeline,
    simulate_cascade,
    simulate_escalation,
)
from logtriage.schemas import Classification, Priority

from .conftest import VALID

RESULTS = Path(__file__).resolve().parents[1] / "eval" / "results"


def classification(**overrides):
    return Classification.model_validate({**VALID, **overrides})


def classified(incident_id="x", **overrides):
    return ClassificationResult(
        incident_id, classification(**overrides), "m", 10, 10, 0.001, 0.1, 1
    )


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"priority": "P1", "confidence": 0.95}, "priority P1"),
        ({"priority": "P3", "confidence": 0.5}, "confidence 0.50"),
        ({"priority": "P3", "confidence": 0.9, "needs_human_review": True}, "review flag"),
        ({"priority": "P2", "confidence": 0.9, "needs_human_review": False}, None),
    ],
)
def test_policy_reasons(overrides, reason):
    assert EscalationPolicy().reason(classification(**overrides)) == reason


def test_policy_is_configurable():
    policy = EscalationPolicy(min_confidence=0.0, priorities=(), on_review_flag=False)
    assert policy.reason(classification(priority="P1", confidence=0.1)) is None
    with pytest.raises(ValueError, match="between 0 and 1"):
        EscalationPolicy(min_confidence=1.5)


def test_pipeline_keeps_confident_classification(incident):
    calls = []
    pipeline = Pipeline(
        lambda i: classified(i.id, priority="P3", confidence=0.9, needs_human_review=False),
        calls.append,
    )
    result = pipeline.run(incident)
    assert result.stage == "classify" and result.escalation is None
    assert calls == [] and result.cost_usd == pytest.approx(0.001)
    assert result.final.priority == Priority.P3


def test_pipeline_escalates_and_agent_answer_wins(incident):
    from types import SimpleNamespace

    report = SimpleNamespace(priority=Priority.P1, category="database")
    agent_result = SimpleNamespace(report=report, cost_usd=0.09)
    pipeline = Pipeline(lambda i: classified(i.id, priority="P1"), lambda i: agent_result)
    result = pipeline.run(incident)
    assert result.stage == "agent" and result.escalation == "priority P1"
    assert result.final is report
    assert result.cost_usd == pytest.approx(0.091)


def test_agent_failure_keeps_stage_one(incident):
    def broken(_):
        raise AgentError("exceeded the limit of 8 steps")

    result = Pipeline(lambda i: classified(i.id, confidence=0.3), broken).run(incident)
    assert result.stage == "classify" and result.agent_error
    assert result.final.confidence == 0.3


def test_stage_one_failure_is_raised(incident):
    def refuse(_):
        raise ClassificationError("refused")

    with pytest.raises(ClassificationError):
        Pipeline(refuse, lambda i: None).run(incident)


def outcome(case, run, priority, conf, ok=True, expected_priority="P3", cost=0.001, review=False):
    return {
        "case_id": case,
        "run": run,
        "expected": {"category": "database", "priority": expected_priority},
        "predicted": {
            "category": "database",
            "priority": priority,
            "confidence": conf,
            "needs_human_review": review,
        },
        "category_ok": ok,
        "priority_ok": ok,
        "cost_usd": cost,
    }


def test_simulate_escalation():
    outcomes = [
        outcome("A", 1, "P1", 0.9, expected_priority="P1"),  # escalated by priority
        outcome("B", 1, "P3", 0.5, ok=False),  # escalated by confidence
        outcome("C", 1, "P3", 0.9),  # kept, right
        outcome("D", 1, "P2", 0.9, ok=False, expected_priority="P1"),  # kept, a missed P1
        {"case_id": "E", "run": 1, "error": "boom", "predicted": None},
    ]
    sim = simulate_escalation(outcomes, EscalationPolicy(), agent_cost_usd=0.1)
    assert sim["n"] == 4 and sim["escalated_share"] == 0.5
    assert sim["kept_accuracy"] == 0.5
    assert sim["p1_not_escalated"] == 1
    assert sim["cost_per_ticket_usd"] == pytest.approx(0.001 + 0.5 * 0.1, abs=1e-4)
    assert simulate_escalation([], EscalationPolicy(), 0.1) == {}


def test_simulate_cascade_uses_agent_only_when_escalated():
    first = [
        outcome("A", 1, "P3", 0.4, ok=False),  # low confidence -> agent (right)
        outcome("B", 1, "P3", 0.9),  # kept
        outcome("C", 1, "P2", 0.3, ok=False, expected_priority="P1"),  # agent failed -> kept
    ]
    agent = [
        dict(outcome("A", 1, "P3", 0.9), cost_usd=0.1),
        dict(outcome("B", 1, "P3", 0.9, ok=False), cost_usd=0.1),  # never used
        {"case_id": "C", "run": 1, "error": "limit", "cost_usd": 0.0, "expected": {}},
    ]
    sim = simulate_cascade(first, agent, EscalationPolicy())
    assert sim["n"] == 3 and sim["escalated_share"] == pytest.approx(0.667, abs=1e-3)
    assert sim["both_acc"] == pytest.approx(0.667, abs=1e-3)
    assert sim["p1_recall"] == 0.0
    assert sim["cost_per_ticket_usd"] == pytest.approx((0.003 + 0.1) / 3, abs=1e-4)
    assert simulate_cascade([], agent, EscalationPolicy()) == {}


def test_default_policy_on_saved_results():
    """The default policy is the one that let no real P1 slip past the agent in the saved runs."""
    classify = sorted(RESULTS.glob("*-claude-haiku-5-5-v2-low.json"))[-1]
    outcomes = json.loads(classify.read_text(encoding="utf-8"))["outcomes"]
    sim = simulate_escalation(outcomes, EscalationPolicy(), agent_cost_usd=0.088)
    assert sim["p1_not_escalated"] == 0
    assert sim["escalated_share"] < 0.5
