"""Agent tools on the sample data and on small hand-made record sets."""

import json
from pathlib import Path

import pytest

from logtriage.loaders import load_many
from logtriage.models import Incident
from logtriage.tools import MAX_RESULT_CHARS, ToolBox, load_service_status, term_matches, tokenize

SAMPLES = Path(__file__).resolve().parents[1] / "data" / "samples"


@pytest.fixture
def toolbox(tmp_path):
    records = load_many([SAMPLES / "logs.json", SAMPLES / "tickets.csv"]).incidents
    return ToolBox(records, load_service_status(SAMPLES / "service_status.json"), tmp_path)


def test_definitions_are_strict(toolbox):
    names = {d["name"] for d in toolbox.definitions()}
    assert names == {"search_logs", "get_service_status", "create_incident_summary"}
    for definition in toolbox.definitions():
        assert definition["strict"] is True
        assert definition["input_schema"]["additionalProperties"] is False


def test_search_finds_db_pool(toolbox):
    out, err = toolbox.execute(
        "search_logs", {"query": "pool connection", "service": "payment-api"}
    )
    data = json.loads(out)
    assert not err
    assert data["total_matches"] >= 2
    assert all(r["service"] == "payment-api" for r in data["results"])


def test_search_time_window(toolbox):
    out, _ = toolbox.execute(
        "search_logs", {"query": "disk space", "around": "2026-12-10T08:00:00Z", "minutes": 5}
    )
    ids = [r["id"] for r in json.loads(out)["results"]]
    assert "logs-12" in ids and "logs-10" not in ids  # 06:41 is outside the window


def test_search_naive_time_treated_as_utc(toolbox):
    out, err = toolbox.execute("search_logs", {"query": "disk", "around": "2026-12-10T08:00:00"})
    assert not err and json.loads(out)["total_matches"] >= 1


def test_search_min_severity(toolbox):
    out, _ = toolbox.execute("search_logs", {"query": "db", "min_severity": "critical"})
    assert all(r["severity"] == "critical" for r in json.loads(out)["results"])


def test_service_status_known_and_unknown(toolbox):
    out, err = toolbox.execute("get_service_status", {"service": "Payment-API"})
    assert not err and json.loads(out)["depends_on"] == ["db-primary"]
    out, err = toolbox.execute("get_service_status", {"service": "nope"})
    assert not err and "nieznana usługa" in json.loads(out)["error"]


def test_bad_arguments_return_error(toolbox):
    out, err = toolbox.execute("search_logs", {"query": "x", "limit": 999})
    assert err and "Błędne argumenty" in out


def test_unknown_tool(toolbox):
    out, err = toolbox.execute("rm_rf", {})
    assert err and "Nieznane narzędzie" in out


def test_summary_written(toolbox, tmp_path):
    out, err = toolbox.execute(
        "create_incident_summary",
        {
            "incident_id": "INC-1001/../x",
            "title": "Awaria płatności",
            "impact": "Klienci nie mogą zapłacić.",
            "root_cause": "Wyczerpana pula połączeń DB.",
            "timeline": ["02:13 UTC - wolne zapytanie"],
            "actions": ["Dodaj indeks"],
        },
    )
    assert not err
    path = Path(json.loads(out)["saved_to"])
    assert path.parent == tmp_path  # id sanitised, no escape from the directory
    assert "# Awaria płatności" in path.read_text(encoding="utf-8")


def rec(rid, message, minute=0, severity="error", service="api"):
    return Incident(
        id=rid,
        source="log",
        timestamp=f"2026-12-10T08:{minute:02d}:00Z",
        service=service,
        severity=severity,
        message=message,
    )


def search(records, **args):
    out, err = ToolBox(records, {}).execute("search_logs", args)
    assert not err, out
    return json.loads(out)


def test_tokenize_and_term_matching():
    assert tokenize("DB pool: 50/50 exhausted!") == {"db", "pool", "50", "exhausted"}
    words = tokenize("spool timeouts on db-primary")
    assert not term_matches("pool", words)  # short term: whole word only
    assert term_matches("timeout", words)  # long term: prefix match
    assert term_matches("db", words)


def test_search_whole_words_not_substrings():
    data = search(
        [rec("a", "print spool full"), rec("b", "connection pool exhausted")], query="pool"
    )
    assert [r["id"] for r in data["results"]] == ["b"]


def test_search_ranks_by_matched_terms_then_severity_then_time():
    records = [
        rec("one-term", "db slow", severity="critical"),
        rec("two-terms-warn", "db pool slow", severity="warning"),
        rec("two-terms-err-far", "db pool slow", minute=20),
        rec("two-terms-err-near", "db pool slow", minute=2),
    ]
    data = search(records, query="db pool", around="2026-12-10T08:00:00Z")
    assert [r["id"] for r in data["results"]] == [
        "two-terms-err-near",
        "two-terms-err-far",
        "two-terms-warn",
        "one-term",
    ]
    assert data["results"][0]["matched_terms"] == 2
    assert data["query_terms"] == ["db", "pool"]


def test_search_limit_and_total():
    records = [rec(f"r{n}", "disk full", minute=n) for n in range(5)]
    data = search(records, query="disk", limit=2)
    assert data["total_matches"] == 5 and len(data["results"]) == 2


def test_search_empty_query():
    out, err = ToolBox([rec("a", "x")], {}).execute("search_logs", {"query": "  !! "})
    assert not err and out == "Puste zapytanie."


def test_long_result_is_truncated():
    records = [rec(f"r{n}", "disk full " + "x" * 400, minute=n % 60) for n in range(30)]
    out, err = ToolBox(records, {}).execute("search_logs", {"query": "disk", "limit": 30})
    assert not err and len(out) < MAX_RESULT_CHARS + 50 and out.endswith("(wynik obcięty)")


def test_tool_exception_goes_back_as_error(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    box = ToolBox([], {}, reports_dir=blocker / "reports")
    out, err = box.execute(
        "create_incident_summary",
        {
            "incident_id": "X",
            "title": "t",
            "impact": "i",
            "root_cause": "r",
            "timeline": [],
            "actions": [],
        },
    )
    assert err and out.startswith("Błąd narzędzia create_incident_summary")
