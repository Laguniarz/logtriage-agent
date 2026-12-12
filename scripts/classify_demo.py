"""Etap 2: klasyfikuje wybrane incydenty z przykładowych danych.

Uruchom:  uv run python scripts/classify_demo.py            # 3 pierwsze zgłoszenia
          uv run python scripts/classify_demo.py INC-1001 logs-11
Każde wywołanie kosztuje (Opus 5.5 z effort=low: ok. 0,01 USD za incydent).
"""

import logging
import sys

from logtriage.classifier import ClassificationError, Classifier
from logtriage.loaders import load_many
from logtriage.models import Source

SAMPLES = ["data/samples/logs.json", "data/samples/tickets.csv"]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    incidents = load_many(SAMPLES).incidents
    wanted = sys.argv[1:]
    if wanted:
        selected = [i for i in incidents if i.id in wanted]
    else:
        selected = [i for i in incidents if i.source == Source.TICKET][:3]

    classifier = Classifier()
    s = classifier.settings
    print(f"model={s.model} effort={s.effort} prompt={s.prompt_version}\n")

    total_cost = 0.0
    for incident in selected:
        try:
            result = classifier.classify(incident)
        except ClassificationError as exc:
            print(f"BŁĄD {exc}\n")
            continue
        total_cost += result.cost_usd or 0.0
        print(f"== {incident.id} ({incident.service}): {incident.message[:70]}")
        print(result.classification.model_dump_json(indent=2))
        print(
            f"tokeny: {result.input_tokens} in / {result.output_tokens} out, "
            f"koszt: {result.cost_usd:.5f} USD, czas: {result.latency_s} s, "
            f"próby: {result.attempts}\n"
        )
    print(f"Łączny koszt: {total_cost:.4f} USD")


if __name__ == "__main__":
    main()
