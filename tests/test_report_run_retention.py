import json
from datetime import datetime, timedelta, timezone

import pytest

from test_revision_trade_postgres import pg

import durable_runtime
from services import storage_references
from services.report_run_retention import JOB_LOCK_ID, MAINTENANCE_SOURCE, RECEIPT_KEY, prune


NOW = datetime(2026, 12, 15, 16, tzinfo=timezone.utc)
OLD = (NOW - timedelta(hours=25)).isoformat()
FRESH = (NOW - timedelta(hours=23)).isoformat()


def test_maintenance_worker_cleans_without_waiting_for_report_scheduler(pg, monkeypatch):
    from tools import diagnostic_retention_worker as worker

    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    monkeypatch.delenv("DIAGNOSTIC_RETENTION_APPLY", raising=False)
    monkeypatch.setattr(worker, "StorageService", lambda **_: pg)
    monkeypatch.setattr(worker, "run", lambda *args, **kwargs: {"status": "DRY_RUN"})
    key = "market_intelligence/summaries/old.json"
    pg.write_json(key, {"report": "expired"})
    old = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    with pg._conn() as conn, conn.cursor() as cursor:
        cursor.execute("UPDATE app_kv_store SET updated_at=%s WHERE name=%s", (old, key))

    result = worker.main()["report_run_retention"]

    assert result["state"] == "COMPLETED"
    assert result["source"] == MAINTENANCE_SOURCE
    assert result["summaries"]["removed"] == 1
    assert pg.read_json(key) is None
    assert pg.read_json(RECEIPT_KEY) == result
    run_at = datetime.fromisoformat(result["completed_at"])
    assert prune(storage=pg, now=run_at + timedelta(minutes=20))["state"] == "NOT_DUE"
    assert pg.read_json(RECEIPT_KEY) == result
    fallback = prune(storage=pg, now=run_at + timedelta(minutes=31))
    assert fallback["state"] == "COMPLETED"
    assert fallback["source"] == "report_scheduler"


def test_report_cleanup_defers_when_other_worker_holds_job_lock(pg, monkeypatch):
    from contextlib import closing

    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    with closing(pg._conn()) as conn, conn.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_lock(%s)", (JOB_LOCK_ID,))
        assert prune(storage=pg, now=NOW)["state"] == "DEFERRED_BUSY"
        assert pg.read_json(RECEIPT_KEY) is None
    assert prune(storage=pg, now=NOW)["state"] == "COMPLETED"


@pytest.mark.parametrize("shared_enabled", [False, True])
def test_retention_expires_only_old_delivery_runs_and_preserves_independent_projections(pg, monkeypatch, tmp_path, shared_enabled):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    monkeypatch.setenv("STORAGE_SHARED_REFERENCES_ENABLED", str(shared_enabled).lower())
    monkeypatch.setattr(durable_runtime, "get_storage_service", lambda: pg)
    reports = [f"MI-{number}" for number in range(6)]
    archive = [{"run_id": run, "created_at": FRESH if run in reports[3:] else OLD} for run in reversed(reports)]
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

    result = prune(storage=pg, now=NOW)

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
    assert prune(storage=pg, now=NOW)["removed"] == {}


def test_shared_retention_preserves_distinct_legacy_archive_history(pg, monkeypatch):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    monkeypatch.setenv("STORAGE_SHARED_REFERENCES_ENABLED", "true")
    archive = [{"run_id": f"MI-{number}", "created_at": OLD if number < 3 else FRESH} for number in reversed(range(6))]
    mirror = [{**entry, "legacy_note": "keep independent evidence"} for entry in archive]
    pg.write_json("repositories/reports.json", archive)
    pg.write_json("market_intelligence/report_archive.json", mirror)
    for entry in archive:
        pg.write_json(f"market_intelligence/runs/{entry['run_id']}.json", entry)

    assert prune(storage=pg, now=NOW)["removed"] == {"market_intelligence": 3}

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


def test_retention_expires_favorites_and_keeps_reports_waiting_for_revalidation(pg, monkeypatch):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    archive = []
    for number in range(6):
        run = f"MI-{number}"
        pg.write_json(f"market_intelligence/runs/{run}.json", {"run_id": run})
        archive.insert(0, {"run_id": run, "created_at": OLD if number < 3 else FRESH,
                           "favorite": number == 0, "revalidation_required": number == 1})
    pg.write_json("repositories/reports.json", archive)

    assert prune(storage=pg, now=NOW)["removed"] == {"market_intelligence": 2}
    assert pg.read_json("market_intelligence/runs/MI-0.json") is None
    assert pg.read_json("market_intelligence/runs/MI-1.json")
    assert pg.read_json("market_intelligence/runs/MI-2.json") is None


def test_complete_slots_are_not_taken_by_unfinished_or_rewritten_reports(pg, monkeypatch):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    archive = []
    for number in range(5):
        run = f"MI-{number}"
        pg.write_json(f"market_intelligence/runs/{run}.json", {"run_id": run})
        archive.insert(0, {"run_id": run, "created_at": OLD if number < 2 else FRESH, "report_state": "FINAL"})
    pg.write_json("market_intelligence/runs/MI-0.json", {"run_id": "MI-0", "updated": True})
    pg.write_json("market_intelligence/runs/MI-5.json", {
        "run_id": "MI-5", "report_document": {}, "final_release_gate": {"ok": False},
    })
    pg.write_json("market_intelligence/runs/MI-6.json", {"run_id": "MI-6", "report_document": {}})
    pg.write_json("market_intelligence/runs/MI-LEGACY.json", {
        "run_id": "MI-LEGACY", "report_document": {}, "created_at": "2026-08-01T10:00:00Z",
    })
    pg.write_json("repositories/reports.json", [
        {"run_id": "MI-6", "created_at": OLD, "report_state": "FINAL"},
        {"run_id": "MI-5", "created_at": OLD, "report_state": "FINAL"},
        *archive,
        {"run_id": "MI-LEGACY", "created_at": "2026-08-01T10:00:00Z", "report_state": "FINAL"},
    ])

    assert prune(storage=pg, now=NOW)["removed"] == {"market_intelligence": 4}
    assert pg.read_json("market_intelligence/runs/MI-0.json") is None
    assert all(pg.read_json(f"market_intelligence/runs/MI-{i}.json") for i in (2, 3, 4, 6))


def test_recent_reports_and_active_reference_are_not_deleted_by_the_batch(pg, monkeypatch):
    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    rows = [{"run_id": f"MI-{i}", "created_at": FRESH if i < 5 else OLD} for i in range(6)]
    pg.write_json("repositories/reports.json", rows)
    for row in rows:
        pg.write_json(f'market_intelligence/runs/{row["run_id"]}.json', row)
    pg.write_json("market_intelligence/latest_run.json", rows[-1])
    assert prune(storage=pg, now=NOW)["removed"] == {}
    assert all(pg.read_json(f'market_intelligence/runs/{row["run_id"]}.json') == row for row in rows)


def test_expired_indexed_and_unindexed_report_artifacts_are_removed_from_postgres(pg, monkeypatch):
    import public_report_store as delivery

    monkeypatch.setenv("REPORT_RUN_RETENTION_ENABLED", "true")
    monkeypatch.setattr(delivery, "get_storage_service", lambda: pg)
    monkeypatch.setattr(delivery, "_now", lambda: NOW)
    fresh_run = {"run_id": "MI-today", "created_at": FRESH}
    pdf = b"%PDF-1.7\nreport"
    fresh = delivery.publish_durable_pdf(fresh_run, pdf)
    assert delivery.publish_durable_pdf({"run_id": "MI-old", "created_at": OLD}, pdf) == ""
    assert delivery.load_public_pdf(fresh)["data"] == pdf
    fresh_file = delivery.publish_durable_file(b"{}", filename="rapport.json", mime="application/json",
                                               report_id="MI-today", created_at=FRESH)
    assert delivery.load_public_file(fresh_file)["data"] == b"{}"
    expires = (NOW + timedelta(days=10)).isoformat()
    indexed, orphan = 'A' * 43, 'B' * 43
    pg.mutate_json(delivery.INDEX_KEY, lambda rows: [*rows, {"token": indexed, "created_at": OLD, "expires_at": expires}])
    expired_key = f'public_reports/{indexed}.json'
    orphan_key = f'public_files/{orphan}.json'
    summary_key = 'market_intelligence/summaries/MI-old.json'
    pg.write_json(expired_key, {"token": indexed, "created_at": OLD, "expires_at": expires, "pdf_base64": "JVBERi0xLjc="})
    pg.write_json(orphan_key, {"token": orphan})
    pg.write_json(summary_key, {"run_id": "MI-old"})
    pg.write_json('controlled_learning/v2/runs/old.json', {"keep": True})
    with pg._conn() as conn, conn.cursor() as cursor:
        cursor.execute('UPDATE app_kv_store SET updated_at=%s WHERE name=ANY(%s)', (OLD, [orphan_key, summary_key]))
    assert delivery.load_public_pdf(indexed) == {}
    assert not delivery.cached_link_is_live(indexed, pdf=True)
    result = prune(storage=pg, now=NOW)
    assert result["public_reports"]["deleted_payloads"] == 1
    assert result["public_files"]["deleted_payloads"] == 1
    assert result["summaries"]["removed"] == 1
    assert all(pg.read_json(key) is None for key in (expired_key, orphan_key, summary_key))
    assert delivery.load_public_pdf(fresh)["data"] == pdf
    assert pg.read_json('controlled_learning/v2/runs/old.json') == {"keep": True}
    assert prune(storage=pg, now=NOW)["public_reports"]["deleted_payloads"] == 0
