"""The agent loop against a fake API."""

import json
from types import SimpleNamespace

import pytest

from logtriage.agent import AgentError, TriageAgent
from logtriage.tools import ToolBox

from .conftest import VALID, FakeClient

REPORT = dict(VALID, evidence_ids=["logs-4"], summary="Pula połączeń DB wyczerpana.")


def tool_use(*calls):
    blocks = [
        SimpleNamespace(type="tool_use", id=f"tu_{n}", name=name, input=args)
        for n, (name, args) in enumerate(calls)
    ]
    return SimpleNamespace(
        content=blocks,
        stop_reason="tool_use",
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=1500, output_tokens=100),
    )


def final(payload=REPORT, stop_reason="end_turn"):
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=json.dumps(payload))],
        stop_reason=stop_reason,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=2500, output_tokens=300),
    )


@pytest.fixture
def toolbox(incident, tmp_path):
    status = {"payment-api": {"status": "degraded", "depends_on": ["db-primary"]}}
    return ToolBox([incident], status, tmp_path / "reports")


def make_agent(toolbox, settings, client, tmp_path, max_steps=8):
    return TriageAgent(toolbox, settings, client, max_steps=max_steps, runs_dir=tmp_path / "runs")


def test_full_loop(toolbox, settings, incident, tmp_path):
    client = FakeClient(
        tool_use(
            ("search_logs", {"query": "pool"}), ("get_service_status", {"service": "payment-api"})
        ),
        final(),
    )
    result = make_agent(toolbox, settings, client, tmp_path).run(incident)

    assert result.report.category == "database"
    assert len(result.steps) == 2
    assert [c["tool"] for c in result.steps[0].tool_calls] == ["search_logs", "get_service_status"]
    assert result.input_tokens == 4000 and result.unknown_evidence == []
    assert result.trace_path.exists()

    second_call = client.messages.calls[1]["messages"]
    assert [m["role"] for m in second_call] == ["user", "assistant", "user"]
    results = second_call[2]["content"]
    assert len(results) == 2  # both results in a single message
    assert {r["tool_use_id"] for r in results} == {"tu_0", "tu_1"}


def test_tool_error_goes_back_to_model(toolbox, settings, incident, tmp_path):
    client = FakeClient(tool_use(("search_logs", {"query": "x", "limit": 500})), final())
    result = make_agent(toolbox, settings, client, tmp_path).run(incident)
    sent = client.messages.calls[1]["messages"][2]["content"][0]
    assert sent["is_error"] is True
    assert result.steps[0].tool_calls[0]["is_error"] is True


def test_step_limit(toolbox, settings, incident, tmp_path):
    client = FakeClient(*[tool_use(("search_logs", {"query": "db"})) for _ in range(3)])
    with pytest.raises(AgentError, match="limit of 3 steps"):
        make_agent(toolbox, settings, client, tmp_path, max_steps=3).run(incident)


def test_hallucinated_evidence_flagged(toolbox, settings, incident, tmp_path):
    client = FakeClient(final(dict(REPORT, evidence_ids=["logs-4", "logs-999"])))
    result = make_agent(toolbox, settings, client, tmp_path).run(incident)
    assert result.unknown_evidence == ["logs-999"]


def test_invalid_report(toolbox, settings, incident, tmp_path):
    client = FakeClient(final({"category": "database"}))
    with pytest.raises(AgentError, match="does not match the schema"):
        make_agent(toolbox, settings, client, tmp_path).run(incident)


def test_unexpected_stop_reason(toolbox, settings, incident, tmp_path):
    client = FakeClient(final(stop_reason="max_tokens"))
    with pytest.raises(AgentError, match="max_tokens"):
        make_agent(toolbox, settings, client, tmp_path).run(incident)
