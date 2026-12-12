"""Shared fakes of the API client, so tests cost nothing and need no API key."""

import json
from types import SimpleNamespace

import pytest

from logtriage.config import Settings
from logtriage.models import Incident

VALID = {
    "category": "database",
    "priority": "P1",
    "probable_cause": "Wyczerpana pula połączeń do bazy.",
    "confidence": 0.9,
    "suggested_actions": ["Sprawdź wolne zapytania", "Zwiększ pulę połączeń"],
    "needs_human_review": False,
}


def fake_response(text: str | None = None, stop_reason: str = "end_turn", payload=None):
    if text is None:
        text = json.dumps(payload if payload is not None else VALID)
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        model="claude-opus-5-5",
        usage=SimpleNamespace(input_tokens=1000, output_tokens=200),
    )


class FakeMessages:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def create(self, **kwargs):
        # copy the message list: the agent loop appends to it after the call
        self.calls.append({**kwargs, "messages": list(kwargs.get("messages", []))})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class FakeClient:
    def __init__(self, *responses):
        self.messages = FakeMessages(responses)


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch):
    """Tests must not depend on a local .env file or on variables set in the shell."""
    monkeypatch.setattr("logtriage.config.load_dotenv", lambda: None)
    for name in (
        "LOGTRIAGE_MODEL",
        "LOGTRIAGE_AGENT_MODEL",
        "LOGTRIAGE_PROMPT",
        "LOGTRIAGE_EFFORT",
        "LOGTRIAGE_LOG_TZ",
        "LOGTRIAGE_TICKET_TZ",
        "LOGTRIAGE_MAX_TOKENS",
        "LOGTRIAGE_MAX_RETRIES",
        "LOGTRIAGE_MAX_INCIDENTS",
        "LOGTRIAGE_WORKERS",
        "LOGTRIAGE_SYSLOG_YEAR",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def settings():
    return Settings(
        model="claude-opus-5-5", max_tokens=4096, effort="low", prompt_version="v1", max_retries=0
    )


@pytest.fixture
def incident():
    return Incident(
        id="logs-4",
        source="log",
        timestamp="2026-12-10T02:14:22Z",
        service="payment-api",
        severity="ERROR",
        message="Timeout acquiring DB connection after 30000 ms (pool exhausted 50/50)",
        host="pay-01",
    )
