"""Interfejs wiersza poleceń: logtriage load | classify | triage.

Przykłady:
  logtriage load data/samples/logs.json data/samples/tickets.csv
  logtriage classify data/samples/tickets.csv --id INC-1001 INC-1003
  logtriage classify data/samples/tickets.csv --limit 3 --json
  logtriage triage data/samples/*.json data/samples/tickets.csv --id INC-1001

Kody wyjścia: 0 sukces, 1 część rekordów się nie powiodła, 2 błąd użycia lub konfiguracji.
"""

import argparse
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path

import anthropic

from logtriage import __version__
from logtriage.config import EFFORT_LEVELS, get_settings
from logtriage.loaders import LoadResult, load_many
from logtriage.models import Incident

EXIT_OK, EXIT_PARTIAL, EXIT_USAGE = 0, 1, 2
DEFAULT_LIMIT = 5  # zabezpieczenie przed przypadkowym sklasyfikowaniem tysięcy rekordów


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="logtriage",
        description="Agent AI do wstępnej klasyfikacji incydentów IT z logów i zgłoszeń.",
        epilog=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "-v",
        "--verbose",
        action="count",
        default=0,
        help="-v: kroki agenta, -vv: także zapytania HTTP do API",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser, with_model: bool = True) -> None:
        p.add_argument("files", nargs="+", type=Path, help="pliki .json, .jsonl lub .csv")
        p.add_argument("--json", action="store_true", help="wynik jako JSON Lines (dla skryptów)")
        if with_model:
            p.add_argument("--id", nargs="+", dest="ids", help="tylko rekordy o tych id")
            p.add_argument("--model", help="nadpisuje model z konfiguracji")
            p.add_argument("--prompt", dest="prompt_version", help="wersja promptu, np. v1, v2")
            p.add_argument("--effort", choices=EFFORT_LEVELS)

    add_common(sub.add_parser("load", help="wczytaj i znormalizuj dane, bez wywołań API"), False)

    classify = sub.add_parser("classify", help="sklasyfikuj incydenty jednym wywołaniem API")
    add_common(classify)
    classify.add_argument(
        "--limit", type=int, default=DEFAULT_LIMIT, help=f"maks. liczba rekordów ({DEFAULT_LIMIT})"
    )

    triage = sub.add_parser("triage", help="agent z narzędziami analizuje wskazane incydenty")
    add_common(triage)
    triage.add_argument(
        "--status",
        type=Path,
        default=Path("data/samples/service_status.json"),
        help="plik ze statusem usług (mock monitoringu)",
    )
    triage.add_argument("--max-steps", type=int, default=8)
    return parser


def _load(files: list[Path], details: bool = True) -> LoadResult:
    """Wczytuje pliki. Błędne rekordy: pełna lista w `load`, jedna linia w pozostałych."""
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise FileNotFoundError(f"brak plików: {', '.join(missing)}")
    result = load_many(files)
    if details:
        for error in result.errors:
            print(f"pominięto {error.file} #{error.record}: {error.error}", file=sys.stderr)
    elif result.errors:
        print(
            f"pominięto {len(result.errors)} błędnych rekordów (szczegóły: logtriage load)",
            file=sys.stderr,
        )
    return result


def _select(incidents: list[Incident], ids: list[str] | None, limit: int | None) -> list[Incident]:
    if ids:
        found = [i for i in incidents if i.id in ids]
        unknown = set(ids) - {i.id for i in found}
        if unknown:
            print(f"nie znaleziono id: {', '.join(sorted(unknown))}", file=sys.stderr)
        return found
    return incidents[:limit] if limit else incidents


def _settings(args: argparse.Namespace):
    overrides = {k: getattr(args, k) for k in ("prompt_version", "effort") if getattr(args, k)}
    if args.model:
        overrides["model"] = args.model
        overrides["agent_model"] = args.model
    return replace(get_settings(), **overrides)


def cmd_load(args: argparse.Namespace) -> int:
    result = _load(args.files)
    for incident in result.incidents:
        if args.json:
            print(incident.model_dump_json(exclude={"raw"}))
        else:
            print(
                f"{incident.timestamp:%Y-%m-%d %H:%M} UTC  {incident.id:<10} {incident.source:<6} "
                f"{incident.severity:<8} {incident.service:<14} {incident.message[:60]}"
            )
    if not args.json:
        print(f"\nwczytano: {len(result.incidents)}, odrzucono: {len(result.errors)}")
    return EXIT_PARTIAL if result.errors else EXIT_OK


def cmd_classify(args: argparse.Namespace) -> int:
    from logtriage.classifier import ClassificationError, Classifier

    selected = _select(_load(args.files, details=False).incidents, args.ids, args.limit)
    classifier = Classifier(_settings(args))
    failed, total_cost = 0, 0.0
    for incident in selected:
        try:
            result = classifier.classify(incident)
        except ClassificationError as exc:
            failed += 1
            print(f"błąd: {exc}", file=sys.stderr)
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
            review = "  [do sprawdzenia]" if c.needs_human_review else ""
            print(f"{incident.id:<10} {c.priority}  {c.category:<12} {c.confidence:.2f}{review}")
            print(f"           {c.probable_cause}")
    if not args.json:
        print(
            f"\nsklasyfikowano: {len(selected) - failed}/{len(selected)}, "
            f"koszt: {total_cost:.4f} USD ({classifier.settings.model})"
        )
    return EXIT_PARTIAL if failed else EXIT_OK


def cmd_triage(args: argparse.Namespace) -> int:
    from logtriage.agent import AgentError, TriageAgent
    from logtriage.tools import ToolBox, load_service_status

    if not args.ids:
        print("triage wymaga --id (agent jest kilka razy droższy od klasyfikacji)", file=sys.stderr)
        return EXIT_USAGE
    records = _load(args.files, details=False).incidents
    selected = _select(records, args.ids, None)
    agent = TriageAgent(
        ToolBox(records, load_service_status(args.status)),
        _settings(args),
        max_steps=args.max_steps,
    )
    failed = 0
    for incident in selected:
        try:
            result = agent.run(incident)
        except AgentError as exc:
            failed += 1
            print(f"błąd: {exc}", file=sys.stderr)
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
            print(f"\n== {incident.id}: {r.priority} {r.category} (pewność {r.confidence:.2f})")
            print(r.summary)
            print(f"dowody: {', '.join(r.evidence_ids) or 'brak'}")
            print(
                f"kroki: {len(result.steps)}, koszt: {result.cost_usd:.4f} USD, "
                f"raport: reports/{incident.id}.md, przebieg: {result.trace_path}"
            )
            if result.unknown_evidence:
                print(f"UWAGA, nieistniejące dowody: {result.unknown_evidence}")
    return EXIT_PARTIAL if failed else EXIT_OK


COMMANDS = {"load": cmd_load, "classify": cmd_classify, "triage": cmd_triage}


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
        print(f"błąd: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except anthropic.AuthenticationError:
        print(
            "błąd: nieprawidłowy ANTHROPIC_API_KEY (sprawdź .env lub zmienną środowiskową)",
            file=sys.stderr,
        )
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())


def run() -> None:
    """Punkt wejścia skryptu `logtriage` (ustawia kod wyjścia procesu)."""
    sys.exit(main())
