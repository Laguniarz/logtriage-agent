"""Testy klasyfikatora na atrapie API: sukces, odmowa, ucięcie, zły JSON, błędy sieci."""

import json

import anthropic
import httpx2
import pytest

from logtriage.classifier import ClassificationError, Classifier
from logtriage.pricing import cost_usd
from logtriage.prompts import build_user_message
from logtriage.schemas import Category, Priority

from .conftest import VALID, FakeClient, fake_response


def test_success(settings, incident):
    client = FakeClient(fake_response())
    result = Classifier(settings, client).classify(incident)

    assert result.classification.category == Category.DATABASE
    assert result.classification.priority == Priority.P1
    assert result.attempts == 1
    assert result.cost_usd == pytest.approx(cost_usd("claude-opus-5-5", 1000, 200))

    call = client.messages.calls[0]
    assert call["model"] == "claude-opus-5-5"
    assert call["output_config"]["effort"] == "low"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "temperature" not in call  # nowe modele nie przyjmują temperature


def test_refusal_raises(settings, incident):
    client = FakeClient(fake_response(text="", stop_reason="refusal"))
    with pytest.raises(ClassificationError, match="odmówił"):
        Classifier(settings, client).classify(incident)


def test_max_tokens_raises(settings, incident):
    client = FakeClient(fake_response(text='{"category": "data', stop_reason="max_tokens"))
    with pytest.raises(ClassificationError, match="ucięta"):
        Classifier(settings, client).classify(incident)


def test_invalid_then_valid_retries_once(settings, incident):
    bad = dict(VALID, confidence=1.7)  # poza zakresem 0-1, schemat API tego nie pilnuje
    client = FakeClient(fake_response(payload=bad), fake_response())
    result = Classifier(settings, client).classify(incident)
    assert result.attempts == 2
    assert result.input_tokens == 2000  # płacimy za obie próby


def test_invalid_twice_raises(settings, incident):
    client = FakeClient(fake_response(text="nie json"), fake_response(text="{}"))
    with pytest.raises(ClassificationError, match="2 próbach"):
        Classifier(settings, client).classify(incident)


def test_transient_error_wrapped(settings, incident):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    client = FakeClient(anthropic.APIConnectionError(request=request))
    with pytest.raises(ClassificationError, match="APIConnectionError"):
        Classifier(settings, client).classify(incident)


def test_unknown_prompt_version(settings):
    from dataclasses import replace

    with pytest.raises(ValueError, match="wersja promptu"):
        Classifier(replace(settings, prompt_version="v99"), FakeClient())


def test_user_message_wraps_data_in_tags(incident):
    text = build_user_message(incident)
    assert '<incident id="logs-4">' in text
    assert "service: payment-api" in text
    assert text.rstrip().endswith("</incident>")


def test_cost_unknown_model():
    assert cost_usd("some-other-model", 10, 10) is None


@pytest.mark.live
def test_live_classification(incident):
    """Prawdziwe wywołanie API (ok. 0,01 USD). Uruchom: uv run pytest -m live"""
    result = Classifier().classify(incident)
    assert result.classification.category == Category.DATABASE
    print(json.dumps(result.classification.model_dump(), ensure_ascii=False, indent=2))
