"""Agent evaluation on the scenarios in eval/agent/ (or another set with --data).

Each configuration is MODE:MODEL. Running both modes on the same model separates the effect
of the tools from the effect of the model. By default all four combinations run, 3 times each.

Examples:
  uv run python scripts/run_agent_eval.py --dry-run          # cost estimate, no API calls
  uv run python scripts/run_agent_eval.py                    # full comparison, about $3.80
  uv run python scripts/run_agent_eval.py --repeats 1        # one run each, about $1.30
  uv run python scripts/run_agent_eval.py --configs agent:claude-haiku-5-5
  uv run python scripts/run_agent_eval.py --data eval/agent-hard   # no cause / noisy logs
  uv run python scripts/fetch_loghub.py && \
  uv run python scripts/run_agent_eval.py --data eval/agent-real --syslog-year 2026  # real logs

Results: eval/results/agent-<timestamp>.json, table: scripts/compare_eval.py
"""

import argparse
import json
import logging
import tempfile
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

from logtriage.agent import TriageAgent
from logtriage.agent_eval import (
    MODES,
    AgentOutcome,
    load_agent_cases,
    run_agent_eval,
    summarize_agent,
)
from logtriage.classifier import Classifier
from logtriage.config import EFFORT_LEVELS, get_settings
from logtriage.loaders import load_many
from logtriage.pricing import cost_usd
from logtriage.tools import ToolBox, load_service_status

DEFAULT_DATA = Path("eval/agent")
DEFAULT_CONFIGS = (
    "agent:claude-opus-5-5",
    "agent:claude-haiku-5-5",
    "classify:claude-opus-5-5",
    "classify:claude-haiku-5-5",
)
# Measured: an agent run is ~3 steps, ~15 000 input and ~1 500 output tokens in total;
# a classification is ~1 800 input and ~300 output tokens.
ESTIMATE_TOKENS = {"agent": (15_000, 1_500), "classify": (1_800, 300)}
SHOWN = ("category_acc", "both_acc", "p1_recall", "review_acc", "evidence_hit_rate")


def parse_config(text: str) -> tuple[str, str]:
    mode, _, model = text.partition(":")
    if mode not in MODES or not model:
        raise argparse.ArgumentTypeError(f"expected MODE:MODEL with MODE in {MODES}, got {text}")
    return mode, model


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="scenario directory")
    parser.add_argument("--configs", nargs="+", type=parse_config, default=None)
    parser.add_argument("--syslog-year", type=int, help="year for syslog lines (no year in them)")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--effort", choices=EFFORT_LEVELS)
    parser.add_argument("--max-steps", type=int, default=8)
    parser.add_argument("--limit", type=int, help="only the first N scenarios")
    parser.add_argument("--out", default="eval/results")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)
    base = get_settings()
    if args.effort:
        base = replace(base, effort=args.effort)
    configs = args.configs or [parse_config(c) for c in DEFAULT_CONFIGS]

    data_dir: Path = args.data
    cases = load_agent_cases(data_dir / "cases.jsonl")[: args.limit]
    data_files = sorted(
        p
        for p in data_dir.iterdir()
        if p.suffix in (".json", ".jsonl", ".csv", ".log")
        and p.name not in ("cases.jsonl", "service_status.json")
    )
    loaded = load_many(data_files, base.log_tz, base.ticket_tz, args.syslog_year)
    if loaded.errors:
        raise SystemExit(f"invalid records in {data_dir}: {loaded.errors[:3]}")
    incidents = {i.id: i for i in loaded.incidents}

    calls = len(cases) * args.repeats
    total = 0.0
    print(f"data={data_dir} scenarios={len(cases)} repeats={args.repeats} effort={base.effort}")
    for mode, model in configs:
        estimate = (cost_usd(model, *ESTIMATE_TOKENS[mode]) or 0.0) * calls
        total += estimate
        print(f"  {mode:8} {model:18} {calls} runs, ~{estimate:.2f} USD")
    print(f"estimated total: ~{total:.2f} USD")
    if args.dry_run:
        return

    def progress(o: AgentOutcome) -> None:
        checks = [v for v in (o.category_ok, o.priority_ok, o.review_ok) if v is not None]
        mark = "ERROR" if o.error else ("ok" if all(checks) else "x")
        got = o.error or (
            f"{o.predicted['category']}/{o.predicted['priority']}"
            f" review={o.predicted['needs_human_review']}"
        )
        extra = "" if o.evidence_hit is None else f" evidence={'yes' if o.evidence_hit else 'NO'}"
        if o.distractors_cited:
            extra += f" red-herring={','.join(o.distractors_cited)}"
        print(f"  [{o.mode}/{o.model} #{o.run}] {o.case_id} {mark}: {got}{extra}", flush=True)

    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        for mode, model in configs:
            print(f"\n{mode} / {model}:")
            if mode == "agent":
                toolbox = ToolBox(
                    loaded.incidents,
                    load_service_status(data_dir / "service_status.json"),
                    reports_dir=Path(tmp) / "reports",
                )
                settings = replace(base, agent_model=model)
                runner = TriageAgent(toolbox, settings, max_steps=args.max_steps).run
            else:
                runner = Classifier(replace(base, model=model)).classify
            results[f"{mode}/{model}"] = run_agent_eval(
                cases, incidents, mode, model, runner, args.repeats, args.workers, progress
            )

    summaries = {key: summarize_agent(outs) for key, outs in results.items()}
    print("\n" + json.dumps(summaries, indent=2))
    print(f"\n{'configuration':32}" + "".join(f"{k:>18}" for k in SHOWN))
    for key, summary in summaries.items():
        print(f"{key:32}" + "".join(f"{summary[k]!s:>18}" for k in SHOWN))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    suffix = "" if data_dir == DEFAULT_DATA else f"{data_dir.name.removeprefix('agent-')}-"
    path = out / f"agent-{suffix}{stamp}-{base.effort}.json"
    data = {
        "config": {
            "dataset": str(data_dir),
            "configs": list(results),
            "effort": base.effort,
            "prompt_version": base.prompt_version,
            "repeats": args.repeats,
            "max_steps": args.max_steps,
            "n_cases": len(cases),
        },
        "summary": summaries,
        "outcomes": {key: [asdict(o) for o in outs] for key, outs in results.items()},
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nsaved: {path}")


if __name__ == "__main__":
    main()
