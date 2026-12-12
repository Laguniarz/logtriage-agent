"""Testy narzędzi agenta na przykładowych danych."""

import json
from pathlib import Path

import pytest

from logtriage.loaders import load_many
from logtriage.tools import ToolBox, load_service_status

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
    assert "logs-12" in ids and "logs-10" not in ids  # 06:41 jest poza oknem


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
    assert path.parent == tmp_path  # id oczyszczone, brak wyjścia poza katalog
    assert "# Awaria płatności" in path.read_text(encoding="utf-8")
