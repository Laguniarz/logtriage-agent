"""Compares saved evaluation runs and writes the tables to eval/RESULTS.md.

Usage:  uv run python scripts/compare_eval.py [eval/results/*.json]
By default it takes the latest run for each configuration (model, prompt, effort, number
of cases). Calibration is recomputed from the saved outcomes, so older runs get it too
without new API calls. The latest agent run for each scenario set (eval/results/agent-*.json)
gets its own table, and the two-stage pipeline is simulated from the saved runs.
Everything below "## Conclusions" in RESULTS.md is written by hand and kept as is.
"""

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from logtriage.evaluation import calibration, calibration_points
from logtriage.pipeline import EscalationPolicy, simulate_cascade, simulate_escalation
from logtriage.schemas import Priority

RESULTS = Path("eval/results")
OUTPUT = Path("eval/RESULTS.md")
MARKER = "## Conclusions"

COLUMNS = {
    "n_cases": "cases",
    "model": "model",
    "prompt_version": "prompt",
    "effort": "effort",
    "runs": "calls",
    "errors": "errors",
    "category_acc": "category",
    "priority_acc": "priority",
    "priority_within_1": "priority ±1",
    "both_acc": "both",
    "p1_recall": "P1 recall",
    "p1_precision": "P1 precision",
    "review_acc": "review",
    "consistency": "consistency",
    "cost_per_case_usd": "USD/case",
    "latency_avg_s": "avg time [s]",
}

AGENT_COLUMNS = {
    "config": "configuration",
    "runs": "runs",
    "errors": "errors",
    "category_acc": "category",
    "priority_acc": "priority",
    "both_acc": "both",
    "both_spread": "both (min-max)",
    "p1_recall": "P1 recall",
    "evidence_hit_rate": "right evidence",
    "hallucinated_evidence": "made-up evidence",
    "review_acc": "asks a human when it should",
    "distractor_evidence": "red herrings cited",
    "consistency": "consistency",
    "avg_steps": "avg steps",
    "cost_per_case_usd": "USD/case",
    "latency_avg_s": "avg time [s]",
}


def to_markdown(df: pd.DataFrame) -> str:
    header = "| " + " | ".join(map(str, df.columns)) + " |"
    sep = "| " + " | ".join("---" for _ in df.columns) + " |"
    rows = [
        "| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |" for row in df.values
    ]
    return "\n".join([header, sep, *rows])


def calibration_table(records: list[dict[str, Any]]) -> str:
    rows = []
    for r in records:
        cal = calibration(calibration_points(r["outcomes"]))
        if not cal:
            continue
        bins = ", ".join(f"{b['range']}: {b['accuracy']} (n={b['n']})" for b in cal["bins"])
        at07 = next((e for e in cal["escalation"] if e["threshold"] == 0.7), None)
        rows.append(
            {
                "configuration": f"{r['model']} / {r['prompt_version']} / {r['n_cases']}",
                "ECE": cal["ece"],
                "accuracy by confidence": bins,
                "escalated below 0.7": at07["escalated_share"] if at07 else None,
                "accuracy kept": at07["accuracy_kept"] if at07 else None,
                "accuracy escalated": at07["accuracy_escalated"] if at07 else None,
            }
        )
    return to_markdown(pd.DataFrame(rows))


def agent_table(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    config, summaries = data["config"], data["summary"]
    if "configs" not in config:  # first format: one agent model vs one baseline model
        models = {"agent": config["agent_model"], "classify": config["baseline_model"]}
        summaries = {f"{mode}/{models[mode]}": s for mode, s in summaries.items()}
    rows = []
    for key, summary in summaries.items():
        spread = summary.get("spread", {}).get("both_acc")
        rows.append(
            {
                "config": key,
                **summary,
                "both_spread": f"{spread[0]}-{spread[1]}" if spread else None,
            }
        )
    df = pd.DataFrame(rows)
    shown = [c for c in AGENT_COLUMNS if c in df and df[c].notna().any()]
    return to_markdown(df[shown].rename(columns=AGENT_COLUMNS))


def dataset_of(path: Path) -> str:
    return str(json.loads(path.read_text(encoding="utf-8"))["config"].get("dataset", "eval/agent"))


POLICIES = {
    "classification only": EscalationPolicy(0.0, (), False),
    "confidence < 0.7": EscalationPolicy(0.7, (), False),
    "P1 or confidence < 0.6": EscalationPolicy(0.6, (Priority.P1,), False),
    "P1, confidence < 0.7 or review flag (default)": EscalationPolicy(),
    "P1/P2, confidence < 0.7 or review flag": EscalationPolicy(
        0.7, (Priority.P1, Priority.P2), True
    ),
}


def pipeline_tables(classify_run: dict[str, Any], agent_path: Path) -> str:
    agent = json.loads(agent_path.read_text(encoding="utf-8"))
    outcomes = agent["outcomes"]
    agent_key = next(k for k in outcomes if k.startswith("agent/") and "opus" in k)
    classify_key = next(k for k in outcomes if k.startswith("classify/") and "haiku" in k)
    agent_cost = agent["summary"][agent_key]["cost_per_case_usd"]
    rows = []
    for name, policy in POLICIES.items():
        easy = simulate_escalation(classify_run["outcomes"], policy, agent_cost)
        hard = simulate_cascade(outcomes[classify_key], outcomes[agent_key], policy)
        rows.append(
            {
                "policy": name,
                "60 cases: sent to agent": easy["escalated_share"],
                "60 cases: real P1 never seen by agent": easy["p1_not_escalated"],
                "60 cases: USD/ticket": easy["cost_per_ticket_usd"],
                "agent scenarios: sent to agent": hard["escalated_share"],
                "agent scenarios: both": hard["both_acc"],
                "agent scenarios: P1 recall": hard["p1_recall"],
                "agent scenarios: USD/ticket": hard["cost_per_ticket_usd"],
            }
        )
    return to_markdown(pd.DataFrame(rows))


def main() -> None:
    paths = [Path(p) for p in sys.argv[1:]] or sorted(
        p for p in RESULTS.glob("*.json") if not p.name.startswith("agent-")
    )
    agent_runs: dict[str, Path] = {}
    for path in sorted(RESULTS.glob("agent-*.json")):
        agent_runs[dataset_of(path)] = path  # latest per scenario set
    if not paths:
        sys.exit("No results yet. Run scripts/run_eval.py first.")

    records = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        records.append(
            {**data["config"], **data["summary"], "outcomes": data["outcomes"], "file": path.name}
        )
    df = pd.DataFrame(records)
    df = df.sort_values("file").drop_duplicates(
        ["model", "prompt_version", "effort", "n_cases"], keep="last"
    )
    latest = [r for r in records if r["file"] in set(df["file"])]
    table = (
        df[list(COLUMNS)]
        .rename(columns=COLUMNS)
        .sort_values(["cases", "model", "prompt"], ascending=[False, True, True])
    )

    tags = sorted({t for r in records for t in r["per_tag"]})
    tag_rows = []
    for _, row in df.iterrows():
        entry = {
            "configuration": f"{row['model']} / {row['prompt_version']} / {row['effort']}"
            f" / {row['n_cases']}"
        }
        for tag in tags:
            stats = row["per_tag"].get(tag, {})
            entry[tag] = f"{stats.get('category_acc')} / {stats.get('priority_acc')}"
        tag_rows.append(entry)

    sections = [
        "# Evaluation results",
        "",
        "Accuracy as a fraction 0-1. Generated by scripts/compare_eval.py.",
        "",
        to_markdown(table),
        "",
        "## Accuracy by case type (category / priority)",
        "",
        to_markdown(pd.DataFrame(tag_rows)),
        "",
        "## Confidence calibration",
        "",
        "Does the model's confidence match how often it is right? ECE is the average gap between",
        "confidence and accuracy (0 = perfect). The last three columns show what happens if every",
        "answer below 0.7 confidence is escalated to the agent.",
        "",
        calibration_table(latest),
        "",
    ]
    for dataset, path in sorted(agent_runs.items()):
        sections += [
            f"## Agent vs classification only ({dataset}/)",
            "",
            f"Latest run: {path.name}",
            "",
            agent_table(path),
            "",
        ]
    haiku = [r for r in latest if r["model"] == "claude-haiku-5-5" and r["n_cases"] >= 60]
    main_agent = agent_runs.get("eval/agent")
    if haiku and main_agent and "configs" in json.loads(main_agent.read_text())["config"]:
        sections += [
            "## Two-stage pipeline (simulated from the saved runs, no API calls)",
            "",
            "Haiku classifies everything; the policy decides what goes to the Opus agent.",
            "On the 60 classification cases there are no logs, so only the escalation rate",
            "and its cost are measured. On the agent scenarios both stages ran on the same",
            "tickets, so the combined accuracy is measured too.",
            "",
            pipeline_tables(haiku[-1], main_agent),
            "",
        ]
    text = "\n".join([*sections, MARKER, "", "<!-- Write your own conclusions here. -->", ""])
    if OUTPUT.exists() and MARKER in OUTPUT.read_text(encoding="utf-8"):
        # keep the hand-written conclusions
        kept = OUTPUT.read_text(encoding="utf-8").split(MARKER, 1)[1]
        text = text.split(MARKER, 1)[0] + MARKER + kept
    OUTPUT.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
