"""The Lambda handler with fake S3, Secrets Manager and Claude API (no AWS needed)."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from logtriage import aws_handler

from .conftest import FakeClient, fake_response

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"


class FakeS3:
    def __init__(self, source: Path):
        self.source = source
        self.put = {}
        self.metadata = {}
        self.downloads = 0

    def download_file(self, bucket, key, filename):
        self.downloads += 1
        shutil.copy(self.source, filename)

    def head_object(self, Bucket, Key):  # noqa: N803 (boto3 argument names)
        if Key not in self.put:
            raise RuntimeError("404 Not Found")
        return {"Metadata": self.metadata.get(Key, {})}

    def put_object(self, Bucket, Key, Body, ContentType, Metadata=None):  # noqa: N803
        self.put[Key] = Body.decode("utf-8")
        self.metadata[Key] = Metadata or {}


class FakeSecrets:
    def __init__(self):
        self.calls = 0

    def get_secret_value(self, SecretId):  # noqa: N803
        self.calls += 1
        return {"SecretString": "sk-test-not-a-real-key\n"}


class FakeContext:
    """Lambda context whose remaining time drops by `step_ms` on every check."""

    def __init__(self, remaining_ms, step_ms=0):
        self.remaining_ms = remaining_ms
        self.step_ms = step_ms

    def get_remaining_time_in_millis(self):
        value = self.remaining_ms
        self.remaining_ms -= self.step_ms
        return value


@pytest.fixture
def aws(monkeypatch):
    s3, secrets = FakeS3(SAMPLES / "tickets.csv"), FakeSecrets()
    monkeypatch.setattr(aws_handler, "_clients", {"s3": s3, "secretsmanager": secrets})
    monkeypatch.setattr(aws_handler, "_classifier", None)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_SECRET_ARN", "arn:aws:secretsmanager:eu-central-1:1:secret:x")
    monkeypatch.setenv("LOGTRIAGE_MAX_INCIDENTS", "2")
    fake_api = FakeClient(*[fake_response() for _ in range(20)])
    monkeypatch.setattr("anthropic.Anthropic", lambda **_: fake_api)
    return SimpleNamespace(s3=s3, secrets=secrets, api=fake_api)


def event(key, etag=None, size=None):
    obj = {"key": key, **({"eTag": etag} if etag else {}), **({"size": size} if size else {})}
    return {"Records": [{"s3": {"bucket": {"name": "b"}, "object": obj}}]}


def read_lines(s3, key):
    return [json.loads(x) for x in s3.put[key].strip().splitlines()]


def test_classifies_and_writes_results(aws):
    out = aws_handler.handler(event("incoming/tickets+grudzien.csv"))
    summary = out["processed"][0]
    assert summary["output"] == "results/tickets grudzien.jsonl"  # '+' decoded to a space
    assert summary["classified"] == 2 and summary["skipped_over_limit"] == 4
    assert summary["rejected_records"] == 2 and summary["skipped_time_budget"] == 0
    lines = read_lines(aws.s3, summary["output"])
    assert lines[0]["id"] == "INC-1001" and lines[0]["category"] == "database"
    assert [x["record"] for x in lines if "load_error" in x] == [7, 8]
    assert aws.secrets.calls == 1


def test_secret_fetched_once_per_container(aws):
    aws_handler.handler(event("incoming/a.csv"))
    aws_handler.handler(event("incoming/b.csv"))
    assert aws.secrets.calls == 1


def test_ignores_keys_outside_incoming(aws):
    out = aws_handler.handler(event("results/a.jsonl"))
    assert out["processed"][0]["skipped"] is True
    assert aws.s3.put == {}  # nothing written, so no invocation loop


def test_result_key():
    assert aws_handler.result_key("incoming/x/logs.json") == "results/x/logs.jsonl"


def test_duplicate_event_is_not_paid_twice(aws):
    first = aws_handler.handler(event("incoming/t.csv", etag="abc"))["processed"][0]
    assert aws.s3.metadata[first["output"]] == {"source-etag": "abc"}
    calls = len(aws.api.messages.calls)

    again = aws_handler.handler(event("incoming/t.csv", etag="abc"))["processed"][0]
    assert again["duplicate"] is True
    assert len(aws.api.messages.calls) == calls and aws.s3.downloads == 1

    changed = aws_handler.handler(event("incoming/t.csv", etag="def"))["processed"][0]
    assert "duplicate" not in changed and aws.s3.downloads == 2


def test_parallel_classification_keeps_order(aws, monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_MAX_INCIDENTS", "10")
    monkeypatch.setenv("LOGTRIAGE_WORKERS", "3")
    summary = aws_handler.handler(event("incoming/t.csv"))["processed"][0]
    assert summary["classified"] == 6
    ids = [x["id"] for x in read_lines(aws.s3, summary["output"]) if "id" in x]
    assert ids == ["INC-1001", "INC-1002", "INC-1003", "INC-1004", "INC-1005", "INC-1006"]


def test_time_budget_writes_partial_result(aws, monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_MAX_INCIDENTS", "10")
    monkeypatch.setenv("LOGTRIAGE_WORKERS", "2")
    # enough time for the first batch of 2 only
    context = FakeContext(remaining_ms=aws_handler.SAFETY_MARGIN_MS + 1, step_ms=10_000)
    out = aws_handler.handler(event("incoming/t.csv", etag="abc"), context)
    summary = out["processed"][0]
    assert summary["classified"] == 2 and summary["skipped_time_budget"] == 4
    lines = read_lines(aws.s3, summary["output"])
    assert sum(1 for x in lines if x.get("skipped") == "time budget") == 4
    # a partial result carries no ETag, so a retry of the event processes the file again
    assert aws.s3.metadata[summary["output"]] == {}


def test_api_error_is_recorded_per_incident(aws, monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_WORKERS", "1")  # deterministic order of fake responses
    aws.api.messages.responses[:] = [fake_response(text="", stop_reason="refusal"), fake_response()]
    summary = aws_handler.handler(event("incoming/t.csv"))["processed"][0]
    assert summary["failed"] == 1 and summary["classified"] == 1
    lines = read_lines(aws.s3, summary["output"])
    assert "refused" in lines[0]["error"]


def test_oversized_file_is_rejected_before_download(aws, monkeypatch):
    monkeypatch.setenv("LOGTRIAGE_MAX_FILE_MB", "1")
    out = aws_handler.handler(event("incoming/big.csv", size=2 * 1024**2))
    assert "file too large" in out["processed"][0]["rejected"]
    assert aws.s3.downloads == 0
    assert aws.api.messages.calls == []
    assert "file too large" in read_lines(aws.s3, "results/big.jsonl")[0]["rejected"]
