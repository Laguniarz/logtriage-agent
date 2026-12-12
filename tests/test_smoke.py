"""Testy dymne: czy pakiet się importuje i konfiguracja ma sensowne wartości."""

import logtriage
from logtriage.config import DEFAULT_MODEL, get_settings


def test_package_imports():
    assert logtriage.__version__


def test_default_model(monkeypatch):
    monkeypatch.delenv("LOGTRIAGE_MODEL", raising=False)
    assert get_settings().model == DEFAULT_MODEL


def test_model_override(monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_MODEL", "claude-haiku-5-5")
    assert get_settings().model == "claude-haiku-5-5"
