"""Compares saved evaluation runs and writes the tables to eval/RESULTS.md.

Usage:  uv run python scripts/compare_eval.py [eval/results/*.json]
By default it takes the latest run for each configuration (model, prompt, effort, number
of cases). Calibration is recomputed from the saved outcomes, so older runs get it too
without new API calls. The latest agent run (eval/results/agent-*.json) gets its own table.
Everything below "## Conclusions" in RESULTS.md is written by hand and kept as is.
"""

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

from logtriage.evaluation import calibration, calibration_points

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
    return to_markdown(df[[c for c in AGENT_COLUMNS if c in df]].rename(columns=AGENT_COLUMNS))


def main() -> None:
    paths = [Path(p) for p in sys.argv[1:]] or sorted(
        p for p in RESULTS.glob("*.json") if not p.name.startswith("agent-")
    )
    agent_runs = sorted(RESULTS.glob("agent-*.json"))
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
    if agent_runs:
        sections += [
            "## Agent vs classification only (eval/agent/)",
            "",
            f"Latest run: {agent_runs[-1].name}",
            "",
            agent_table(agent_runs[-1]),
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
