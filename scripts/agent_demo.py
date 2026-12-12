"""Etap 3: agent z narzędziami analizuje wybrany incydent.

Uruchom:  uv run python scripts/agent_demo.py INC-1001
Koszt: kilka wywołań API na incydent, zwykle 0,03-0,08 USD na Opus 5.5 (effort=low).
"""

import logging
import sys

from logtriage.agent import AgentError, TriageAgent
from logtriage.loaders import load_many
from logtriage.tools import ToolBox, load_service_status

SAMPLES = ["data/samples/logs.json", "data/samples/tickets.csv"]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    records = load_many(SAMPLES).incidents
    wanted = sys.argv[1:] or ["INC-1001"]

    toolbox = ToolBox(records, load_service_status("data/samples/service_status.json"))
    agent = TriageAgent(toolbox)

    for incident in (r for r in records if r.id in wanted):
        print(f"\n== {incident.id} ({incident.service}): {incident.message[:80]}")
        try:
            result = agent.run(incident)
        except AgentError as exc:
            print(f"BŁĄD: {exc}")
            continue
        print(result.report.model_dump_json(indent=2))
        print(
            f"kroki: {len(result.steps)}, tokeny: {result.input_tokens} in / "
            f"{result.output_tokens} out, koszt: {result.cost_usd:.4f} USD, "
            f"czas: {result.latency_s} s"
        )
        if result.unknown_evidence:
            print(f"UWAGA, nieistniejące dowody: {result.unknown_evidence}")
        print(f"przebieg: {result.trace_path}, raport: reports/{incident.id}.md")


if __name__ == "__main__":
    main()
