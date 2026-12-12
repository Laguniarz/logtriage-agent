"""Testy dymne: czy pakiet się importuje i konfiguracja ma sensowne wartości."""

import logtriage
from logtriage.config import DEFAULT_MODEL, get_settings


def test_package_imports():
    assert logtriage.__version__


def test_default_model(monkeypatch):
    monkeypatch.delenv("LOGTRIAGE_MODEL", raising=False)
    assert get_settings().model == DEFAULT_MODEL


def test_model_override(monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("LOGTRIAGE_AGENT_MODEL", "claude-sonnet-5-5")
    settings = get_settings()
    assert settings.model == "claude-opus-5-5"
    assert settings.agent_model == "claude-sonnet-5-5"


def test_bad_effort(monkeypatch):
    import pytest

    monkeypatch.setenv("LOGTRIAGE_EFFORT", "turbo")
    with pytest.raises(ValueError, match="LOGTRIAGE_EFFORT"):
        get_settings()
