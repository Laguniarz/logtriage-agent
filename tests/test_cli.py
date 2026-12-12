"""Testy CLI. Komendy wymagające API dostają atrapę klienta."""

import json
from pathlib import Path

import pytest

from logtriage import cli

from .conftest import FakeClient, fake_response

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"
LOGS, TICKETS = str(SAMPLES / "logs.json"), str(SAMPLES / "tickets.csv")


def test_load_text(capsys):
    code = cli.main(["load", LOGS, TICKETS])
    out = capsys.readouterr()
    assert code == cli.EXIT_PARTIAL  # przykładowe dane mają celowe błędy
    assert "wczytano: 19, odrzucono: 5" in out.out
    assert "pominięto logs.json #14" in out.err


def test_load_json(capsys):
    cli.main(["load", TICKETS, "--json"])
    lines = capsys.readouterr().out.strip().splitlines()
    assert json.loads(lines[0])["source"] == "ticket"


def test_missing_file(capsys):
    assert cli.main(["load", "nie-ma.json"]) == cli.EXIT_USAGE
    assert "brak plików" in capsys.readouterr().err


def test_classify_with_fake_api(monkeypatch, capsys):
    fake = FakeClient(fake_response(), fake_response())
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake)
    code = cli.main(["classify", TICKETS, "--id", "INC-1001", "INC-1003", "--json"])
    out = capsys.readouterr()
    lines = [json.loads(x) for x in out.out.strip().splitlines()]
    assert code == cli.EXIT_OK
    assert [x["id"] for x in lines] == ["INC-1001", "INC-1003"]
    assert "pominięto 2 błędnych rekordów" in out.err  # jedna linia zamiast pełnej listy
    assert fake.messages.calls[0]["model"] == "claude-haiku-5-5"  # domyślny model po ewaluacji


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
