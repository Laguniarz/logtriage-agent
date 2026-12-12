"""Evaluation: loading the case set, metrics, a run on a fake classifier, calibration."""

import json
from pathlib import Path

import pytest

from logtriage.classifier import ClassificationError, ClassificationResult
from logtriage.evaluation import (
    EvalCase,
    calibration,
    calibration_points,
    load_cases,
    run_eval,
)
from logtriage.schemas import Classification

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases.jsonl"


def test_cases_file_is_valid():
    cases = load_cases(CASES)
    assert len(cases) >= 30
    assert len({c.id for c in cases}) == len(cases)  # unique ids
    for case in cases:
        case.to_incident()  # every incident passes Incident validation


def result_for(category, priority, review=False, cost=0.01, confidence=0.8):
    cls = Classification(
        category=category,
        priority=priority,
        probable_cause="x",
        confidence=confidence,
        suggested_actions=["a"],
        needs_human_review=review,
    )
    return ClassificationResult("id", cls, "claude-opus-5-5", 100, 10, cost, 1.0, 1)


def make_case(cid, category, priority, tags=("clear",)):
    return EvalCase.model_validate(
        {
            "id": cid,
            "tags": list(tags),
            "incident": {
                "source": "log",
                "timestamp": "2026-12-10T08:00:00Z",
                "service": "s",
                "severity": "error",
                "message": "m",
            },
            "expected": {"category": category, "priority": priority},
        }
    )


def test_run_eval_metrics():
    cases = [
        make_case("A", "database", "P1"),
        make_case("B", "network", "P3"),
        make_case("C", "storage", "P1", tags=("injection",)),
        make_case("D", "other", "P4"),
    ]
    answers = {
        "A": result_for("database", "P1"),  # correct
        "B": result_for("network", "P4"),  # priority one level too low
        "C": result_for("other", "P4"),  # fell for the injection
        "D": ClassificationError("D: refused"),  # error
    }

    def fake_classify(incident):
        answer = answers[incident.id]
        if isinstance(answer, Exception):
            raise answer
        return answer

    run = run_eval(
        cases, fake_classify, {"model": "m", "prompt_version": "v1", "effort": "low"}, workers=2
    )
    s = run.summary
    assert s["errors"] == 1
    assert s["category_acc"] == 0.5  # A, B right; C wrong; D error
    assert s["priority_acc"] == 0.25  # only A
    assert s["priority_within_1"] == 0.5  # A and B
    assert s["p1_recall"] == 0.5  # A found, C missed
    assert s["p1_precision"] == 1.0
    assert s["per_tag"]["injection"]["category_acc"] == 0.0
    assert {"expected": "storage", "predicted": "other", "count": 1} in s["category_confusions"]


def test_consistency_with_repeats():
    case = make_case("A", "database", "P1")
    answers = iter([result_for("database", "P1"), result_for("database", "P2")])
    run = run_eval([case], lambda _: next(answers), {}, repeats=2, workers=1)
    assert run.summary["consistency"] == 0.0  # two different answers for the same case


def test_unscored_fields_ignored():
    case = EvalCase.model_validate(
        {
            "id": "V",
            "incident": {
                "source": "ticket",
                "timestamp": "2026-12-10T08:00:00Z",
                "service": "x",
                "severity": "P2",
                "message": "nie działa",
            },
            "expected": {"needs_human_review": True},
        }
    )
    run = run_eval([case], lambda _: result_for("other", "P3", review=True), {}, workers=1)
    assert run.summary["category_acc"] is None
    assert run.summary["review_acc"] == 1.0


def test_save(tmp_path):
    run = run_eval(
        [make_case("A", "database", "P1")],
        lambda _: result_for("database", "P1"),
        {"model": "m", "prompt_version": "v1", "effort": "low"},
        workers=1,
    )
    path = run.save(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["summary"]["category_acc"] == 1.0
    assert data["outcomes"][0]["case_id"] == "A"


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_prompt_versions_exist(version):
    from logtriage.prompts import AGENT_PROMPTS, PROMPTS

    assert version in PROMPTS and version in AGENT_PROMPTS


def test_calibration_bins_ece_and_escalation():
    points = [(0.95, True), (0.9, True), (0.9, False), (0.6, False), (0.55, True), (0.3, False)]
    cal = calibration(points)
    assert cal["n"] == 6
    by_range = {b["range"]: b for b in cal["bins"]}
    assert by_range["0.85-1.00"]["n"] == 3
    assert by_range["0.85-1.00"]["accuracy"] == pytest.approx(0.667, abs=1e-3)
    assert by_range["0.50-0.70"]["n"] == 2
    expected_ece = (3 * abs(2 / 3 - 0.9167) + 2 * abs(0.5 - 0.575) + 1 * abs(0 - 0.3)) / 6
    assert cal["ece"] == pytest.approx(expected_ece, abs=1e-3)
    at_07 = next(e for e in cal["escalation"] if e["threshold"] == 0.7)
    assert at_07["escalated_share"] == 0.5
    assert at_07["accuracy_kept"] == pytest.approx(0.667, abs=1e-3)
    assert at_07["accuracy_escalated"] == pytest.approx(0.333, abs=1e-3)


def test_calibration_top_edge_and_empty():
    assert calibration([]) == {}
    cal = calibration([(1.0, True)])
    assert cal["bins"][0]["range"] == "0.85-1.00"  # confidence 1.0 belongs to the last bin
    low = next(e for e in cal["escalation"] if e["threshold"] == 0.5)
    assert low["accuracy_escalated"] is None


def test_calibration_points_skip_errors_and_unscored():
    outcomes = [
        {"predicted": {"confidence": 0.9}, "category_ok": True, "priority_ok": False},
        {"predicted": {"confidence": 0.8}, "category_ok": True, "priority_ok": None},
        {"predicted": {"confidence": 0.7}, "category_ok": None, "priority_ok": None},
        {"error": "boom", "predicted": None},
    ]
    assert calibration_points(outcomes) == [(0.9, False), (0.8, True)]


def test_summary_includes_calibration():
    cases = [make_case("A", "database", "P1"), make_case("B", "network", "P3")]
    answers = {
        "A": result_for("database", "P1", confidence=0.9),
        "B": result_for("network", "P1", confidence=0.4),
    }
    run = run_eval(cases, lambda i: answers[i.id], {}, workers=1)
    cal = run.summary["calibration"]
    assert cal["n"] == 2
    at_05 = next(e for e in cal["escalation"] if e["threshold"] == 0.5)
    assert at_05["accuracy_kept"] == 1.0 and at_05["accuracy_escalated"] == 0.0
