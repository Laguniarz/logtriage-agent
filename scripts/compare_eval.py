"""Etap 4: porównuje zapisane przebiegi ewaluacji i zapisuje tabelę do eval/RESULTS.md.

Uruchom:  uv run python scripts/compare_eval.py [eval/results/*.json]
Domyślnie bierze najnowszy przebieg dla każdej konfiguracji (model, prompt, effort,
liczba przypadków). Wyniki agenta (eval/results/agent-*.json) trafiają do osobnej tabeli.
"""

import json
import sys
from pathlib import Path

import pandas as pd

COLUMNS = {
    "n_cases": "przypadki",
    "model": "model",
    "prompt_version": "prompt",
    "effort": "effort",
    "runs": "wywołania",
    "errors": "błędy",
    "category_acc": "kategoria",
    "priority_acc": "priorytet",
    "priority_within_1": "priorytet ±1",
    "both_acc": "oba",
    "p1_recall": "P1 recall",
    "p1_precision": "P1 precision",
    "review_acc": "review",
    "consistency": "powtarzalność",
    "cost_per_case_usd": "USD/przypadek",
    "latency_avg_s": "śr. czas [s]",
}


def to_markdown(df: pd.DataFrame) -> str:
    header = "| " + " | ".join(df.columns) + " |"
    sep = "| " + " | ".join("---" for _ in df.columns) + " |"
    rows = [
        "| " + " | ".join("" if pd.isna(v) else str(v) for v in row) + " |" for row in df.values
    ]
    return "\n".join([header, sep, *rows])


AGENT_COLUMNS = {
    "mode": "tryb",
    "model": "model",
    "cases": "przypadki",
    "errors": "błędy",
    "category_acc": "kategoria",
    "priority_acc": "priorytet",
    "both_acc": "oba",
    "p1_recall": "P1 recall",
    "evidence_hit_rate": "trafny dowód",
    "hallucinated_evidence": "zmyślone dowody",
    "avg_steps": "śr. kroki",
    "cost_per_case_usd": "USD/przypadek",
    "latency_avg_s": "śr. czas [s]",
}


def agent_table(path: Path) -> str:
    """Tabela z najnowszego przebiegu ewaluacji agenta (agent vs sama klasyfikacja)."""
    data = json.loads(path.read_text(encoding="utf-8"))
    cfg = data["config"]
    rows = []
    for mode, summary in data["summary"].items():
        model = cfg["agent_model"] if mode == "agent" else cfg["baseline_model"]
        rows.append({"mode": mode, "model": model, **summary})
    df = pd.DataFrame(rows)
    return to_markdown(df[list(AGENT_COLUMNS)].rename(columns=AGENT_COLUMNS))


def main() -> None:
    results = Path("eval/results")
    paths = [Path(p) for p in sys.argv[1:]] or sorted(
        p for p in results.glob("*.json") if not p.name.startswith("agent-")
    )
    agent_runs = sorted(results.glob("agent-*.json"))
    if not paths:
        sys.exit("Brak wyników. Najpierw uruchom scripts/run_eval.py")

    records = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        records.append({**data["config"], **data["summary"], "file": path.name})
    df = pd.DataFrame(records)
    df = df.sort_values("file").drop_duplicates(
        ["model", "prompt_version", "effort", "n_cases"], keep="last"
    )
    table = (
        df[list(COLUMNS)]
        .rename(columns=COLUMNS)
        .sort_values(["przypadki", "model", "prompt"], ascending=[False, True, True])
    )

    tags = sorted({t for r in records for t in r["per_tag"]})
    tag_rows = []
    for _, row in df.iterrows():
        entry = {
            "konfiguracja": f"{row['model']} / {row['prompt_version']} / {row['effort']}"
            f" / {row['n_cases']}"
        }
        for tag in tags:
            stats = row["per_tag"].get(tag, {})
            entry[tag] = f"{stats.get('category_acc')} / {stats.get('priority_acc')}"
        tag_rows.append(entry)

    text = "\n".join(
        [
            "# Wyniki ewaluacji",
            "",
            "Trafność jako ułamek 0-1. Wygenerowane przez scripts/compare_eval.py.",
            "",
            to_markdown(table),
            "",
            "## Trafność wg typu przypadku (kategoria / priorytet)",
            "",
            to_markdown(pd.DataFrame(tag_rows)),
            "",
            *(
                [
                    "## Agent z narzędziami vs sama klasyfikacja (eval/agent/)",
                    "",
                    f"Najnowszy przebieg: {agent_runs[-1].name}",
                    "",
                    agent_table(agent_runs[-1]),
                    "",
                ]
                if agent_runs
                else []
            ),
            "## Wnioski",
            "",
            "<!-- Tu piszesz własne wnioski: który wariant wybierasz i dlaczego. -->",
            "",
        ]
    )
    out = Path("eval/RESULTS.md")
    if out.exists() and "## Wnioski" in out.read_text(encoding="utf-8"):
        # zachowaj ręcznie napisane wnioski
        old = out.read_text(encoding="utf-8").split("## Wnioski", 1)[1]
        text = text.split("## Wnioski", 1)[0] + "## Wnioski" + old
    out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
