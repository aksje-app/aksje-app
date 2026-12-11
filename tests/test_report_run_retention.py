import json

import pytest

from test_revision_trade_postgres import pg

import durable_runtime
from services import storage_references
from services.report_run_retention import prune


@pytest.mark.parametrize("shared_enabled", [False, True])
def test_retention_preserves_latest_three_and_independent_projections(pg, monkeypatch, tmp_path, shared_enabled):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    monkeypatch.setenv("STORAGE_SHARED_REFERENCES_ENABLED", str(shared_enabled).lower())
    monkeypatch.setattr(durable_runtime, "get_storage_service", lambda: pg)
    reports = [f"MI-{number}" for number in range(6)]
    archive = [{"run_id": run} for run in reversed(reports)]
    if shared_enabled:
        pg.write_json_aliases("repositories/reports.json", archive, aliases={
            "market_intelligence/report_archive.json": None,
        })
    else:
        pg.write_json("repositories/reports.json", archive)
        pg.write_json("market_intelligence/report_archive.json", archive)
    for report in reports:
        pg.write_json(f"market_intelligence/runs/{report}.json", {"run_id": report})
    for number in range(6):
        key = f"investment_pipeline/runs/IP-{number}.json"
        doc = {"run_id": f"IP-{number}", "proposals": [number]}
        pg.write_json_aliases(key, doc, aliases={
            f"investment_pipeline/proposals/IP-{number}_proposals.json": "proposals",
            "investment_pipeline/latest_run.json": None,
        })
    pg.write_json("market_intelligence/latest_run.json", {"run_id": reports[-1]})
    pg.write_json("controlled_learning/history/test.json", {"keep": True})
    mirror = tmp_path / "old-run.json"
    mirror.write_text('{"run_id":"MI-0"}')

    result = prune(storage=pg)

    assert result["removed"] == {"market_intelligence": 3, "investment_pipeline": 3}
    for family, prefix in (("market_intelligence", "MI"), ("investment_pipeline", "IP")):
        assert sorted(k for k in pg.list_json_names() if k.startswith(f"{family}/runs/")) == [
            f"{family}/runs/{prefix}-{number}.json" for number in range(3, 6)
        ]
        assert pg.read_json(f"{family}/latest_run.json")["run_id"] == f"{prefix}-5"
    for archive_key in ("market_intelligence/report_archive.json", "repositories/reports.json"):
        assert [entry["run_id"] for entry in pg.read_json(archive_key) if not entry.get("run_details_retired")] == reports[:2:-1]
    expected_archive = [
        {**entry, "run_details_retired": True} if entry["run_id"] in reports[:3] else entry
        for entry in archive
    ]
    assert pg.read_json("repositories/reports.json") == expected_archive
    assert pg.read_json("market_intelligence/report_archive.json") == expected_archive
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT payload FROM app_kv_store WHERE name=%s",
                    ("market_intelligence/report_archive.json",))
        stored_mirror = json.loads(cur.fetchone()[0])
    if shared_enabled:
        assert stored_mirror == storage_references.reference("repositories/reports.json", expected_archive)
    else:
        assert stored_mirror == expected_archive
    assert pg.read_json("investment_pipeline/proposals/IP-0_proposals.json") == [0]
    assert pg.read_json("controlled_learning/history/test.json") == {"keep": True}
    assert durable_runtime.read_json("market_intelligence/runs/MI-0.json", mirror, None) is None
    assert pg.read_json("market_intelligence/runs/MI-0.json") is None
    pg.write_json("market_intelligence/runs/MI-0.json", {"run_id": "MI-0", "republished": True})
    assert pg.read_json("market_intelligence/runs/MI-0.json") is None
    assert prune(storage=pg)["removed"] == {}


def test_shared_retention_preserves_distinct_legacy_archive_history(pg, monkeypatch):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    monkeypatch.setenv("STORAGE_SHARED_REFERENCES_ENABLED", "true")
    archive = [{"run_id": f"MI-{number}"} for number in reversed(range(6))]
    mirror = [{**entry, "legacy_note": "keep independent evidence"} for entry in archive]
    pg.write_json("repositories/reports.json", archive)
    pg.write_json("market_intelligence/report_archive.json", mirror)
    for entry in archive:
        pg.write_json(f"market_intelligence/runs/{entry['run_id']}.json", entry)

    assert prune(storage=pg)["removed"] == {"market_intelligence": 3}

    for key, original in (("repositories/reports.json", archive),
                          ("market_intelligence/report_archive.json", mirror)):
        expected = [
            {**entry, "run_details_retired": True} if entry["run_id"] in {"MI-0", "MI-1", "MI-2"} else entry
            for entry in original
        ]
        assert pg.read_json(key) == expected
        with pg._conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT payload FROM app_kv_store WHERE name=%s", (key,))
            assert json.loads(cur.fetchone()[0]) == expected


def test_retention_keeps_favorites_and_reports_waiting_for_revalidation(pg, monkeypatch):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    archive = []
    for number in range(6):
        run = f"MI-{number}"
        pg.write_json(f"market_intelligence/runs/{run}.json", {"run_id": run})
        archive.insert(0, {"run_id": run, "favorite": number == 0, "revalidation_required": number == 1})
    pg.write_json("repositories/reports.json", archive)

    assert prune(storage=pg)["removed"] == {"market_intelligence": 1}
    assert pg.read_json("market_intelligence/runs/MI-0.json")
    assert pg.read_json("market_intelligence/runs/MI-1.json")
    assert pg.read_json("market_intelligence/runs/MI-2.json") is None


def test_complete_slots_are_not_taken_by_unfinished_or_rewritten_reports(pg, monkeypatch):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    archive = []
    for number in range(5):
        run = f"MI-{number}"
        pg.write_json(f"market_intelligence/runs/{run}.json", {"run_id": run})
        archive.insert(0, {"run_id": run, "created_at": f"2026-11-2{number}T13:00:00Z", "report_state": "FINAL"})
    pg.write_json("market_intelligence/runs/MI-0.json", {"run_id": "MI-0", "updated": True})
    pg.write_json("market_intelligence/runs/MI-5.json", {
        "run_id": "MI-5", "report_document": {}, "final_release_gate": {"ok": False},
    })
    pg.write_json("market_intelligence/runs/MI-6.json", {"run_id": "MI-6", "report_document": {}})
    pg.write_json("market_intelligence/runs/MI-LEGACY.json", {
        "run_id": "MI-LEGACY", "report_document": {}, "created_at": "2026-08-01T10:00:00Z",
    })
    pg.write_json("repositories/reports.json", [
        {"run_id": "MI-6", "created_at": "2026-11-26T13:00:00Z", "report_state": "FINAL"},
        {"run_id": "MI-5", "created_at": "2026-11-25T13:00:00Z", "report_state": "FINAL"},
        *archive,
        {"run_id": "MI-LEGACY", "created_at": "2026-08-01T10:00:00Z", "report_state": "FINAL"},
    ])

    assert prune(storage=pg)["removed"] == {"market_intelligence": 4}
    assert pg.read_json("market_intelligence/runs/MI-0.json") is None
    assert all(pg.read_json(f"market_intelligence/runs/MI-{i}.json") for i in (2, 3, 4, 6))
