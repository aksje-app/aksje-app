"""One-shot unattended scheduler entry point for Render Cron Jobs.

This process has no Streamlit or login dependency. It records a durable
heartbeat, repairs public reports independently, and then runs the coordinated
due-job check. A report-repair failure can never suppress a scheduled scan.
"""
from __future__ import annotations

import json
import logging
import os
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

# Must be set before durable_runtime imports StorageService.  This enables the
# scheduler-only protection against deserializing historical multi-hundred-MB
# repository monoliths into Python memory.
os.environ.setdefault("AI_RUNTIME_ROLE", "scheduler")

from durable_runtime import read_json, write_json
from runtime_breadcrumbs import mark_breadcrumb
from storage_architecture import runtime_data_path
from runtime_dependencies import assert_runtime_dependencies

STATE_KEY = "scheduler/unattended_state.json"
STATE_PATH = runtime_data_path("scheduler", "unattended_state.json")
RECOVERY_PATH = runtime_data_path("scheduler", "unattended_recovery.json")


def _configure_headless_logging() -> None:
    """Keep expected Streamlit bare-mode warnings out of cron diagnostics."""
    for name in (
        "streamlit.runtime.scriptrunner_utils.script_run_context",
        "streamlit.runtime.state.session_state_proxy",
    ):
        logging.getLogger(name).setLevel(logging.ERROR)
    # Some Streamlit imports reset their logger levels after startup.  A record
    # factory is stable for the lifetime of this headless process and only
    # demotes the two known, harmless bare-mode warnings; real warnings remain.
    if not getattr(logging, "_ai_headless_record_factory_installed", False):
        original_factory = logging.getLogRecordFactory()

        def _headless_record_factory(*args, **kwargs):
            record = original_factory(*args, **kwargs)
            if (
                str(record.name).startswith("streamlit.runtime.")
                and (
                    "missing ScriptRunContext" in record.getMessage()
                    or "Session state does not function" in record.getMessage()
                )
            ):
                record.levelno = logging.DEBUG
                record.levelname = "DEBUG"
            return record

        logging.setLogRecordFactory(_headless_record_factory)
        logging._ai_headless_record_factory_installed = True


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _phase_timing(state: dict[str, Any], name: str):
    started = time.monotonic()
    try:
        yield
    finally:
        state.setdefault("phase_seconds", {})[name] = round(time.monotonic() - started, 3)


def _save(state: dict[str, Any]) -> dict[str, Any]:
    from services.restart_io_metrics import snapshot as restart_io_snapshot
    state['restart_io'] = restart_io_snapshot()
    last_error: Exception | None = None
    retry_delays = (1.0, 2.0, 4.0, 8.0, 15.0)
    for attempt in range(1, len(retry_delays) + 2):
        try:
            write_json(STATE_KEY, STATE_PATH, state)
            state["persistence_receipt"] = {
                "state": "PERSISTED", "attempts": attempt, "at": _now(),
            }
            return state
        except Exception as exc:
            last_error = exc
            if attempt <= len(retry_delays):
                time.sleep(retry_delays[attempt - 1])
    # A final status write must not turn otherwise completed work into an
    # untraceable status-1 crash during a short PostgreSQL recovery.  Keep a
    # local recovery receipt which the next healthy cron republishes.
    receipt = {
        "state": "PENDING_DATABASE_REPLAY", "at": _now(),
        "error": f"{type(last_error).__name__}: {str(last_error)[:1000]}",
        "payload": state,
    }
    RECOVERY_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = RECOVERY_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(temp, RECOVERY_PATH)
    state["persistence_receipt"] = {
        "state": "PENDING_DATABASE_REPLAY", "attempts": len(retry_delays) + 1,
        "at": receipt["at"], "error": receipt["error"],
    }
    return state


def _database_preflight(attempts: int = 3) -> dict[str, Any]:
    """Require consecutive healthy probes before analyses or trades begin."""
    from services.storage_service import get_storage_service
    checks: list[dict[str, Any]] = []
    for attempt in range(1, max(2, int(attempts)) + 1):
        health = get_storage_service().health().to_dict()
        production_database_required = bool(os.getenv("DATABASE_URL", "").strip())
        probe_ok = bool(health.get("ok")) and (
            not production_database_required or str(health.get("backend") or "").lower() == "postgres"
        )
        checks.append({"attempt": attempt, "ok": probe_ok, "backend": health.get("backend"), "message": str(health.get("message") or "")[:500]})
        if not probe_ok:
            return {"state": "DEFERRED_DATABASE", "ready": False, "checks": checks}
        if attempt < attempts:
            time.sleep(1.0)
    return {"state": "READY", "ready": True, "checks": checks}


def _replay_recovery_receipt() -> dict[str, Any]:
    if not RECOVERY_PATH.is_file():
        return {"state": "NOT_NEEDED"}
    try:
        receipt = json.loads(RECOVERY_PATH.read_text(encoding="utf-8"))
        payload = receipt.get("payload") if isinstance(receipt, dict) else None
        if isinstance(payload, dict):
            write_json(STATE_KEY, STATE_PATH, payload)
        RECOVERY_PATH.unlink(missing_ok=True)
        return {"state": "REPLAYED", "original_at": receipt.get("at") if isinstance(receipt, dict) else ""}
    except Exception as exc:
        return {"state": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:500]}"}




def _exception_chain_text(exc: Exception | str) -> str:
    """Flatten an exception chain so wrapped PostgreSQL recovery stays classifiable."""
    if not isinstance(exc, BaseException):
        return str(exc or "").lower()
    parts: list[str] = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}: {current}")
        current = current.__cause__ or current.__context__
    return " | ".join(parts).lower()


def _is_transient_storage_error(exc: Exception | str) -> bool:
    text = _exception_chain_text(exc)
    markers = (
        "recovery mode", "not yet accepting connections", "consistent recovery",
        "database system is in recovery", "database system is not yet accepting",
        "connection reset", "connection refused", "server closed the connection",
        "terminating connection", "storageunavailableerror", "could not connect",
        "connection to server",
    )
    return any(marker in text for marker in markers)


def _scanner_failure_state(exc: Exception) -> dict[str, Any]:
    """Report storage-finalization failures without pretending analysis failed."""
    result: dict[str, Any] = {
        "state": "FAILED",
        "execution_mode": "SEQUENTIAL_SHARED_2GB_SCHEDULER",
        "error": f"{type(exc).__name__}: {str(exc)[:500]}",
    }
    checkpoint: dict[str, Any] = {}
    try:
        from paper_scanner_runtime import load_scanner_status, load_scanner_checkpoint
        scanner_status = dict(load_scanner_status() or {})
        checkpoint = dict(load_scanner_checkpoint() or {})
    except Exception:
        # PostgreSQL may be in recovery precisely while we are classifying the
        # failure. The local files are diagnostic mirrors from the last
        # successful durable write and may be read only for classification;
        # they are never used as authoritative trading state.
        scanner_status = {}
        try:
            from paper_scanner_runtime import PAPER_SCANNER_STATUS_PATH, PAPER_SCANNER_CHECKPOINT_PATH
            if PAPER_SCANNER_STATUS_PATH.is_file():
                scanner_status = dict(json.loads(PAPER_SCANNER_STATUS_PATH.read_text(encoding="utf-8")) or {})
            if PAPER_SCANNER_CHECKPOINT_PATH.is_file():
                checkpoint = dict(json.loads(PAPER_SCANNER_CHECKPOINT_PATH.read_text(encoding="utf-8")) or {})
        except Exception:
            checkpoint = {}
    processed = int(scanner_status.get("tickers_processed") or checkpoint.get("next_index") or 0)
    total = int(scanner_status.get("tickers_total") or len(checkpoint.get("tickers") or []) or 0)
    phase = str(scanner_status.get("phase") or checkpoint.get("phase") or "").upper()
    result.update({
        "scan_run_id": str(scanner_status.get("scan_run_id") or ""),
        "tickers_processed": processed,
        "tickers_total": total,
        "phase": phase,
    })
    if _is_transient_storage_error(exc):
        if total > 0 and processed >= total:
            result["state"] = "FINALIZATION_PENDING_STORAGE"
            result["analysis_completed"] = True
            result["recovery_action"] = "Neste cron gjenopptar sluttbehandling uten ny tickeranalyse."
        else:
            result["state"] = "DEFERRED_DATABASE"
            result["analysis_completed"] = False
            result["recovery_action"] = "Neste cron fortsetter fra siste autoritative checkpoint når PostgreSQL er skriveklar."
    return result


def _derive_overall_state(state: dict[str, Any]) -> str:
    """Derive a truthful cron result from critical and maintenance subsystems."""
    current = str(state.get("state") or "")
    if current in {"FAILED", "BLOCKED_DEPLOY_MISMATCH", "DEFERRED_DATABASE"}:
        return current
    scanner = str((state.get("paper_scanner") or {}).get("state") or "")
    if scanner == "PARTIAL_CHECKPOINT":
        return "PARTIAL_CHECKPOINT"
    if scanner == "FINALIZATION_PENDING_STORAGE":
        return "DEGRADED_STORAGE"
    if scanner == "DEFERRED_DATABASE":
        return "DEFERRED_DATABASE"
    if scanner in {"FAILED", "FAILED_STORAGE"}:
        return "FAILED"
    warnings = []
    for key, field in (
        ("super_portfolio", "state"),
        ("quality_valuation_schedule", "state"),
        ("learning_observation_maintenance", "status"),
        ("restart_storage_encoding", "status"),
        ("norway_primary_news_probe", "status"),
        ("report_repair", "state"),
        ("report_revalidation", "state"),
        ("report_run_retention", "state"),
        ("storage_retention", "state"),
        ("report_delivery_retry", "state"),
        ("required_reports", "state"),
        ("portfolio_ui_snapshots", "status"),
    ):
        value = str((state.get(key) or {}).get(field) or "").upper()
        if value in {"FAILED", "BLOCKED_DATABASE"}:
            warnings.append(f"{key}:{value}")
    state["degraded_components"] = warnings
    return "COMPLETED_WITH_WARNINGS" if warnings else "COMPLETED"


def _production_closure_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    """Compact live acceptance evidence emitted on every cron."""
    retention = dict(state.get("storage_retention") or {})
    scanner = dict(state.get("paper_scanner") or {})
    safe_receipt=True
    if retention.get('policy')=='PRESERVE_ALL_HISTORY':
        from services.safe_database_maintenance import receipt_ok
        safe_receipt=receipt_ok(retention)
    checks = {
        "database_preflight": bool((state.get("database_preflight") or {}).get("ready")),
        "runtime_identity": bool((state.get("runtime_alignment") or {}).get("aligned")),
        "cluster_identity": bool((state.get("cluster_alignment") or {}).get("aligned")),
        "retention_apply_requested": retention.get("apply_requested") is True,
        "retention_effective": retention.get("apply_enabled") is True and str(retention.get("state") or "") in {"PARTIAL", "COMPLETED"} and safe_receipt,
        "scanner_not_failed": str(scanner.get("state") or "") not in {"FAILED", "FAILED_STORAGE"},
        "no_unresolved_storage_finalization": str(scanner.get("state") or "") != "FINALIZATION_PENDING_STORAGE",
        "no_degraded_components": not list(state.get("degraded_components") or []),
    }
    blockers = [name for name, ok in checks.items() if not ok]
    return {
        "state": "CRON_ACCEPTED" if not blockers else "CRON_NOT_ACCEPTED",
        "checks": checks,
        "blockers": blockers,
        "note": "Produksjonsstatus krever i tillegg komplett 08:00/14:00/22:00-sekvens og leveringsbevis.",
    }

def load_unattended_state() -> dict[str, Any]:
    value = read_json(STATE_KEY, STATE_PATH, {})
    return dict(value) if isinstance(value, dict) else {}


def _notify_failure_once(state: dict[str, Any], error: str) -> None:
    from notifier import send_pushover_alert

    fingerprint = str(error or "ukjent feil")[:240]
    previous = load_unattended_state()
    if previous.get("last_failure_fingerprint") == fingerprint:
        state["failure_notification"] = "DUPLIKAT_HOPPET_OVER"
        return
    ok, detail = send_pushover_alert(
        "Den automatiske rapportkontrollen feilet. Åpne Drift/Planlegger for detaljer.\n"
        f"Feil: {fingerprint}",
        title="⚠️ Planlagt rapport feilet",
    )
    state["failure_notification"] = "SENDT" if ok else f"FEILET: {detail or 'ukjent feil'}"
    state["last_failure_fingerprint"] = fingerprint


def _maintenance_due(previous: dict[str, Any], key: str, *, default_minutes: int) -> bool:
    raw = str((previous.get(key) or {}).get("completed_at") or "").strip()
    if not raw:
        return True
    try:
        last = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        interval = max(5, int(os.getenv("REPORT_MAINTENANCE_INTERVAL_MINUTES", str(default_minutes)) or default_minutes))
        return (datetime.now(timezone.utc) - last.astimezone(timezone.utc)).total_seconds() >= interval * 60
    except Exception:
        return True


def _repair_public_reports() -> dict[str, Any]:
    """Bounded artifact repair; its failure cannot prevent checking due jobs."""
    try:
        from market_intelligence import restore_public_reports
        return {"state": "COMPLETED", "completed_at": _now(),
                "restored": int(restore_public_reports(limit=25) or 0)}
    except Exception as exc:
        return {"state": "FAILED", "completed_at": _now(), "error": str(exc)[:500]}


def _run_once_locked() -> dict[str, Any]:
    _configure_headless_logging()
    from services.restart_io_metrics import reset as reset_restart_io
    reset_restart_io()
    from runtime_identity import publish_runtime_identity, validate_cluster_alignment, validate_expected_runtime
    started = _now()
    previous = load_unattended_state()
    state: dict[str, Any] = {
        "state": "RUNNING",
        "started_at": started,
        "completed_at": None,
        "scheduler": {},
        "report_test_mode": {},
        "quality_valuation_schedule": {},
        "currency_alerts": {},
        "retired_module_cleanup": {},
        "learning_observation_maintenance": {},
        "restart_storage_encoding": {},
        "norway_primary_news_probe": {},
        "report_repair": {},
        "report_revalidation": {},
        "error": "",
        "process": "scheduled_runner",
        "last_failure_fingerprint": previous.get("last_failure_fingerprint", ""),
        "memory_observations": [],
    }
    from runtime_memory import memory_guard
    def _mem(label: str, *, stop: bool = True):
        mark_breadcrumb(label, component="scheduled_runner")
        observation = memory_guard(label, raise_on_pressure=False)
        state["memory_observations"].append(observation)
        if stop and observation.get("pressure"):
            state.update({"state":"MEMORY_DEFERRED","completed_at":_now(),"error":f"Memory soft limit reached before {label}: {observation.get('observed_mb')} MB"})
            _save(state)
            from runtime_memory import MemoryPressureError
            raise MemoryPressureError(state["error"])
        return observation
    _mem("scheduler:start", stop=False)
    _save(state)

    state["database_preflight"] = _database_preflight()
    if not state["database_preflight"].get("ready"):
        state.update({
            "state": "DEFERRED_DATABASE", "completed_at": _now(),
            "error": "PostgreSQL er ikke stabilt skriveklar; hele kjøringen er utsatt uten analyse eller handel.",
        })
        return _save(state)
    state["database_recovery_replay"] = _replay_recovery_receipt()

    state["runtime_identity"] = publish_runtime_identity("report_scheduler")
    aligned, alignment_reason = validate_expected_runtime()
    state["runtime_alignment"] = {"aligned": aligned, "reason": alignment_reason}
    if not aligned:
        state["state"] = "FAILED"
        state["error"] = alignment_reason
        state["completed_at"] = _now()
        _notify_failure_once(state, alignment_reason)
        return _save(state)
    cluster_aligned, cluster_reason = validate_cluster_alignment("report_scheduler", ("web",))
    state["cluster_alignment"] = {"aligned": cluster_aligned, "reason": cluster_reason}
    if not cluster_aligned:
        state["state"] = "BLOCKED_DEPLOY_MISMATCH"
        state["error"] = cluster_reason
        state["completed_at"] = _now()
        _notify_failure_once(state, cluster_reason)
        return _save(state)

    # Explicitly enabled only after all readers understand the versioned codec.
    # This changes storage bytes under the bundle lock, never financial events.
    try:
        if _mem('scheduler:restart_storage_encoding',stop=False).get('pressure'):
            state['restart_storage_encoding']={'status':'DEFERRED_MEMORY','financial_state_changed':False}
        else:
            from services.restart_storage_maintenance import run_restart_storage_maintenance
            state['restart_storage_encoding']=run_restart_storage_maintenance()
    except Exception as exc:
        state['restart_storage_encoding']={'status':'FAILED','error':f'{type(exc).__name__}: {str(exc)[:400]}','financial_state_changed':False}

    try:
        if _mem('scheduler:restart_payload_archive',stop=False).get('pressure'):
            state['restart_payload_archive']={'status':'DEFERRED_MEMORY','financial_state_changed':False}
        else:
            from services.restart_payload_archive_migration import run as run_payload_archive
            state['restart_payload_archive']=run_payload_archive()
    except Exception as exc:
        state['restart_payload_archive']={'status':'FAILED','error':f'{type(exc).__name__}: {str(exc)[:400]}','financial_state_changed':False}

    try:
        state["runtime_dependencies"] = assert_runtime_dependencies()
    except Exception as exc:
        state["state"] = "FAILED"
        state["error"] = str(exc)[:1000]
        state["completed_at"] = _now()
        _notify_failure_once(state, state["error"])

        return _save(state)

    try:
        from parameter_integrity import verify_parameter_integrity
        state["parameter_integrity"] = verify_parameter_integrity(notify=True)
    except Exception as exc:
        state["parameter_integrity"] = {"status": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:500]}"}

    # Prepare a bounded quality/valuation observation before each fixed report.
    # Its windows close 15 minutes before 08/14/22 so this optional shadow work
    # cannot delay a mandatory report. Partial provider coverage is published
    # transparently and never creates a trade.
    try:
        from runtime_memory import release_process_memory
        release_process_memory("scheduled_runner:before_quality_valuation")
        from quality_valuation_schedule import run_due_scheduled_screen
        mark_breadcrumb("scheduler:quality_valuation:before", component="scheduled_runner")
        state["quality_valuation_schedule"] = dict(run_due_scheduled_screen() or {})
        mark_breadcrumb(
            "scheduler:quality_valuation:after", component="scheduled_runner",
            detail={"state": state["quality_valuation_schedule"].get("state"),
                    "completed": state["quality_valuation_schedule"].get("completed")},
        )
    except Exception as exc:
        state["quality_valuation_schedule"] = {
            "state": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:500]}"
        }

    _mem("scheduler:before_due_jobs")

    # The due-job check is the primary purpose of this process and must run
    # before report repair, revalidation or other maintenance can consume the
    # cron execution window.
    try:
        from runtime_safety import scheduler_allowed
        scheduler_enabled, scheduler_reason = scheduler_allowed()
        state["scheduler_configuration"] = {
            "enabled": bool(scheduler_enabled), "reason": scheduler_reason,
            "execution_mode": "AUTHORITATIVE_UNATTENDED_CRON",
        }
        if not scheduler_enabled:
            raise RuntimeError(f"Autonomi-planleggeren er ikke aktivert for cron: {scheduler_reason}")
        from scheduler_background import run_scheduler_cycle
        mark_breadcrumb("scheduler:due_jobs:run_scheduler_cycle:before", component="scheduled_runner")

        # Claim only the short report-scheduler section with the scheduler
        # advisory lock.  Paper scanning has its own lock and may take several
        # minutes; holding the report lock around that work previously made a
        # due 08/14/22 report wait for the following cron cycle.
        with _phase_timing(state, "due_reports"):
            scheduler = dict(run_scheduler_cycle(authoritative_unattended=True, already_coordinated=False) or {})
        mark_breadcrumb("scheduler:due_jobs:run_scheduler_cycle:after", component="scheduled_runner", detail={"runs": scheduler.get("runs"), "state": scheduler.get("state")})
        scheduler["execution_mode"] = "AUTHORITATIVE_UNATTENDED_CRON"
        state["scheduler"] = scheduler
        try:
            from market_intelligence import scheduler_health_snapshot
            state["scheduler_health"] = dict(scheduler_health_snapshot() or {})
        except Exception as health_exc:
            state["scheduler_health"] = {"state": "UNAVAILABLE", "error": str(health_exc)[:500]}
        if scheduler.get("state") == "ERROR":
            raise RuntimeError(str(scheduler.get("error") or "Planlegger feilet uten feildetalj"))
        state["state"] = "COMPLETED"
    except Exception as exc:
        state["state"] = "FAILED"
        state["error"] = str(exc)[:1000]
        _notify_failure_once(state, state["error"])

    _mem("scheduler:after_due_jobs")

    try:
        from services.restart_payload_archive import status as payload_archive_status
        from services.report_cycle_acceptance import status as report_cycle_status
        state['report_cycle_acceptance'] = report_cycle_status(archive_status=payload_archive_status())
    except Exception as exc:
        state['report_cycle_acceptance'] = {'status': 'MONITOR_UNAVAILABLE', 'error_type': type(exc).__name__, 'financial_state_changed': False}

    # The bounded acceptance mode runs only when no ordinary report was claimed
    # in this cron cycle. It uses the same report execution lock. Any positions
    # created are isolated LEARNING_ONLY observations; real trading is impossible.
    try:
        if state.get("state") == "COMPLETED" and int((state.get("scheduler") or {}).get("runs") or 0) == 0:
            from report_test_mode import run_due_report_test
            with _phase_timing(state, "report_test_mode"):
                state["report_test_mode"] = dict(run_due_report_test() or {})
        else:
            state["report_test_mode"] = {"run_state": "SKIPPED_ORDINARY_REPORT"}
    except Exception as exc:
        state["report_test_mode"] = {"run_state": "FAILED", "error": str(exc)[:500]}

    _mem("scheduler:after_report_test")

    # RC16.32k: Cron and web share one durable SP execution lease. A finite
    # Render Cron must execute a due job itself before exiting; it must never
    # leave an orphan subprocess. A live web-owned job is only observed here.
    try:
        from super_portfolio_jobs import run_or_resume_scheduled_job
        _mem("scheduler:super_portfolio:before")
        with _phase_timing(state, "super_portfolio"):
            state["super_portfolio"] = dict(run_or_resume_scheduled_job() or {})
        _mem("scheduler:super_portfolio:after")
    except Exception as exc:
        state["super_portfolio"] = {"state": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:500]}"}

    # Independent bounded Fresh Trend follow-up. The fifteen-minute cron checks a
    # durable 15-minute lease and refreshes only 8-12 active candidates.
    try:
        from fresh_trend_monitor import run_due_monitor
        with _phase_timing(state, "fresh_trend_monitor"):
            state["fresh_trend_monitor"] = dict(run_due_monitor(notify=True) or {})
    except Exception as exc:
        state["fresh_trend_monitor"] = {"state": "FAILED", "error": str(exc)[:500]}

    try:
        from autonomy_stop_watch import run_due_autonomy_stop_watch
        with _phase_timing(state, "autonomy_stop_watch"):
            state["autonomy_stop_watch"] = dict(run_due_autonomy_stop_watch() or {})
    except Exception as exc:
        state["autonomy_stop_watch"] = {"state": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}

    # Retry only delivery artifacts from an already stored run. Market scan,
    # Autonomy and learning are never repeated by this step.
    try:
        from market_intelligence import retry_pending_required_report_deliveries
        with _phase_timing(state, "report_delivery_retry"):
            state["report_delivery_retry"] = dict(retry_pending_required_report_deliveries() or {})
    except Exception as exc:
        state["report_delivery_retry"] = {"state": "FAILED", "error": str(exc)[:500]}

    # A Paper trade is never repeated here. Only a previously persisted BUY/SELL
    # notification receipt is retried, with the notifier's durable fingerprint
    # preventing duplicate delivery after an uncertain network response.
    try:
        from notifier import retry_pending_trade_notifications
        with _phase_timing(state, "paper_trade_notification_retry"):
            state["paper_trade_notification_retry"] = dict(retry_pending_trade_notifications(limit=10) or {})
    except Exception as exc:
        state["paper_trade_notification_retry"] = {"state": "FAILED", "error": str(exc)[:500]}

    # Required-report accounting is independent of report generation. It can
    # warn about a missing report even when the report pipeline itself failed.
    try:
        from market_intelligence import notify_overdue_required_reports
        with _phase_timing(state, "required_report_watchdog"):
            state["required_reports"] = dict(notify_overdue_required_reports() or {})
    except Exception as exc:
        state["required_reports"] = {"state": "FAILED", "error": str(exc)[:500]}

    _mem("scheduler:before_currency_alerts")

    # Currency alerts share the durable fifteen-minute Render cron. They run
    # independently of report due-times, market hours and user login.
    try:
        from currency_alert_service import run_currency_alert_checks

        with _phase_timing(state, "currency_alerts"):
            fx_rows = list(run_currency_alert_checks(force=False, source="scheduled_cron") or [])
        fx_errors = [row for row in fx_rows if row.get("status") == "error"]
        state["currency_alerts"] = {
            "state": "DEGRADED" if fx_errors else "COMPLETED",
            "checked": len(fx_rows),
            "sent": sum(1 for row in fx_rows if row.get("sent")),
            "errors": [str(row.get("error") or "")[:240] for row in fx_errors],
        }
    except Exception as exc:
        # A provider failure must be visible, but must not suppress scheduled reports.
        state["currency_alerts"] = {"state": "FAILED", "error": str(exc)[:500]}

    # Informational market dashboard refresh; never changes order execution.
    try:
        from market_health_collector import collect as collect_market_health
        from durable_runtime import read_json as read_market_json, write_json as write_market_json
        from storage_architecture import runtime_data_path
        mh_key = "market_health/latest.json"
        mh_path = runtime_data_path("market_health", "latest.json")
        mh_previous = read_market_json(mh_key, mh_path, {}) or {}
        from datetime import datetime as mh_datetime, timezone as mh_timezone, timedelta as mh_timedelta
        mh_last = str((mh_previous.get("collection_status") or {}).get("at") or "")
        try:
            mh_since = mh_datetime.fromisoformat(mh_last.replace("Z", "+00:00"))
        except ValueError:
            mh_since = None
        if (mh_since and mh_since.tzinfo and mh_datetime.now(mh_timezone.utc) - mh_since < mh_timedelta(hours=4) and (mh_previous.get("collection_status") or {}).get("history_schema") == 2 and (mh_previous.get("collection_status") or {}).get("source_schema") == 5):
            state["market_health"] = {"state": "NOT_DUE", "last_checked": mh_last, "cadence": "4h daily bars"}
            from market_health_vix_intraday import update_vix_intraday
            from market_health_intraday import update_intraday
            mh_live = update_intraday(update_vix_intraday(mh_previous))
            if mh_live != mh_previous:
                write_market_json(mh_key, mh_path, mh_live)
        else:
            mh_result = collect_market_health(mh_previous)
            mh_result["breadth_backfill_status"] = mh_previous.get("breadth_backfill_status", {})
            from market_health_breadth_persist import apply_verified_backfill
            mh_result = apply_verified_backfill(mh_result, now=mh_datetime.now(mh_timezone.utc))
            from market_health_vix_intraday import update_vix_intraday
            mh_result = update_vix_intraday(mh_result)
            from market_health_intraday import update_intraday
            mh_result = update_intraday(mh_result)
            write_market_json(mh_key, mh_path, mh_result)
            state["market_health"] = mh_result.get("collection_status", {})
    except Exception as exc:
        state["market_health"] = {"state": "FAILED", "error": str(exc)[:250]}

    # One-time, narrowly scoped removal of the retired temporary vehicle module.
    # This runs before the scanner and never touches investment namespaces.
    try:
        from retired_module_cleanup import purge_retired_jeep_commander_once
        state["retired_module_cleanup"] = dict(purge_retired_jeep_commander_once() or {})
    except Exception as exc:
        state["retired_module_cleanup"] = {"state": "FAILED", "error": str(exc)[:500]}

    _mem("scheduler:before_scanner")

    # Paper scanning is intentionally owned by this 2 GiB scheduler service.
    # Reports and scanning run sequentially, never in parallel, so the already
    # allocated Standard memory can be reused without reducing ticker, market
    # or source coverage.  Paper's advisory lock remains a final duplicate-
    # execution guard during the one-time retirement of a legacy scanner cron.
    try:
        from runtime_memory import release_process_memory
        before_scan = release_process_memory("scheduled_runner:before_paper_scanner")
        # Check trading calendars before importing the heavyweight scanner.
        # Required 08/14/22 reports above are deliberately never gated.
        from market_hours import open_markets
        from market_universe import production_market_scopes
        configured_markets = tuple(production_market_scopes())
        if str(os.getenv("PRODUCTION_NORWAY_ONLY", "false")).strip().lower() in {"1", "true", "yes", "on"}:
            configured_markets = ("NORGE",)
        if open_markets(configured_markets):
            from scanner_worker import run_once as run_paper_scanner
            mark_breadcrumb("scheduler:paper_scanner:before_run_once", component="scheduled_runner")
            with _phase_timing(state, "paper_scanner"):
                trades = int(run_paper_scanner(force=False, check_currency_alerts=False) or 0)
        else:
            trades = 0
            state["paper_scanner_market_gate"] = {"state": "MARKET_CLOSED", "markets_open": []}
            mark_breadcrumb("scheduler:paper_scanner:market_closed", component="scheduled_runner")
        mark_breadcrumb("scheduler:paper_scanner:after_run_once", component="scheduled_runner", detail={"trades": trades})
        from paper_scanner_runtime import load_scanner_status
        scanner_status = dict(load_scanner_status() or {})
        state["paper_scanner"] = {
            "state": "MARKET_CLOSED" if state.get("paper_scanner_market_gate") else str(scanner_status.get("state") or "COMPLETED"),
            "execution_mode": "SEQUENTIAL_SHARED_2GB_SCHEDULER",
            "trades": trades,
            "scan_run_id": str(scanner_status.get("scan_run_id") or ""),
            "tickers_processed": int(scanner_status.get("tickers_processed") or 0),
            "tickers_total": int(scanner_status.get("tickers_total") or 0),
            "memory_before_scan": before_scan.get("after"),
            "memory": scanner_status.get("memory"),
            "memory_policy": scanner_status.get("memory_policy"),
            "memory_pressure_reason": str(scanner_status.get("memory_pressure_reason") or ""),
            "markets_open": list(scanner_status.get("markets_open") or []),
            "market_schedule": list(scanner_status.get("market_schedule") or []),
            "next_market_scan_at": scanner_status.get("next_market_scan_at"),
            "market_closed_skipped_cycles": int(scanner_status.get("market_closed_skipped_cycles") or 0),
            "estimated_full_scans_avoided": int(scanner_status.get("estimated_full_scans_avoided") or 0),
            "cooldown_started_at": scanner_status.get("cooldown_started_at"),
            "error": str(scanner_status.get("error") or "")[:500],
        }
    except Exception as exc:
        state["paper_scanner"] = _scanner_failure_state(exc)

    _mem("scheduler:after_scanner")

    # Optional jobs must not consume the final memory reserve needed for the
    # scheduler to persist its result. Never skip mandatory reports or trades.
    def _optional_memory_ready(name: str) -> bool:
        from runtime_memory import release_process_memory
        release_process_memory(f"scheduler:optional:{name}")
        observation = _mem(f"scheduler:optional:{name}", stop=False)
        if observation.get("pressure"):
            state[name] = {
                "state": "DEFERRED_MEMORY",
                "reason": "Optional work deferred to protect the 2 GiB cron",
                "memory_mb": observation.get("observed_mb"),
            }
            return False
        return True

    # Learning maintenance is non-time-critical. It intentionally runs after
    # the Paper scanner so a long observation-maintenance pass can never delay
    # a due 15-minute market scan by tens of minutes.
    try:
        from runtime_memory import release_process_memory
        release_process_memory("scheduled_runner:before_learning_observations")
        if _optional_memory_ready("learning_observation_maintenance"):
            from learning_observation_engine import run_learning_maintenance
            mark_breadcrumb("scheduler:learning_maintenance:before", component="scheduled_runner")
            with _phase_timing(state, "learning_observations"):
                state["learning_observation_maintenance"] = dict(run_learning_maintenance() or {})
            mark_breadcrumb("scheduler:learning_maintenance:after", component="scheduled_runner", detail={"status": (state.get("learning_observation_maintenance") or {}).get("status")})
    except Exception as exc:
        state["learning_observation_maintenance"] = {"status":"FAILED","error":f"{type(exc).__name__}: {str(exc)[:500]}","production_changed":False}
    try:
        from controlled_parameter_learning import learning_guard_snapshot
        with _phase_timing(state, "controlled_learning_guard"):
            state["controlled_learning_guard"] = learning_guard_snapshot(notify=True)
    except Exception as exc:
        state["controlled_learning_guard"] = {"status": "FAILED", "error": str(exc)[:500]}

    # Optional paired experiments run after trading, in a killable child.
    try:
        if _optional_memory_ready("learning_shadow"):
            from learning_shadow_scheduler import run_shadow_job
            with _phase_timing(state, "learning_shadow"):
                state["learning_shadow"] = run_shadow_job()
    except Exception as exc:
        state["learning_shadow"] = {"status": "FAILED", "error": str(exc)[:300], "production_changed": False}

    # Optional fund batch runs last in the same execution lane, below mandatory trading.
    try:
        if _optional_memory_ready("superfund"):
            from superfund_runtime import run_batch
            with _phase_timing(state, "superfund"):
                state["superfund"] = run_batch()
    except Exception as exc:
        state["superfund"] = {"state": "FAILED", "error": str(exc)[:300]}

    # Independent M/W/F ranking digest, delivery errors do not block trading.
    try:
        from superfund_runtime import send_scheduled_ranking_digest
        state["superfund_ranking_digest"] = send_scheduled_ranking_digest()
    except Exception as exc:
        state["superfund_ranking_digest"] = {"state":"FAILED","error":str(exc)[:250]}

    # Continuous daily Shadow / learning audit, sent via existing Pushover; never blocks trades.
    try:
        from services.shadow_daily_guard import send_daily_if_due
        state["shadow_daily_guard"] = send_daily_if_due()
    except Exception as exc:
        state["shadow_daily_guard"] = {"status": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}

    _mem("scheduler:after_learning")

    # Independent operational guard: report scheduling can succeed with zero
    # due jobs, so explicitly detect a stale autonomous portfolio cycle.
    try:
        from autonomous_orchestrator import operational_health_snapshot
        state["autonomy_operational_health"] = dict(operational_health_snapshot(notify=True) or {})
    except Exception as exc:
        state["autonomy_operational_health"] = {"status": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:500]}"}

    # Repair delivery artifacts, but never let this maintenance step block the
    # actual schedule check.
    if _maintenance_due(previous, "report_repair", default_minutes=360):
        state["report_repair"] = _repair_public_reports()
    else:
        state["report_repair"] = {**dict(previous.get("report_repair") or {}), "state": "NOT_DUE"}

    # Provisional reports are rerun as immutable revisions after their waiting
    # interval. Revalidation has its own budget reserve and can never block the
    # ordinary scheduler.
    if _maintenance_due(previous, "report_revalidation", default_minutes=360):
        try:
            from market_intelligence import revalidate_provisional_reports, revalidation_blackout_status

            blackout = revalidation_blackout_status()
            state["report_revalidation"] = {
                **dict(blackout if blackout.get("blocked") else revalidate_provisional_reports(limit=1) or {}),
                "completed_at": _now(),
            }
        except Exception as exc:
            state["report_revalidation"] = {"state": "FAILED", "completed_at": _now(), "error": str(exc)[:500]}
    else:
        state["report_revalidation"] = {**dict(previous.get("report_revalidation") or {}), "state": "NOT_DUE"}

    try:
        from services.report_run_retention import prune as prune_report_runs
        state["report_run_retention"] = prune_report_runs()
    except Exception as exc:
        state["report_run_retention"] = {"state": "FAILED", "error_type": type(exc).__name__}

    _mem("scheduler:before_retention")

    retention_previous = dict(previous.get("storage_retention") or {})
    retention_previous_state = str(retention_previous.get("state") or "")
    try:
        from storage_retention import retention_apply_enabled
        retention_env_enabled = bool(retention_apply_enabled())
    except Exception:
        retention_env_enabled = False
    # If Render is switched from DRY_RUN to APPLY, do not wait up to 24 hours:
    # run the first bounded delete batch on the very next cron.
    retention_just_enabled = retention_env_enabled and retention_previous.get("apply_enabled") is not True
    retention_due = (
        retention_just_enabled
        or retention_previous_state in {"PARTIAL", "FAILED", "BLOCKED_DATABASE", "DEFERRED_BUSY"}
        or _maintenance_due(previous, "storage_retention", default_minutes=1440)
    )
    if retention_due:
        try:
            from storage_retention import run_storage_retention
            state["storage_retention"] = dict(run_storage_retention() or {})
        except Exception as exc:
            state["storage_retention"] = {"state": "FAILED", "completed_at": _now(), "error": str(exc)[:500]}
    else:
        state["storage_retention"] = {**dict(previous.get("storage_retention") or {}), "schedule_state": "NOT_DUE"}

    # Exact one-time archival is separate from broad history retention.
    try:
        if _optional_memory_ready("learning_price_archive"):
            from services.learning_price_archive_batch import run_scheduled_archive
            state["learning_price_archive"] = run_scheduled_archive()
    except Exception as exc:
        state["learning_price_archive"] = {"state": "FAILED", "error_type": type(exc).__name__}

    # Bounded historical acquisition; always advisory and isolated from trades.
    try:
        if _optional_memory_ready("strategy_history"):
            from strategy_history_worker import run_once as run_strategy_history
            with _phase_timing(state, "strategy_history"):
                state["strategy_history"] = run_strategy_history()
    except Exception as exc:
        state["strategy_history"] = {"status":"FAILED","reason":str(exc)[:250]}

    try:
        if _optional_memory_ready("staged_entry_audit"):
            from staged_entry_history_audit import run_once as audit_staging
            with _phase_timing(state, "staged_entry_audit"):
                state["staged_entry_audit"] = audit_staging()
    except Exception as exc:
        state["staged_entry_audit"] = {"status":"FAILED","reason":type(exc).__name__}

    try:
        if _optional_memory_ready("portfolio_historical_optimization"):
            from portfolio_history_optimizer import run_once as optimize_history
            with _phase_timing(state, "portfolio_historical_optimization"):
                state["portfolio_historical_optimization"] = optimize_history()
    except Exception as exc:
        state["portfolio_historical_optimization"] = {"status":"FAILED","reason":type(exc).__name__}

    try:
        if _optional_memory_ready("historical_research_notifications"):
            from services.history_research_notifications import run_once as notify_history
            with _phase_timing(state, "historical_research_notifications"):
                state["historical_research_notifications"] = notify_history()
    except Exception as exc:
        state["historical_research_notifications"] = {"status":"FAILED","reason":type(exc).__name__}

    try:
        if _optional_memory_ready("superfund_historical_research"):
            from superfund_historical_research import run_once as research_fund_history
            state["superfund_historical_research"] = research_fund_history()
    except Exception as exc:
        state["superfund_historical_research"] = {"status":"FAILED","reason":str(exc)[:250]}

    # ETF backfill is isolated and bounded; mutual fund NAV is not inferred.
    try:
        if _optional_memory_ready("superfund_etf_backfill"):
            from superfund_etf_backfill import run_once as run_etf_backfill
            state["superfund_etf_backfill"] = run_etf_backfill()
    except Exception as exc:
        state["superfund_etf_backfill"] = {"status":"FAILED","reason":str(exc)[:250]}

    try:
        if _optional_memory_ready("superfund_nav_backfill"):
            from superfund_nav_backfill import run_once as run_fund_nav_backfill
            state["superfund_nav_backfill"] = run_fund_nav_backfill()
    except Exception as exc:
        state["superfund_nav_backfill"] = {"status":"FAILED","reason":str(exc)[:250]}

    try:
        if _optional_memory_ready("superfund_approved_history"):
            from superfund_approved_history_worker import run_once as approved_history
            state["superfund_approved_history"] = approved_history()
    except Exception as exc:
        state["superfund_approved_history"] = {"status":"FAILED","reason":type(exc).__name__}

    # First use of this collector is checked against three known instrument
    # identities from the existing official universe. No report/trade is run.
    try:
        if _optional_memory_ready('norway_primary_news_probe'):
            from services.norway_primary_news_probe import run_once as probe_primary_news
            with _phase_timing(state, "norway_primary_news_probe"):
                state['norway_primary_news_probe']=probe_primary_news()
        else:
            state['norway_primary_news_probe']={'status':'DEFERRED_MEMORY','financial_state_changed':False}
    except Exception as exc:
        state['norway_primary_news_probe']={'status':'FAILED','error':type(exc).__name__,'financial_state_changed':False}

    # Build UI read models outside the web process. These verified, dated
    # projections never participate in order decisions or financial mutations.
    try:
        from runtime_memory import release_process_memory
        release_process_memory('scheduler:before-ui-snapshots')
        from services.restart_ui_snapshot import publish
        with _phase_timing(state, "portfolio_ui_snapshots"):
            state['portfolio_ui_snapshots'] = publish()
        release_process_memory('scheduler:after-ui-snapshots')
    except Exception as exc:
        state['portfolio_ui_snapshots'] = {'status': 'FAILED', 'reason': type(exc).__name__}
        logging.exception('Could not publish verified portfolio UI snapshots')

    _mem("scheduler:complete", stop=False)
    state["completed_at"] = _now()
    state["state"] = _derive_overall_state(state)
    state["production_closure"] = _production_closure_snapshot(state)
    _save(state)
    return state


from resource_coordinator import coordinated
from services.restart_read_reuse import scoped


@coordinated("cron")
@scoped
def run_once() -> dict[str, Any]:
    """Run one cron cycle with a controlled memory-pressure exit."""
    try:
        return _run_once_locked()
    except Exception as exc:
        from runtime_memory import MemoryPressureError
        if not isinstance(exc, MemoryPressureError):
            raise
        try:
            state = load_unattended_state()
        except Exception:
            state = {}
        state.update({
            "state": "MEMORY_DEFERRED", "completed_at": _now(),
            "error": str(exc)[:1000], "process": "scheduled_runner",
        })
        try: _save(state)
        except Exception: pass
        return state


def main() -> int:
    _configure_headless_logging()
    from services.required_report_watchdog import run_startup_check
    report_watchdog = run_startup_check()
    state = run_once()
    from runtime_memory import memory_snapshot
    from services.restart_io_metrics import snapshot as restart_io_snapshot
    summary = {
        "state": state.get("state"), "started_at": state.get("started_at"),
        "completed_at": state.get("completed_at"), "error": state.get("error"),
        "scheduled_runs": (state.get("scheduler") or {}).get("runs", 0),
        "report_test_mode": (state.get("report_test_mode") or {}).get("run_state"),
        "quality_valuation": (state.get("quality_valuation_schedule") or {}).get("state"),
        "currency_alerts": (state.get("currency_alerts") or {}).get("state"),
        "retired_module_cleanup": (state.get("retired_module_cleanup") or {}).get("state"),
        "learning_observations": (state.get("learning_observation_maintenance") or {}).get("status"),
        "weekly_learning_report": (state.get("learning_observation_maintenance") or {}).get("weekly", {}).get("status"),
        "weekly_learning_notification": (state.get("learning_observation_maintenance") or {}).get("weekly", {}).get("notification", {}).get("sent"),
        "learning_shadow": (state.get("learning_shadow") or {}).get("status"),
        "learning_shadow_exit_code": (state.get("learning_shadow") or {}).get("exit_code"),
        "autonomy_health": (state.get("autonomy_operational_health") or {}).get("status"),
        "report_repair": (state.get("report_repair") or {}).get("state"),
        "report_revalidation": (state.get("report_revalidation") or {}).get("state"),
        "fresh_trend_monitor": (state.get("fresh_trend_monitor") or {}).get("state"),
        "paper_scanner": (state.get("paper_scanner") or {}).get("state"),
        "portfolio_ui_snapshots": state.get("portfolio_ui_snapshots"),
        "memory": memory_snapshot(),
        "phase_seconds": state.get("phase_seconds", {}),
        "restart_io": restart_io_snapshot(),
        "required_report_watchdog": report_watchdog,
    }
    print(json.dumps(summary, ensure_ascii=False, default=str))
    return 0 if state.get("state") in {
        "COMPLETED", "COMPLETED_WITH_WARNINGS", "PARTIAL_CHECKPOINT",
        "DEFERRED_DATABASE", "DEGRADED_STORAGE", "MEMORY_DEFERRED", "DEFERRED_BUSY",
    } else 1


if __name__ == "__main__":
    raise SystemExit(main())
