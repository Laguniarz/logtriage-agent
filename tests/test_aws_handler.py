"""Testy handlera Lambdy z atrapami S3, Secrets Manager i API Claude (bez AWS)."""

import json
import shutil
from pathlib import Path

import pytest

from logtriage import aws_handler

from .conftest import FakeClient, fake_response

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"


class FakeS3:
    def __init__(self, source: Path):
        self.source = source
        self.put = {}

    def download_file(self, bucket, key, filename):
        shutil.copy(self.source, filename)

    def put_object(self, Bucket, Key, Body, ContentType):  # noqa: N803 (nazwy jak w boto3)
        self.put[Key] = Body.decode("utf-8")


class FakeSecrets:
    def __init__(self):
        self.calls = 0

    def get_secret_value(self, SecretId):  # noqa: N803
        self.calls += 1
        return {"SecretString": "sk-test-not-a-real-key\n"}


@pytest.fixture
def aws(monkeypatch):
    s3, secrets = FakeS3(SAMPLES / "tickets.csv"), FakeSecrets()
    monkeypatch.setattr(aws_handler, "_clients", {"s3": s3, "secretsmanager": secrets})
    monkeypatch.setattr(aws_handler, "_classifier", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_SECRET_ARN", "arn:aws:secretsmanager:eu-central-1:1:secret:x")
    monkeypatch.setenv("LOGTRIAGE_MAX_INCIDENTS", "2")
    fake_api = FakeClient(*[fake_response() for _ in range(10)])
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake_api)
    return s3, secrets


def event(key):
    return {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": key}}}]}


def test_classifies_and_writes_results(aws):
    s3, secrets = aws
    out = aws_handler.handler(event("incoming/tickets+grudzien.csv"))
    summary = out["processed"][0]
    assert summary["output"] == "results/tickets grudzien.jsonl"  # '+' odkodowany na spację
    assert summary["classified"] == 2 and summary["skipped_over_limit"] == 4
    assert summary["rejected_records"] == 2
    lines = [json.loads(x) for x in s3.put[summary["output"]].strip().splitlines()]
    assert lines[0]["id"] == "INC-1001" and lines[0]["category"] == "database"
    assert secrets.calls == 1


def test_secret_fetched_once_per_container(aws):
    _, secrets = aws
    aws_handler.handler(event("incoming/a.csv"))
    aws_handler.handler(event("incoming/b.csv"))
    assert secrets.calls == 1


def test_ignores_keys_outside_incoming(aws):
    s3, _ = aws
    out = aws_handler.handler(event("results/a.jsonl"))
    assert out["processed"][0]["skipped"] is True
    assert s3.put == {}  # brak zapisu = brak pętli wywołań


def test_result_key():
    assert aws_handler.result_key("incoming/x/logs.json") == "results/x/logs.jsonl"
