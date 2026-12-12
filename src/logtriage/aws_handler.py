"""Handler AWS Lambda: plik wrzucony do s3://<bucket>/incoming/ -> klasyfikacja -> results/.

Przepływ:
1. S3 wywołuje Lambdę po wrzuceniu pliku .json, .jsonl lub .csv do prefiksu incoming/.
2. Lambda pobiera klucz API z AWS Secrets Manager (tylko przy zimnym starcie) i plik z S3.
3. Każdy incydent jest klasyfikowany (domyślnie Haiku), wynik trafia do results/<nazwa>.jsonl.

Wyniki zapisujemy do innego prefiksu niż wejście: gdyby Lambda pisała do incoming/,
sama wywoływałaby się w nieskończoność (i nabijała rachunek).
"""

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote_plus

from logtriage.classifier import ClassificationError, Classifier
from logtriage.loaders import load_file

log = logging.getLogger()
log.setLevel(logging.INFO)

INPUT_PREFIX = "incoming/"
OUTPUT_PREFIX = "results/"

_clients: dict[str, Any] = {}
_classifier: Classifier | None = None


def _client(name: str) -> Any:
    """Klienci boto3 tworzeni raz na kontener (boto3 jest wbudowane w obraz Lambdy)."""
    if name not in _clients:
        import boto3

        _clients[name] = boto3.client(name)
    return _clients[name]


def _load_api_key() -> None:
    """Pobiera klucz z Secrets Manager do zmiennej środowiskowej tylko w pamięci procesu.

    Klucz nie jest zapisany w konfiguracji Lambdy (byłby widoczny w konsoli AWS),
    tylko w Secrets Manager, a rola Lambdy ma prawo odczytać wyłącznie ten jeden sekret.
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


def process_object(bucket: str, key: str) -> dict[str, Any]:
    if not key.startswith(INPUT_PREFIX):
        log.warning("pomijam %s: spoza %s", key, INPUT_PREFIX)
        return {"key": key, "skipped": True}

    max_incidents = int(os.environ.get("LOGTRIAGE_MAX_INCIDENTS", "50"))
    s3 = _client("s3")
    with tempfile.TemporaryDirectory() as tmp:
        local = Path(tmp) / Path(key).name
        s3.download_file(bucket, key, str(local))
        loaded = load_file(local)

    classifier = _get_classifier()
    lines, failed, cost = [], 0, 0.0
    for incident in loaded.incidents[:max_incidents]:
        try:
            result = classifier.classify(incident)
        except ClassificationError as exc:
            failed += 1
            lines.append({"id": incident.id, "error": str(exc)})
            continue
        cost += result.cost_usd or 0.0
        lines.append(
            {
                "id": incident.id,
                "service": incident.service,
                **result.classification.model_dump(mode="json"),
                "model": result.model,
                "cost_usd": result.cost_usd,
            }
        )
    for error in loaded.errors:
        lines.append({"record": error.record, "load_error": error.error})

    out_key = result_key(key)
    body = "\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n"
    s3.put_object(
        Bucket=bucket, Key=out_key, Body=body.encode("utf-8"), ContentType="application/x-ndjson"
    )

    summary = {
        "input": key,
        "output": out_key,
        "classified": len(lines) - failed - len(loaded.errors),
        "failed": failed,
        "rejected_records": len(loaded.errors),
        "skipped_over_limit": max(0, len(loaded.incidents) - max_incidents),
        "cost_usd": round(cost, 5),
    }
    log.info(json.dumps(summary))  # trafia do CloudWatch Logs jako jedna linia JSON
    return summary


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    results = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])  # S3 koduje spacje jako '+'
        results.append(process_object(bucket, key))
    return {"processed": results}
