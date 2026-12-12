"""Command-line interface: logtriage load | classify | triage | auto.

Examples:
  logtriage load data/samples/logs.json data/samples/tickets.csv
  logtriage classify data/samples/tickets.csv --id INC-1001 INC-1003
  logtriage classify data/samples/tickets.csv --limit 3 --json
  logtriage triage data/samples/*.json data/samples/tickets.csv --id INC-1001
  logtriage auto data/samples/logs.json data/samples/tickets.csv --source ticket

Exit codes: 0 success, 1 some records failed, 2 usage or configuration error.
"""

import argparse
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path

import anthropic

from logtriage import __version__
from logtriage.config import EFFORT_LEVELS, Settings, get_settings
from logtriage.loaders import LoadResult, load_many
from logtriage.models import Incident
from logtriage.pipeline import EscalationPolicy
from logtriage.schemas import Priority

EXIT_OK, EXIT_PARTIAL, EXIT_USAGE = 0, 1, 2
DEFAULT_LIMIT = 5  # guard against classifying thousands of records by accident


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="logtriage",
        description="AI agent for first-pass triage of IT incidents from logs and tickets.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="-v: agent steps, -vv: also HTTP requests to the API",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser, with_model: bool = True) -> None:
        p.add_argument(
            "files", nargs="+", type=Path, help=".json, .jsonl, .log (syslog) or .csv files"
        )
        p.add_argument("--json", action="store_true", help="output as JSON Lines (for scripts)")
        if with_model:
            p.add_argument("--id", nargs="+", dest="ids", help="only records with these ids")
            p.add_argument("--model", help="override the configured model")
            p.add_argument("--prompt", dest="prompt_version", help="prompt version, e.g. v1, v2")
            p.add_argument("--effort", choices=EFFORT_LEVELS)

    add_common(sub.add_parser("load", help="load and normalise data, no API calls"), False)

    classify = sub.add_parser("classify", help="classify incidents with one API call each")
    add_common(classify)
    classify.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT, help=f"max records (default {DEFAULT_LIMIT})"
    )

    triage = sub.add_parser("triage", help="the tool-using agent analyses selected incidents")
    add_common(triage)
    triage.add_argument(
        "--status",
        type=Path,
        default=Path("data/samples/service_status.json"),
        help="service status file (monitoring mock)",
    )
    triage.add_argument("--max-steps", type=int, default=8)

    auto = sub.add_parser(
        "auto", help="two stages: classify everything, send uncertain and P1 cases to the agent"
    )
    add_common(auto)
    auto.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT, help=f"max records (default {DEFAULT_LIMIT})"
    )
    auto.add_argument(
        "--source", choices=["log", "ticket"], help="only classify this source (e.g. tickets)"
    )
    auto.add_argument(
        "--min-confidence",
        type=float,
        default=EscalationPolicy.min_confidence,
        help="escalate below this confidence (default %(default)s)",
    )
    auto.add_argument(
        "--escalate",
        nargs="*",
        choices=[p.value for p in Priority],
        default=[p.value for p in EscalationPolicy.priorities],
        help="priorities that always go to the agent (default: %(default)s)",
    )
    auto.add_argument("--status", type=Path, default=Path("data/samples/service_status.json"))
    auto.add_argument("--agent-model", help="override the agent model (stage 2)")
    auto.add_argument("--max-steps", type=int, default=8)
    return parser


def _load(files: list[Path], settings: Settings, details: bool = True) -> LoadResult:
    """Loads files. Bad records: full list for `load`, a single line for other commands."""
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise FileNotFoundError(f"missing files: {', '.join(missing)}")
    result = load_many(files, settings.log_tz, settings.ticket_tz, settings.syslog_year)
    if details:
        for error in result.errors:
            print(f"skipped {error.file} #{error.record}: {error.error}", file=sys.stderr)
    elif result.errors:
        print(
            f"skipped {len(result.errors)} invalid records (details: logtriage load)",
            file=sys.stderr,
        )
    return result


def _select(incidents: list[Incident], ids: list[str] | None, limit: int | None) -> list[Incident]:
    if ids:
        found = [i for i in incidents if i.id in ids]
        unknown = set(ids) - {i.id for i in found}
        if unknown:
            print(f"ids not found: {', '.join(sorted(unknown))}", file=sys.stderr)
        return found
    return incidents[:limit] if limit else incidents


def _settings(args: argparse.Namespace) -> Settings:
    settings = get_settings()
    if getattr(args, "prompt_version", None):
        settings = replace(settings, prompt_version=args.prompt_version)
    if getattr(args, "effort", None):
        settings = replace(settings, effort=args.effort)
    if getattr(args, "model", None):
        # --model is the model that does the command's main work
        field = "agent_model" if args.command == "triage" else "model"
        settings = replace(settings, **{field: args.model})
    if getattr(args, "agent_model", None):
        settings = replace(settings, agent_model=args.agent_model)
    return settings


def cmd_load(args: argparse.Namespace) -> int:
    result = _load(args.files, _settings(args))
    for incident in result.incidents:
        if args.json:
            print(incident.model_dump_json(exclude={"raw"}))
        else:
            print(
                f"{incident.timestamp:%Y-%m-%d %H:%M} UTC  {incident.id:<10} {incident.source:<6} "
                f"{incident.severity:<8} {incident.service:<14} {incident.message[:60]}"
            )
    if not args.json:
        print(f"\nloaded: {len(result.incidents)}, rejected: {len(result.errors)}")
    return EXIT_PARTIAL if result.errors else EXIT_OK


def cmd_classify(args: argparse.Namespace) -> int:
    from logtriage.classifier import ClassificationError, Classifier

    settings = _settings(args)
    selected = _select(_load(args.files, settings, details=False).incidents, args.ids, args.limit)
    classifier = Classifier(settings)
    failed, total_cost = 0, 0.0
    for incident in selected:
        try:
            result = classifier.classify(incident)
        except ClassificationError as exc:
            failed += 1
            print(f"error: {exc}", file=sys.stderr)
            continue
        total_cost += result.cost_usd or 0.0
        c = result.classification
        if args.json:
            print(
                json.dumps(
                    {"id": incident.id, **c.model_dump(mode="json"), "cost_usd": result.cost_usd},
                    ensure_ascii=False,
                )
            )
        else:
            review = "  [needs review]" if c.needs_human_review else ""
            print(f"{incident.id:<10} {c.priority}  {c.category:<12} {c.confidence:.2f}{review}")
            print(f"           {c.probable_cause}")
    if not args.json:
        print(
            f"\nclassified: {len(selected) - failed}/{len(selected)}, "
            f"cost: {total_cost:.4f} USD ({settings.model})"
        )
    return EXIT_PARTIAL if failed else EXIT_OK


def cmd_triage(args: argparse.Namespace) -> int:
    from logtriage.agent import AgentError, TriageAgent
    from logtriage.tools import ToolBox, load_service_status

    if not args.ids:
        print("triage needs --id (the agent costs much more than classification)", file=sys.stderr)
        return EXIT_USAGE
    settings = _settings(args)
    records = _load(args.files, settings, details=False).incidents
    selected = _select(records, args.ids, None)
    agent = TriageAgent(
        ToolBox(records, load_service_status(args.status)), settings, max_steps=args.max_steps
    )
    failed = 0
    for incident in selected:
        try:
            result = agent.run(incident)
        except AgentError as exc:
            failed += 1
            print(f"error: {exc}", file=sys.stderr)
            continue
        if args.json:
            print(
                json.dumps(
                    {
                        "id": incident.id,
                        **result.report.model_dump(mode="json"),
                        "steps": len(result.steps),
                        "cost_usd": result.cost_usd,
                        "unknown_evidence": result.unknown_evidence,
                    },
                    ensure_ascii=False,
                )
            )
        else:
            r = result.report
            print(f"\n== {incident.id}: {r.priority} {r.category} (confidence {r.confidence:.2f})")
            print(r.summary)
            print(f"evidence: {', '.join(r.evidence_ids) or 'none'}")
            cost = f"{result.cost_usd:.4f} USD" if result.cost_usd is not None else "unknown"
            print(
                f"steps: {len(result.steps)}, cost: {cost}, "
                f"report: reports/{incident.id}.md, trace: {result.trace_path}"
            )
            if result.unknown_evidence:
                print(f"WARNING, evidence that does not exist: {result.unknown_evidence}")
    return EXIT_PARTIAL if failed else EXIT_OK


def cmd_auto(args: argparse.Namespace) -> int:
    from logtriage.agent import TriageAgent
    from logtriage.classifier import ClassificationError, Classifier
    from logtriage.pipeline import Pipeline
    from logtriage.tools import ToolBox, load_service_status

    settings = _settings(args)
    policy = EscalationPolicy(
        min_confidence=args.min_confidence,
        priorities=tuple(Priority(p) for p in args.escalate),
    )
    records = _load(args.files, settings, details=False).incidents
    candidates = [r for r in records if not args.source or r.source == args.source]
    selected = _select(candidates, args.ids, args.limit)
    agent = TriageAgent(
        ToolBox(records, load_service_status(args.status)), settings, max_steps=args.max_steps
    )
    pipeline = Pipeline(Classifier(settings).classify, agent.run, policy)

    failed = escalated = 0
    total_cost = 0.0
    for incident in selected:
        try:
            result = pipeline.run(incident)
        except ClassificationError as exc:
            failed += 1
            print(f"error: {exc}", file=sys.stderr)
            continue
        total_cost += result.cost_usd
        escalated += result.escalation is not None
        final = result.final
        if args.json:
            print(
                json.dumps(
                    {
                        "id": incident.id,
                        **final.model_dump(mode="json"),
                        "stage": result.stage,
                        "escalation": result.escalation,
                        "agent_error": result.agent_error,
                        "cost_usd": round(result.cost_usd, 5),
                    },
                    ensure_ascii=False,
                )
            )
            continue
        if result.escalation is None:
            how = "classify"
        elif result.agent:
            how = f"agent ({result.escalation})"
        else:
            how = f"classify, agent failed ({result.escalation})"
        review = "  [needs review]" if final.needs_human_review else ""
        print(
            f"{incident.id:<10} {final.priority}  {final.category:<12} "
            f"{final.confidence:.2f}  {how}{review}"
        )
        print(f"           {final.probable_cause}")
        if result.agent_error:
            print(f"           agent error: {result.agent_error}", file=sys.stderr)
    if not args.json:
        print(
            f"\nprocessed: {len(selected) - failed}/{len(selected)}, "
            f"sent to the agent: {escalated}, cost: {total_cost:.4f} USD"
        )
    return EXIT_PARTIAL if failed else EXIT_OK


COMMANDS = {"load": cmd_load, "classify": cmd_classify, "triage": cmd_triage, "auto": cmd_auto}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if args.verbose < 2:
        logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        return COMMANDS[args.command](args)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except anthropic.AuthenticationError:
        print("error: invalid ANTHROPIC_API_KEY (check .env or the environment)", file=sys.stderr)
        return EXIT_USAGE


def run() -> None:
    """Entry point of the `logtriage` command."""
    sys.exit(main())


if __name__ == "__main__":
    run()
