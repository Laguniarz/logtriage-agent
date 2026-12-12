"""Ewaluacja agenta z narzędziami na scenariuszach z eval/agent/.

Przykłady:
  uv run python scripts/run_agent_eval.py --dry-run               # szacunek kosztu, bez API
  uv run python scripts/run_agent_eval.py                         # agent (Opus z .env) + baseline
  uv run python scripts/run_agent_eval.py --model claude-haiku-5-5   # agent na Haiku
  uv run python scripts/run_agent_eval.py --no-baseline --limit 3

Baseline = zwykły klasyfikator (jedno wywołanie, bez narzędzi) na tych samych zgłoszeniach.
Wyniki: eval/results/agent-*.json
"""

import argparse
import json
import logging
import tempfile
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

from logtriage.agent import TriageAgent
from logtriage.agent_eval import load_agent_cases, run_agent_eval, summarize_agent
from logtriage.classifier import Classifier
from logtriage.config import EFFORT_LEVELS, get_settings
from logtriage.loaders import load_many
from logtriage.pricing import cost_usd
from logtriage.tools import ToolBox, load_service_status

DATA = Path("eval/agent")
# Zmierzone na INC-1001: ok. 5 kroków, łącznie ~15 000 tokenów wejścia i ~1 500 wyjścia.
EST_INPUT, EST_OUTPUT = 15_000, 1_500
SHOWN = ("category_acc", "priority_acc", "both_acc", "p1_recall", "evidence_hit_rate")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--model", help="model agenta (domyślnie LOGTRIAGE_AGENT_MODEL)")
    parser.add_argument("--effort", choices=EFFORT_LEVELS)
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--no-baseline", action="store_true")
    parser.add_argument("--out", default="eval/results")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)
    settings = get_settings()
    if args.model:
        settings = replace(settings, agent_model=args.model)
    if args.effort:
        settings = replace(settings, effort=args.effort)

    cases = load_agent_cases(DATA / "cases.jsonl")[: args.limit]
    loaded = load_many([DATA / "logs.json", DATA / "tickets.csv"])
    incidents = {i.id: i for i in loaded.incidents}

    estimate = cost_usd(settings.agent_model, EST_INPUT, EST_OUTPUT) or 0.0
    print(
        f"agent={settings.agent_model} effort={settings.effort} przypadki={len(cases)} "
        f"baseline={'nie' if args.no_baseline else settings.model}"
    )
    print(f"szacowany koszt agenta: ~{estimate * len(cases):.2f} USD")
    if args.dry_run:
        return

    def progress(o):
        mark = "BŁĄD" if o.error else ("ok" if o.category_ok and o.priority_ok else "x")
        got = o.error or f"{o.predicted['category']}/{o.predicted['priority']}"
        extra = "" if o.evidence_hit is None else f" dowód={'tak' if o.evidence_hit else 'NIE'}"
        print(f"  [{o.mode}] {o.case_id} {mark}: {got}{extra}", flush=True)

    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        toolbox = ToolBox(
            loaded.incidents,
            load_service_status(DATA / "service_status.json"),
            reports_dir=Path(tmp) / "reports",
        )
        agent = TriageAgent(toolbox, settings, max_steps=args.max_steps, runs_dir=Path("runs"))
        print("\nagent:")
        results["agent"] = run_agent_eval(cases, incidents, "agent", agent.run, progress)
    if not args.no_baseline:
        print("\nbaseline (sama klasyfikacja):")
        classifier = Classifier(settings)
        results["classify"] = run_agent_eval(
            cases, incidents, "classify", classifier.classify, progress
        )

    summaries = {mode: summarize_agent(outs) for mode, outs in results.items()}
    print("\n" + json.dumps(summaries, indent=2))
    if "classify" in summaries:
        print("\nporównanie (agent vs sama klasyfikacja):")
        for key in SHOWN:
            print(f"  {key:18} {summaries['agent'][key]!s:>6}  vs  {summaries['classify'][key]!s}")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    path = out / f"agent-{stamp}-{settings.agent_model}-{settings.effort}.json"
    data = {
        "config": {
            "agent_model": settings.agent_model,
            "baseline_model": None if args.no_baseline else settings.model,
            "effort": settings.effort,
            "prompt_version": settings.prompt_version,
            "max_steps": args.max_steps,
            "n_cases": len(cases),
        },
        "summary": summaries,
        "outcomes": {mode: [asdict(o) for o in outs] for mode, outs in results.items()},
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nzapisano: {path}")


if __name__ == "__main__":
    main()
