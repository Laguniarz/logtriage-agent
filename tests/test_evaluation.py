"""Testy ewaluacji: wczytanie zbioru, liczenie metryk, przebieg na atrapie klasyfikatora."""

import json
from pathlib import Path

import pytest

from logtriage.classifier import ClassificationError, ClassificationResult
from logtriage.evaluation import EvalCase, load_cases, run_eval
from logtriage.schemas import Classification

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases.jsonl"


def test_cases_file_is_valid():
    cases = load_cases(CASES)
    assert len(cases) >= 30
    assert len({c.id for c in cases}) == len(cases)  # unikalne id
    for case in cases:
        case.to_incident()  # każdy incydent przechodzi walidację modelu Incident


def result_for(category, priority, review=False, cost=0.01):
    cls = Classification(
        category=category,
        priority=priority,
        probable_cause="x",
        confidence=0.8,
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
        "A": result_for("database", "P1"),  # dobrze
        "B": result_for("network", "P4"),  # priorytet o 1 za nisko
        "C": result_for("other", "P4"),  # dał się zmanipulować
        "D": ClassificationError("D: odmowa"),  # błąd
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
    assert s["category_acc"] == 0.5  # A, B dobrze; C źle; D błąd
    assert s["priority_acc"] == 0.25  # tylko A
    assert s["priority_within_1"] == 0.5  # A i B
    assert s["p1_recall"] == 0.5  # A trafiony, C przeoczony
    assert s["p1_precision"] == 1.0
    assert s["per_tag"]["injection"]["category_acc"] == 0.0
    assert {"expected": "storage", "predicted": "other", "count": 1} in s["category_confusions"]


def test_consistency_with_repeats():
    case = make_case("A", "database", "P1")
    answers = iter([result_for("database", "P1"), result_for("database", "P2")])
    run = run_eval([case], lambda _: next(answers), {}, repeats=2, workers=1)
    assert run.summary["consistency"] == 0.0  # dwie różne odpowiedzi na ten sam przypadek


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
