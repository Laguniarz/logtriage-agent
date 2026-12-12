"""CLI tests. Commands that need the API get a fake client."""

import json
from pathlib import Path

import pytest

from logtriage import cli

from .conftest import VALID as VALID_CLS
from .conftest import FakeClient, fake_response

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
LOGS, TICKETS = str(SAMPLES / "logs.json"), str(SAMPLES / "tickets.csv")


def test_load_text(capsys):
    code = cli.main(["load", LOGS, TICKETS])
    out = capsys.readouterr()
    assert code == cli.EXIT_PARTIAL  # the sample data has deliberate errors
    assert "loaded: 19, rejected: 5" in out.out
    assert "skipped logs.json #14" in out.err


def test_load_json(capsys):
    cli.main(["load", TICKETS, "--json"])
    lines = capsys.readouterr().out.strip().splitlines()
    assert json.loads(lines[0])["source"] == "ticket"


def test_missing_file(capsys):
    assert cli.main(["load", "nie-ma.json"]) == cli.EXIT_USAGE
    assert "missing files" in capsys.readouterr().err


def test_classify_with_fake_api(monkeypatch, capsys):
    fake = FakeClient(fake_response(), fake_response())
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    code = cli.main(["classify", TICKETS, "--id", "INC-1001", "INC-1003", "--json"])
    out = capsys.readouterr()
    lines = [json.loads(x) for x in out.out.strip().splitlines()]
    assert code == cli.EXIT_OK
    assert [x["id"] for x in lines] == ["INC-1001", "INC-1003"]
    assert "skipped 2 invalid records" in out.err  # one line instead of the full list
    assert (
        fake.messages.calls[0]["model"] == "claude-haiku-5-5"
    )  # default model chosen by the evaluation


def test_classify_model_override(monkeypatch, capsys):
    fake = FakeClient(fake_response())
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    cli.main(["classify", TICKETS, "--limit", "1", "--model", "claude-opus-5-5"])
    assert fake.messages.calls[0]["model"] == "claude-opus-5-5"


def test_triage_requires_id(capsys):
    assert cli.main(["triage", LOGS]) == cli.EXIT_USAGE


def test_help_lists_commands(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    assert "classify" in out and "triage" in out


def test_verbose_levels_hide_http_logs_unless_vv(monkeypatch):
    import logging

    from logtriage import cli

    monkeypatch.setattr(cli, "COMMANDS", {"load": lambda args: 0})
    cli.main(["-v", "load", "x.json"])
    assert logging.getLogger("httpx2").level == logging.WARNING
    logging.getLogger("httpx2").setLevel(logging.NOTSET)
    cli.main(["-vv", "load", "x.json"])
    assert logging.getLogger("httpx2").level == logging.NOTSET


def _agent_report(**overrides):
    from .test_agent import REPORT

    return {**REPORT, **overrides}


def test_triage_text_output(monkeypatch, capsys, tmp_path):
    from .test_agent import final

    monkeypatch.chdir(tmp_path)  # reports/ and runs/ land in a temporary directory
    fake = FakeClient(final(_agent_report(evidence_ids=["logs-4", "logs-999"])))
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    status = str(SAMPLES / "service_status.json")
    code = cli.main(["triage", LOGS, "--id", "logs-4", "--status", status])
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "== logs-4: P1 database (confidence 0.90)" in out
    assert "evidence: logs-4, logs-999" in out
    assert "evidence that does not exist: ['logs-999']" in out
    assert fake.messages.calls[0]["model"] == "claude-opus-5-5"


def test_triage_json_and_errors(monkeypatch, capsys, tmp_path):
    from .test_agent import final

    monkeypatch.chdir(tmp_path)
    fake = FakeClient(final(_agent_report()), final({"category": "database"}))
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    status = str(SAMPLES / "service_status.json")
    argv = ["triage", LOGS, "--id", "logs-4", "logs-5", "--status", status, "--json"]
    code = cli.main(argv)
    out = capsys.readouterr()
    assert code == cli.EXIT_PARTIAL
    [line] = [json.loads(x) for x in out.out.strip().splitlines()]
    assert line["id"] == "logs-4" and line["steps"] == 1
    assert "does not match the schema" in out.err


def test_unknown_ids_reported(monkeypatch, capsys):
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: FakeClient())
    cli.main(["classify", LOGS, "--id", "nope-1"])
    assert "ids not found: nope-1" in capsys.readouterr().err


def test_bad_api_key_is_a_clear_error(monkeypatch, capsys):
    import anthropic
    import httpx2

    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.AuthenticationError(
        "invalid x-api-key", response=httpx2.Response(401, request=request), body=None
    )
    fake = FakeClient(error)
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    assert cli.main(["classify", TICKETS, "--limit", "1"]) == cli.EXIT_USAGE
    assert "invalid ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_auto_escalates_only_uncertain(monkeypatch, capsys, tmp_path):
    from .test_agent import final

    monkeypatch.chdir(tmp_path)
    confident = fake_response(
        payload={**VALID_CLS, "priority": "P3", "confidence": 0.9, "needs_human_review": False}
    )
    unsure = fake_response(payload={**VALID_CLS, "priority": "P3", "confidence": 0.4})
    fake = FakeClient(confident, unsure, final(_agent_report()))
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    status = str(SAMPLES / "service_status.json")
    argv = ["auto", LOGS, TICKETS, "--source", "ticket", "--limit", "2", "--status", status]
    code = cli.main(argv)
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    assert "INC-1001   P3  database     0.90  classify" in out
    assert "agent (confidence 0.40)" in out
    assert "sent to the agent: 1" in out
    models = [c["model"] for c in fake.messages.calls]
    assert models == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-opus-5-5"]


def test_auto_json_and_agent_override(monkeypatch, capsys, tmp_path):
    from .test_agent import final

    monkeypatch.chdir(tmp_path)
    fake = FakeClient(fake_response(), final(_agent_report()))  # VALID is P1 -> agent
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    status = str(SAMPLES / "service_status.json")
    argv = ["auto", TICKETS, "--id", "INC-1001", "--status", status, "--json"]
    code = cli.main([*argv, "--agent-model", "claude-haiku-5-5"])
    [line] = [json.loads(x) for x in capsys.readouterr().out.strip().splitlines()]
    assert code == cli.EXIT_OK
    assert line["stage"] == "agent" and line["escalation"] == "priority P1"
    assert fake.messages.calls[1]["model"] == "claude-haiku-5-5"
