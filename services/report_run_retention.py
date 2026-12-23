"""Bound the two report run stores without enabling general history retention."""

import json
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

from public_report_store import REPORT_LIFETIME, RETENTION_HOURS, prune_expired_public_files, prune_expired_public_reports, report_expired, report_time
from services import storage_references
from services.storage_service import _load_json_document, get_storage_service

RUN_PREFIXES = storage_references.REPORT_RUN_PREFIXES
LATEST_KEYS = ("market_intelligence/latest_run.json", "investment_pipeline/latest_run.json")
ARCHIVE_KEYS = ("market_intelligence/report_archive.json", "repositories/reports.json")
KEEP = 3
BATCH_LIMIT = 20
SUMMARY_PREFIX = "market_intelligence/summaries/"
RECEIPT_KEY = "maintenance/report_delivery_retention.json"
LOCK_ID = 19343503
JOB_LOCK_ID = 19343504
MAINTENANCE_SOURCE = "database_maintenance"
MAINTENANCE_FRESHNESS = timedelta(minutes=30)
# Canonical generations before this date could complete without a final gate.
FINAL_GATE_DATE = "2026-08-30"


def enabled():
    return os.getenv("REPORT_RUN_RETENTION_ENABLED", "").strip().lower() in {"1", "true", "yes", "on"}


def _protected(archives, retained_ids):
    known = {}
    protected = set()
    parent_by_id = {}
    for rows in archives.values():
        if not isinstance(rows, list):
            raise ValueError("Report archive must be a list")
        seen_series = set()
        for row in rows:
            run_id = row.get("run_id")
            if not run_id:
                continue
            known[run_id] = row
            series = row.get("report_series_id") or run_id
            pending = row.get("revalidation_required") or row.get("report_state") == "PROVISIONAL"
            if series not in seen_series and pending:
                protected.add(run_id)
            seen_series.add(series)
            if row.get("supersedes_run_id"):
                parent_by_id[run_id] = row["supersedes_run_id"]
    pending_ids = list(retained_ids | protected)
    while pending_ids:
        parent = parent_by_id.get(pending_ids.pop())
        if parent and parent not in protected:
            protected.add(parent)
            pending_ids.append(parent)
    return known, protected


def prune(*, storage=None, now=None, source="report_scheduler"):
    if not enabled():
        return {"state": "DISABLED", "removed": {}}
    storage = storage or get_storage_service()
    if not storage_references.authoritative_postgres(storage):
        return {"state": "DISABLED_NO_AUTHORITATIVE_DATABASE", "removed": {}}
    with closing(storage._conn()) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", (JOB_LOCK_ID,))
            if not cur.fetchone()[0]:
                return {"state": "DEFERRED_BUSY", "removed": {}}
        now = now or datetime.now(timezone.utc)
        if source != MAINTENANCE_SOURCE and _maintenance_is_current(storage, now):
            return {"state": "NOT_DUE", "source": MAINTENANCE_SOURCE, "removed": {}}
        before = _database_bytes(storage)
        result = _prune_runs(storage, now)
        result["summaries"] = _prune_summaries(storage, now)
        result["public_reports"] = prune_expired_public_reports(storage=storage, now=now)
        result["public_files"] = prune_expired_public_files(storage=storage, now=now)
        result["database_bytes_before"] = before
        result["database_bytes_after"] = _database_bytes(storage)
        result["completed_at"] = now.isoformat()
        result["source"] = source
        storage.write_json(RECEIPT_KEY, result)
        return result


def _maintenance_is_current(storage, now):
    receipt = storage.read_json(RECEIPT_KEY, {})
    if receipt.get("source") != MAINTENANCE_SOURCE or receipt.get("state") != "COMPLETED":
        return False
    completed = report_time(receipt.get("completed_at"))
    return completed is not None and timedelta(0) <= now - completed < MAINTENANCE_FRESHNESS


def _database_bytes(storage):
    with closing(storage._conn()) as conn, conn, conn.cursor() as cur:
        cur.execute("SELECT pg_database_size(current_database())")
        return cur.fetchone()[0]


def _prune_summaries(storage, now):
    with closing(storage._conn()) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout = '2s'")
        cur.execute("SET LOCAL statement_timeout = '10s'")
        cur.execute("""WITH expired AS (
                       SELECT name FROM app_kv_store
                       WHERE starts_with(name, %s) AND name ~ %s AND updated_at::timestamptz <= %s
                       ORDER BY name LIMIT %s FOR UPDATE SKIP LOCKED
                   )
                   DELETE FROM app_kv_store AS stored USING expired WHERE stored.name=expired.name
                   RETURNING pg_column_size(stored.payload)""",
                    (SUMMARY_PREFIX,
                     r'^market_intelligence/summaries/[A-Za-z0-9_.-]+[.]json$', now - REPORT_LIFETIME, BATCH_LIMIT))
        sizes = cur.fetchall()
    return {"removed": len(sizes), "deleted_value_bytes": sum(size for size, in sizes),
            "batch_limit_reached": len(sizes) == BATCH_LIMIT}


def _prune_runs(storage, now):
    removed = {}
    deleted_value_bytes = 0
    conn = storage._conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_ID,))
            if not cur.fetchone()[0]:
                return {"state": "DEFERRED_BUSY", "removed": {}}
            cur.execute("SET LOCAL lock_timeout = '2s'")
            cur.execute("SET LOCAL statement_timeout = '20s'")
            cur.execute(
                """SELECT name, updated_at FROM app_kv_store
                   WHERE name LIKE ANY(%s)
                   ORDER BY name DESC""",
                ([prefix + "%" for prefix in RUN_PREFIXES],),
            )
            rows = cur.fetchall()
            groups = [[(key, at) for key, at in rows if key.startswith(prefix)] for prefix in RUN_PREFIXES]
            if not groups[0] and len(groups[1]) <= KEEP:
                return {"state": "COMPLETED", "retention_hours": RETENTION_HOURS, "removed": removed}

            cur.execute(
                """WITH stored AS MATERIALIZED (
                       SELECT name, CASE WHEN pg_input_is_valid(payload, 'jsonb') THEN payload::jsonb END AS d
                       FROM app_kv_store WHERE name=ANY(%s)
                   ), documents AS (
                       SELECT name,
                              CASE WHEN d ? '__storage_fields_v1__'
                                   THEN d#>'{__storage_fields_v1__,document}' ELSE d END AS d,
                              COALESCE((d#>'{__storage_fields_v1__,fields}') ? 'report_document', false)
                                  AS shared_report_document
                       FROM stored
                   )
                   SELECT name, jsonb_build_object(
                       'created_at', d->'created_at', 'report_state', d#>'{report_status,state}',
                       'gate', d#>'{final_release_gate,ok}', 'published', d#>'{persistence,ok}',
                       'requires_gate', d ? 'report_document' OR shared_report_document,
                       'analysis_aborted', d->'analysis_aborted', 'test_run', d->'test_run',
                       'trigger', d->'trigger', 'supersedes_run_id', d#>'{report_revision,supersedes_run_id}')
                   FROM documents WHERE d IS NOT NULL""",
                ([key for key, _ in groups[0]],),
            )
            status = dict(cur.fetchall())
            lock_keys = set(ARCHIVE_KEYS + LATEST_KEYS)
            for key, _ in rows:
                lock_keys.add(key)
                lock_keys.update(storage_references.dependent_aliases(key))
            storage._lock_shared_keys(cur, lock_keys)
            cur.execute(
                "SELECT name, payload FROM app_kv_store WHERE name=ANY(%s) ORDER BY name FOR UPDATE",
                (list(ARCHIVE_KEYS),),
            )
            archives = {
                key: _load_json_document(key, raw, storage=storage, connection=conn)
                for key, raw in cur.fetchall()
            }
            cur.execute(
                """SELECT name, payload::jsonb->>'run_id',
                          payload::jsonb->%s->>'key'
                   FROM app_kv_store WHERE name=ANY(%s) ORDER BY name FOR UPDATE""",
                (storage_references.REFERENCE, list(LATEST_KEYS)),
            )
            active = {
                reference or f"{key.split('/')[0]}/runs/{run_id}.json"
                for key, run_id, reference in cur.fetchall()
                if reference or run_id
            }
            known, _ = _protected(archives, set())
            complete = []
            detached = []
            for key, at in groups[0]:
                run_id = PurePosixPath(key).stem
                canonical = status.get(key)
                if canonical is None:
                    continue
                indexed = known.get(run_id)
                entry = {**(indexed or {}), **{k: v for k, v in canonical.items() if v is not None}}
                created_date = str(entry.get("created_at") or at)[:10]
                if (created_date >= FINAL_GATE_DATE and canonical.get("requires_gate")
                        and canonical.get("gate") is None):
                    continue
                if canonical.get("gate") is False:
                    entry["report_state"] = "FAILED_VALIDATION"
                if indexed is None:
                    if canonical.get("published") is not True or entry.get("report_state") == "PROVISIONAL":
                        continue
                    detached.append({**entry, "run_id": run_id})
                complete.append((key, at, entry))
            complete.sort(key=lambda row: (row[2].get("created_at") or row[1], row[0]))
            retained = {key for key, at, entry in complete
                        if not report_expired(report_time(entry.get("created_at")) or at, now=now)
                        or entry.get("report_state") == "IN_PROGRESS"}
            retained_ids = {PurePosixPath(key).stem for key in retained}
            retained_ids.update(PurePosixPath(key).stem for key in active if key.startswith(RUN_PREFIXES[0]))
            _, protected = _protected({**archives, "detached": detached}, retained_ids)
            candidates = [(key, at) for key, at, _ in complete if key not in retained] + groups[1][KEEP:]
            deleted_reports = set()
            for key, at in candidates:
                if sum(removed.values()) >= BATCH_LIMIT:
                    break
                report = key.startswith(RUN_PREFIXES[0])
                run_id = PurePosixPath(key).stem
                if key in active or (report and run_id in protected):
                    continue
                cur.execute("SELECT 1 FROM app_kv_store WHERE name=%s AND updated_at=%s FOR UPDATE", (key, at))
                if cur.fetchone() is None:
                    continue
                aliases = storage_references.dependent_aliases(key)
                materialized = {
                    alias: _load_json_document(alias, raw, storage=storage, connection=conn)
                    for alias, raw, _ in storage._locked_aliases(cur, key, aliases)
                }
                marker = {}
                if report and run_id in known:
                    from learning_observation_engine import _compact_run_for_baseline

                    cur.execute("SELECT payload FROM app_kv_store WHERE name=%s", (key,))
                    run = _load_json_document(key, cur.fetchone()[0], storage=storage, connection=conn)
                    marker["learning_baseline"] = _compact_run_for_baseline(run, remaining_signals=1500)
                materialized[storage_references.retired_report_run_key(key)] = marker
                storage._write_shared_rows(cur, materialized)
                cur.execute("DELETE FROM app_kv_store WHERE name=%s RETURNING pg_column_size(payload)", (key,))
                size, = cur.fetchone()
                deleted_value_bytes += size
                group = key.split("/")[0]
                removed[group] = removed.get(group, 0) + cur.rowcount
                if report:
                    deleted_reports.add(run_id)
            if deleted_reports:
                updated_archives = {
                    key: [{**entry, "run_details_retired": True}
                          if entry.get("run_id") in deleted_reports else entry for entry in archive]
                    for key, archive in archives.items()
                }
                mirror_key, source_key = ARCHIVE_KEYS
                if (storage_references.references_enabled(storage)
                        and source_key in updated_archives and mirror_key in updated_archives
                        and json.dumps(updated_archives[source_key], ensure_ascii=False, default=str)
                        == json.dumps(updated_archives[mirror_key], ensure_ascii=False, default=str)):
                    # Keep exact shared archives shared after retirement. A
                    # distinct legacy mirror retains its own complete history.
                    updated_archives[mirror_key] = storage_references.reference(
                        source_key, updated_archives[source_key])
                storage._write_shared_rows(cur, updated_archives)
    finally:
        conn.close()
    return {"state": "COMPLETED", "retention_hours": RETENTION_HOURS, "removed": removed,
            "deleted_value_bytes": deleted_value_bytes, "unreadable_runs_preserved": len(groups[0]) - len(status),
            "batch_limit_reached": sum(removed.values()) == BATCH_LIMIT}
