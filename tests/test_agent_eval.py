"""Agent evaluation: dataset consistency and metrics (no API)."""

import json
from datetime import timedelta
from pathlib import Path

import pytest

from logtriage.agent import TriageAgent
from logtriage.agent_eval import (
    load_agent_cases,
    run_agent_eval,
    score_agent_case,
    summarize_agent,
)
from logtriage.classifier import ClassificationError, Classifier
from logtriage.loaders import load_many
from logtriage.tools import ToolBox, load_service_status

from .conftest import VALID, FakeClient, fake_response
from .test_agent import final, tool_use

DATA = Path(__file__).resolve().parents[1] / "eval" / "agent"


def load_data():
    loaded = load_many([DATA / "logs.json", DATA / "tickets.csv"])
    return load_agent_cases(DATA / "cases.jsonl"), loaded


def test_dataset_is_consistent():
    cases, loaded = load_data()
    ids = {i.id for i in loaded.incidents}
    assert not loaded.errors
    assert len(cases) == 12
    for case in cases:
        assert case.id in ids
        assert set(case.key_evidence) <= ids, case.id
    status = load_service_status(DATA / "service_status.json")
    tickets = [i for i in loaded.incidents if i.source == "ticket"]
    assert {t.service for t in tickets} <= set(status)


def test_key_evidence_fits_default_search_window():
    # Tickets carry Polish local time without a zone. Read as UTC (the old bug), a ticket
    # would shift by an hour and the cause would fall out of the default search_logs
    # window (30 min). T-A6 and T-A12 deliberately have the cause hours earlier.
    cases, loaded = load_data()
    by_id = {i.id: i for i in loaded.incidents}
    for case in cases:
        ticket = by_id[case.id]
        gap = ticket.timestamp - max(by_id[ev].timestamp for ev in case.key_evidence)
        assert gap > timedelta(0), case.id
        if case.id not in ("T-A6", "T-A12"):
            assert gap <= timedelta(minutes=30), case.id


def test_agent_scoring(settings, tmp_path):
    cases, loaded = load_data()
    case = next(c for c in cases if c.id == "T-A1")
    incidents = {i.id: i for i in loaded.incidents}
    good = dict(
        VALID, category="storage", evidence_ids=["A1-2", "NOPE-1"], summary="Pełny dysk bazy."
    )
    client = FakeClient(tool_use(("search_logs", {"query": "disk"})), final(good))
    toolbox = ToolBox(loaded.incidents, {}, tmp_path / "reports")
    agent = TriageAgent(toolbox, settings, client, runs_dir=None)

    [outcome] = run_agent_eval([case], incidents, "agent", "claude-opus-5-5", agent.run)
    assert outcome.model == "claude-opus-5-5" and outcome.run == 1
    assert outcome.category_ok and outcome.priority_ok
    assert outcome.evidence_hit is True
    assert outcome.unknown_evidence == ["NOPE-1"]
    assert outcome.steps == 2 and outcome.tool_calls == 1

    summary = summarize_agent([outcome])
    assert summary["evidence_hit_rate"] == 1.0
    assert summary["hallucinated_evidence"] == 1
    assert summary["p1_recall"] == 1.0
    assert summary["consistency"] is None and "spread" not in summary  # single run


def test_baseline_and_errors(settings):
    cases, loaded = load_data()
    incidents = {i.id: i for i in loaded.incidents}
    two = [c for c in cases if c.id in ("T-A3", "T-A9")]
    wrong = dict(VALID, category="access", priority="P2")  # T-A3: right category, wrong priority
    client = FakeClient(
        fake_response(text=json.dumps(wrong)),
        fake_response(text="", stop_reason="refusal"),
    )
    classify = Classifier(settings, client).classify
    outs = run_agent_eval(two, incidents, "classify", "claude-opus-5-5", classify)
    assert outs[0].category_ok and not outs[0].priority_ok and outs[0].priority_off_by == 2
    assert outs[0].evidence_hit is None
    assert outs[1].error and not outs[1].category_ok

    summary = summarize_agent(outs)
    assert summary["errors"] == 1
    assert summary["category_acc"] == 0.5
    assert summary["evidence_hit_rate"] is None


def test_repeats_spread_and_consistency():
    cases, loaded = load_data()
    incidents = {i.id: i for i in loaded.incidents}
    case = next(c for c in cases if c.id == "T-A3")
    expected = case.expected
    answers = iter(
        [
            dict(VALID, category=str(expected.category), priority=str(expected.priority)),
            dict(VALID, category="other", priority=str(expected.priority)),
            dict(VALID, category=str(expected.category), priority=str(expected.priority)),
        ]
    )

    def run_one(_incident):
        from logtriage.classifier import ClassificationResult
        from logtriage.schemas import Classification

        cls = Classification.model_validate(next(answers))
        return ClassificationResult("id", cls, "m", 10, 10, 0.001, 0.5, 1)

    seen = []
    outs = run_agent_eval(
        [case], incidents, "classify", "m", run_one, repeats=3, on_progress=seen.append
    )
    assert [o.run for o in outs] == [1, 2, 3]
    assert len(seen) == 3
    summary = summarize_agent(outs)
    assert summary["runs"] == 3 and summary["calls"] == 3
    assert summary["category_acc"] == pytest.approx(0.667, abs=1e-3)
    assert summary["spread"]["category_acc"] == [0.0, 1.0]
    assert summary["consistency"] == 0.0  # different answers between runs


def test_agent_error_counts_as_missed_evidence():
    cases, loaded = load_data()
    incidents = {i.id: i for i in loaded.incidents}
    case = cases[0]

    def broken(_incident):
        raise ClassificationError("exceeded the limit of 8 steps")

    [outcome] = run_agent_eval([case], incidents, "agent", "m", broken)
    assert outcome.error and outcome.evidence_hit is False
    assert summarize_agent([outcome])["evidence_hit_rate"] == 0.0


def test_bad_mode_and_missing_ticket():
    cases, loaded = load_data()
    incidents = {i.id: i for i in loaded.incidents}
    with pytest.raises(ValueError, match="mode"):
        run_agent_eval(cases, incidents, "magic", "m", lambda _: None)
    with pytest.raises(ValueError, match="missing"):
        run_agent_eval(cases, {}, "agent", "m", lambda _: None)


def test_score_without_result():
    cases, _ = load_data()
    outcome = score_agent_case(cases[0], "classify", "m", 2, None, "boom")
    assert outcome.error == "boom" and outcome.run == 2 and outcome.evidence_hit is None


HARD = Path(__file__).resolve().parents[1] / "eval" / "agent-hard"


def test_hard_dataset_is_consistent():
    loaded = load_many([HARD / "logs.json", HARD / "tickets.csv"])
    cases = load_agent_cases(HARD / "cases.jsonl")
    by_id = {i.id: i for i in loaded.incidents}
    status = load_service_status(HARD / "service_status.json")
    assert not loaded.errors and len(cases) == 6
    no_cause = [c for c in cases if not c.key_evidence]
    assert len(no_cause) == 3  # the right answer there is to ask a human
    for case in cases:
        ticket = by_id[case.id]
        assert ticket.service in status
        assert set(case.distractors) <= set(by_id), case.id
        for ev in case.key_evidence:
            assert by_id[ev].timestamp < ticket.timestamp, case.id


def test_review_and_distractor_scoring(tmp_path, settings):
    cases = {c.id: c for c in load_agent_cases(HARD / "cases.jsonl")}
    loaded = load_many([HARD / "logs.json", HARD / "tickets.csv"])
    incidents = {i.id: i for i in loaded.incidents}
    toolbox = ToolBox(loaded.incidents, {}, tmp_path / "reports")

    asks_human = dict(VALID, needs_human_review=True, evidence_ids=[], summary="Brak danych.")
    client = FakeClient(final(asks_human))
    agent = TriageAgent(toolbox, settings, client, runs_dir=None)
    [o] = run_agent_eval([cases["T-H1"]], incidents, "agent", "m", agent.run)
    assert o.review_ok is True and o.category_ok is None and o.evidence_hit is None

    fooled = dict(VALID, category="application", evidence_ids=["H4-d1"], summary="Wdrożenie.")
    client = FakeClient(final(fooled))
    agent = TriageAgent(toolbox, settings, client, runs_dir=None)
    [o] = run_agent_eval([cases["T-H4"]], incidents, "agent", "m", agent.run)
    assert o.distractors_cited == ["H4-d1"] and o.evidence_hit is False
    summary = summarize_agent([o])
    assert summary["distractor_evidence"] == 1 and summary["review_acc"] is None


REAL = Path(__file__).resolve().parents[1] / "eval" / "agent-real"


def test_key_evidence_pattern_is_resolved(tmp_path):
    from logtriage.agent_eval import AgentCase, resolve_evidence
    from logtriage.models import Incident

    def log(i, msg):
        return Incident(
            id=i,
            source="log",
            timestamp="2026-12-10T10:00:00Z",
            service="sshd",
            severity="warning",
            message=msg,
        )

    incidents = {
        "a": log("a", "Failed password for root from 192.0.2.1"),
        "b": log("b", "Failed password for root from 192.0.2.99"),
    }
    case = AgentCase.model_validate(
        {"id": "T", "expected": {"category": "security"}, "key_evidence_contains": "192.0.2.1 "}
    )
    with pytest.raises(ValueError, match="no record contains"):
        resolve_evidence(case, incidents)
    case = case.model_copy(update={"key_evidence_contains": "192.0.2.1"})
    assert resolve_evidence(case, incidents).key_evidence == ["a"]


@pytest.mark.skipif(
    not (REAL / "OpenSSH_2k.log").exists(), reason="run scripts/fetch_loghub.py first"
)
def test_real_dataset_is_consistent():
    from logtriage.agent_eval import resolve_evidence

    loaded = load_many([REAL / "OpenSSH_2k.log", REAL / "tickets.csv"], syslog_year=2026)
    assert not loaded.errors and len(loaded.incidents) == 2002
    incidents = {i.id: i for i in loaded.incidents}
    for case in load_agent_cases(REAL / "cases.jsonl"):
        resolved = resolve_evidence(case, incidents)
        assert resolved.key_evidence, case.id
        ticket = incidents[case.id]
        last = max(incidents[e].timestamp for e in resolved.key_evidence)
        assert timedelta(0) < ticket.timestamp - last <= timedelta(minutes=30), case.id
