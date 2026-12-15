"""AWS Lambda handler: a file uploaded to s3://<bucket>/incoming/ -> classification -> results/.

Flow:
1. S3 invokes the Lambda when a .json, .jsonl or .csv file lands under incoming/.
2. The Lambda fetches the API key from Secrets Manager (cold start only) and the file from S3.
3. Incidents are classified in parallel (Haiku by default) and written to results/<name>.jsonl.

Results go to a different prefix than the input: if the Lambda wrote to incoming/,
it would trigger itself forever (and run up the bill).

Resilience, all within the free tier:
- Idempotency: the result object stores the ETag of the input it was built from.
  A retried event for the same file is skipped instead of paying for the API again.
- Time budget: work stops before the Lambda timeout and the partial result is still
  written, with the unprocessed incidents listed as skipped.
- Failures: async invocation retries once, then the event goes to an SQS queue
  (configured in Terraform), so no upload is silently lost.
"""

import json
import logging
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus

from logtriage.classifier import ClassificationError, Classifier
from logtriage.config import get_settings
from logtriage.loaders import load_file
from logtriage.models import Incident

log = logging.getLogger()
log.setLevel(logging.INFO)

INPUT_PREFIX = "incoming/"
OUTPUT_PREFIX = "results/"
DEFAULT_MAX_FILE_MB = 5  # a 512 MB Lambda reads the whole file into memory
SAFETY_MARGIN_MS = 30_000  # stop starting new work when less than this is left
ETAG_METADATA = "source-etag"

_clients: dict[str, Any] = {}
_classifier: Classifier | None = None


def _client(name: str) -> Any:
    """boto3 clients, created once per container (boto3 ships with the Lambda image)."""
    if name not in _clients:
        import boto3

        _clients[name] = boto3.client(name)
    return _clients[name]


def _load_api_key() -> None:
    """Puts the key from Secrets Manager into this process's environment only.

    The key is not part of the Lambda configuration (it would be visible in the console);
    it lives in Secrets Manager, and the Lambda role may read only that one secret.
    """
    if os.environ.get("ANTHROPIC_API_KEY"):
        return
    secret_arn = os.environ["ANTHROPIC_SECRET_ARN"]
    value = _client("secretsmanager").get_secret_value(SecretId=secret_arn)["SecretString"]
    os.environ["ANTHROPIC_API_KEY"] = value.strip()


def _get_classifier() -> Classifier:
    global _classifier
    if _classifier is None:
        _load_api_key()
        _classifier = Classifier()
    return _classifier


def result_key(input_key: str) -> str:
    name = input_key.removeprefix(INPUT_PREFIX)
    return f"{OUTPUT_PREFIX}{name.rsplit('.', 1)[0]}.jsonl"


def _already_processed(bucket: str, out_key: str, etag: str | None) -> bool:
    if not etag:
        return False
    try:
        head = _client("s3").head_object(Bucket=bucket, Key=out_key)
    except Exception:  # missing object (404) or no access: process normally
        return False
    return bool(head.get("Metadata", {}).get(ETAG_METADATA) == etag)


def _classify(classifier: Classifier, incident: Incident) -> dict[str, Any]:
    try:
        result = classifier.classify(incident)
    except ClassificationError as exc:
        return {"id": incident.id, "error": str(exc)}
    return {
        "id": incident.id,
        "service": incident.service,
        **result.classification.model_dump(mode="json"),
        "model": result.model,
        "cost_usd": result.cost_usd,
    }


def process_object(
    bucket: str,
    key: str,
    etag: str | None = None,
    context: Any = None,
    size: int | None = None,
) -> dict[str, Any]:
    if not key.startswith(INPUT_PREFIX):
        log.warning("skipping %s: outside %s", key, INPUT_PREFIX)
        return {"key": key, "skipped": True}

    out_key = result_key(key)
    if _already_processed(bucket, out_key, etag):
        log.info(json.dumps({"input": key, "duplicate": True}))
        return {"input": key, "output": out_key, "duplicate": True}

    max_bytes = int(float(os.environ.get("LOGTRIAGE_MAX_FILE_MB", DEFAULT_MAX_FILE_MB)) * 1024**2)
    if size is not None and size > max_bytes:
        # Rejected before download: a huge file would run out of memory, fail twice and
        # land in the DLQ. Writing the reason to results/ tells the uploader what happened.
        reason = f"file too large: {size} bytes, limit {max_bytes}"
        _client("s3").put_object(
            Bucket=bucket,
            Key=out_key,
            Body=(json.dumps({"input": key, "rejected": reason}) + "\n").encode("utf-8"),
            ContentType="application/x-ndjson",
        )
        log.warning(json.dumps({"input": key, "rejected": reason}))
        return {"input": key, "output": out_key, "rejected": reason}

    settings = get_settings()
    max_incidents = int(os.environ.get("LOGTRIAGE_MAX_INCIDENTS", "50"))
    workers = int(os.environ.get("LOGTRIAGE_WORKERS", "4"))
    s3 = _client("s3")
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / Path(key).name
        s3.download_file(bucket, key, str(local))
        loaded = load_file(local, settings.log_tz, settings.ticket_tz)

    classifier = _get_classifier()
    todo = loaded.incidents[:max_incidents]
    lines: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # Batches of `workers` calls; before each batch check the remaining time.
        for start in range(0, len(todo), workers):
            if context and context.get_remaining_time_in_millis() < SAFETY_MARGIN_MS:
                break
            batch = todo[start : start + workers]
            lines.extend(pool.map(lambda i: _classify(classifier, i), batch))

    done = {line["id"] for line in lines}
    timed_out = [i.id for i in todo if i.id not in done]
    failed = sum(1 for line in lines if "error" in line)
    cost = sum(line.get("cost_usd") or 0.0 for line in lines)
    output = [
        *lines,
        *({"id": incident_id, "skipped": "time budget"} for incident_id in timed_out),
        *({"record": e.record, "load_error": e.error} for e in loaded.errors),
    ]

    body = "\n".join(json.dumps(line, ensure_ascii=False) for line in output) + "\n"
    put_args: dict[str, Any] = {
        "Bucket": bucket,
        "Key": out_key,
        "Body": body.encode("utf-8"),
        "ContentType": "application/x-ndjson",
    }
    if etag and not timed_out:  # a partial result must not block a retry
        put_args["Metadata"] = {ETAG_METADATA: etag}
    s3.put_object(**put_args)

    summary = {
        "input": key,
        "output": out_key,
        "classified": len(lines) - failed,
        "failed": failed,
        "rejected_records": len(loaded.errors),
        "skipped_over_limit": max(0, len(loaded.incidents) - max_incidents),
        "skipped_time_budget": len(timed_out),
        "cost_usd": round(cost, 5),
    }
    log.info(json.dumps(summary))  # one JSON line in CloudWatch Logs
    return summary


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    results = []
    for record in event.get("Records", []):
        obj = record["s3"]["object"]
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(obj["key"])  # S3 encodes spaces as '+'
        results.append(process_object(bucket, key, obj.get("eTag"), context, obj.get("size")))
    return {"processed": results}
