"""Testy ewaluacji agenta: spójność danych i liczenie metryk (bez API)."""

import json
from datetime import timedelta
from pathlib import Path

from logtriage.agent import TriageAgent
from logtriage.agent_eval import load_agent_cases, run_agent_eval, summarize_agent
from logtriage.classifier import Classifier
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
    # Zgłoszenia mają czas polski bez strefy. Gdyby traktować go jak UTC (stary błąd),
    # zgłoszenie „przesunęłoby się” o godzinę i przyczyna wypadłaby z domyślnego okna
    # search_logs (30 min). T-A6 i T-A12 celowo mają przyczynę kilka godzin wcześniej.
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

    [outcome] = run_agent_eval([case], incidents, "agent", agent.run)
    assert outcome.category_ok and outcome.priority_ok
    assert outcome.evidence_hit is True
    assert outcome.unknown_evidence == ["NOPE-1"]
    assert outcome.steps == 2 and outcome.tool_calls == 1

    summary = summarize_agent([outcome])
    assert summary["evidence_hit_rate"] == 1.0
    assert summary["hallucinated_evidence"] == 1
    assert summary["p1_recall"] == 1.0


def test_baseline_and_errors(settings):
    cases, loaded = load_data()
    incidents = {i.id: i for i in loaded.incidents}
    two = [c for c in cases if c.id in ("T-A3", "T-A9")]
    wrong = dict(VALID, category="access", priority="P2")  # T-A3: dobra kategoria, zły priorytet
    client = FakeClient(
        fake_response(text=json.dumps(wrong)),
        fake_response(text="", stop_reason="refusal"),
    )
    outs = run_agent_eval(two, incidents, "classify", Classifier(settings, client).classify)
    assert outs[0].category_ok and not outs[0].priority_ok and outs[0].priority_off_by == 2
    assert outs[0].evidence_hit is None
    assert outs[1].error and not outs[1].category_ok

    summary = summarize_agent(outs)
    assert summary["errors"] == 1
    assert summary["category_acc"] == 0.5
    assert summary["evidence_hit_rate"] is None
