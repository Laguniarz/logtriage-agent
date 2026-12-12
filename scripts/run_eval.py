"""Runs the classifier evaluation for one configuration.

Examples:
  uv run python scripts/run_eval.py --dry-run                      # cost estimate, no API calls
  uv run python scripts/run_eval.py                                # model and prompt from .env
  uv run python scripts/run_eval.py --model claude-haiku-5-5 --prompt v2
  uv run python scripts/run_eval.py --repeats 3                    # also measures consistency
Results go to eval/results/, comparison: scripts/compare_eval.py
"""

import argparse
import json
import logging
from dataclasses import replace

from logtriage.classifier import Classifier
from logtriage.config import EFFORT_LEVELS, get_settings
from logtriage.evaluation import load_cases, run_eval
from logtriage.pricing import cost_usd

# Measured: about 1 800 input and 300 output tokens per classification.
EST_INPUT, EST_OUTPUT = 1800, 300
HIDDEN = ("per_tag", "category_confusions", "calibration")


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
    parser.add_argument("--limit", type=int, help="only the first N cases")
    parser.add_argument("--out", default="eval/results")
    parser.add_argument("--dry-run", action="store_true", help="print the cost estimate and exit")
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
        f"cases={len(cases)} repeats={args.repeats} -> {calls} calls"
    )
    if estimate is not None:
        print(f"estimated cost: ~{estimate * calls:.2f} USD")
    if args.dry_run:
        return

    classifier = Classifier(settings)
    done = 0

    def progress(outcome):
        nonlocal done
        done += 1
        wrong = outcome.category_ok is False or outcome.priority_ok is False
        mark = "ERROR" if outcome.error else ("x" if wrong else "ok")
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

    summary = {k: v for k, v in run.summary.items() if k not in HIDDEN}
    print("\n" + json.dumps(summary, indent=2))
    print("\ncalibration: " + json.dumps(run.summary["calibration"], indent=2))
    wrong = [o for o in run.outcomes if o.error or o.category_ok is False or o.priority_ok is False]
    if wrong:
        print("\nWrong cases:")
        for o in wrong:
            got = o.error or f"{o.predicted['category']}/{o.predicted['priority']}"
            print(f"  {o.case_id} {o.tags}: expected {o.expected}, got {got}")
    print(f"\nsaved: {path}")


if __name__ == "__main__":
    main()
