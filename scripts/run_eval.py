"""Etap 4: uruchamia ewaluację klasyfikatora dla jednej konfiguracji.

Przykłady:
  uv run python scripts/run_eval.py --dry-run                      # szacunek kosztu, bez API
  uv run python scripts/run_eval.py                                # model i prompt z .env
  uv run python scripts/run_eval.py --model claude-haiku-5-5 --prompt v2
  uv run python scripts/run_eval.py --repeats 3                    # mierzy też powtarzalność
Wyniki trafiają do eval/results/, porównanie: scripts/compare_eval.py
"""

import argparse
import json
import logging
from dataclasses import replace

from logtriage.classifier import Classifier
from logtriage.config import EFFORT_LEVELS, get_settings
from logtriage.evaluation import load_cases, run_eval
from logtriage.pricing import cost_usd

# Zmierzone w etapie 2: ok. 1800 tokenów wejścia i 300 wyjścia na klasyfikację.
EST_INPUT, EST_OUTPUT = 1800, 300


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--cases", default="eval/cases.jsonl")
    parser.add_argument("--model")
    parser.add_argument("--prompt", dest="prompt_version")
    parser.add_argument("--effort", choices=EFFORT_LEVELS)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limit", type=int, help="tylko N pierwszych przypadków")
    parser.add_argument("--out", default="eval/results")
    parser.add_argument("--dry-run", action="store_true", help="pokaż szacowany koszt i zakończ")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)
    base = get_settings()
    overrides = {
        k: v for k, v in vars(args).items() if k in ("model", "prompt_version", "effort") and v
    }
    settings = replace(base, **overrides)

    cases = load_cases(args.cases)[: args.limit]
    calls = len(cases) * args.repeats
    estimate = cost_usd(settings.model, EST_INPUT, EST_OUTPUT)
    print(
        f"model={settings.model} prompt={settings.prompt_version} effort={settings.effort} "
        f"przypadki={len(cases)} powtórzenia={args.repeats} -> {calls} wywołań"
    )
    if estimate is not None:
        print(f"szacowany koszt: ~{estimate * calls:.2f} USD")
    if args.dry_run:
        return

    classifier = Classifier(settings)
    done = 0

    def progress(outcome):
        nonlocal done
        done += 1
        mark = (
            "BŁĄD"
            if outcome.error
            else (
                "ok"
                if outcome.category_ok is not False and outcome.priority_ok is not False
                else "x"
            )
        )
        print(f"[{done}/{calls}] {outcome.case_id} {mark}", flush=True)

    config = {
        "model": settings.model,
        "prompt_version": settings.prompt_version,
        "effort": settings.effort,
        "repeats": args.repeats,
        "cases_file": args.cases,
        "n_cases": len(cases),
    }
    run = run_eval(cases, classifier.classify, config, args.repeats, args.workers, progress)
    path = run.save(args.out)

    summary = {k: v for k, v in run.summary.items() if k not in ("per_tag", "category_confusions")}
    print("\n" + json.dumps(summary, indent=2))
    wrong = [o for o in run.outcomes if o.error or o.category_ok is False or o.priority_ok is False]
    if wrong:
        print("\nBłędne przypadki:")
        for o in wrong:
            got = o.error or f"{o.predicted['category']}/{o.predicted['priority']}"
            print(f"  {o.case_id} {o.tags}: oczekiwano {o.expected}, jest {got}")
    print(f"\nzapisano: {path}")


if __name__ == "__main__":
    main()
