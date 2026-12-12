"""Smoke tests: the package imports and configuration has sensible values."""

import pytest

import logtriage
from logtriage.config import DEFAULT_AGENT_MODEL, DEFAULT_MODEL, Settings, get_settings


def test_package_imports():
    assert logtriage.__version__


def test_defaults():
    settings = get_settings()
    assert settings.model == DEFAULT_MODEL
    assert settings.agent_model == DEFAULT_AGENT_MODEL
    assert settings == Settings()  # one source of defaults


def test_env_overrides(monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_MODEL", "claude-opus-5-5")
    monkeypatch.setenv("LOGTRIAGE_AGENT_MODEL", "claude-haiku-5-5")
    monkeypatch.setenv("LOGTRIAGE_MAX_TOKENS", "1024")
    monkeypatch.setenv("LOGTRIAGE_EFFORT", "medium")
    monkeypatch.setenv("LOGTRIAGE_TICKET_TZ", "UTC")
    settings = get_settings()
    assert settings.model == "claude-opus-5-5"
    assert settings.agent_model == "claude-haiku-5-5"
    assert settings.max_tokens == 1024
    assert settings.effort == "medium"
    assert settings.ticket_tz == "UTC"


def test_bad_effort(monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_EFFORT", "turbo")
    with pytest.raises(ValueError, match="LOGTRIAGE_EFFORT"):
        get_settings()


@pytest.mark.parametrize("name", ["LOGTRIAGE_LOG_TZ", "LOGTRIAGE_TICKET_TZ"])
def test_bad_timezone(monkeypatch, name):
    monkeypatch.setenv(name, "Mars/Olympus")
    with pytest.raises(ValueError, match=f"{name}.*unknown time zone"):
        get_settings()


def test_syslog_year(monkeypatch):
    assert get_settings().syslog_year is None
    monkeypatch.setenv("LOGTRIAGE_SYSLOG_YEAR", "2026")
    assert get_settings().syslog_year == 2026
