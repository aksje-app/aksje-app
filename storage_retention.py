"""Conservative, bounded retention for reproducible runtime artefacts."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import time
from typing import Any

from durable_runtime import read_json, write_json
from services.storage_service import get_storage_service
from storage_architecture import runtime_data_path

STATE_KEY = "maintenance/storage_retention.json"
STATE_PATH = runtime_data_path("maintenance", "storage_retention.json")
KV_LIMITS = {
    "operations/run_traces/": 180,
    "investment_pipeline/runs/": 15,
    "investment_pipeline/proposals/": 45,
    "market_intelligence/runs/": 15,
    "market_intelligence/summaries/": 30,
    "autonomous_orchestrator/runs/": 45,
    "autonomi_core/parallel_validation/": 45,
    "full_replay/": 60,
    "manual_background_jobs/history/": 30,
    "operations/diagnostics/": 30,
}
JSONL_LIMITS = {
    "operations/run_traces.jsonl": 400,
    "market_intelligence/job_history.jsonl": 300,
    "controlled_learning/outcome_audit.jsonl": 2000,
}
PROTECTED = [
    "portfolio", "trades", "positions", "decisions", "settings", "audit",
    "bounded_learning_observations",
]
# Canonical results are historical evidence, not a bounded delivery cache.
# Protect these namespaces independently of all legacy/safe mode switches.
PROTECTED_PREFIXES = (
    "autonomi_core/learning_reporting/",
    "controlled_learning/v2/",
)
OVERSIZE_WARN_BYTES = 64 * 1024 * 1024
_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off", ""}
# Deletion is always opt-in. A missing Render variable can never authorize a
# destructive retention pass; operators must set an explicit true value.
RELEASE_DEFAULT_APPLY_WHEN_ENV_MISSING = False
_RETENTION_APPLY_ALIASES = ("STORAGE_RETENTION_ENABLED", "STORAGE_RETENTION_DELETE_ENABLED")


def _parse_bool(value: Any, *, default: bool = False) -> tuple[bool, str]:
    normalized = str(value if value is not None else "").strip().lower()
    if normalized in _TRUE_VALUES:
        return True, normalized
    if normalized in _FALSE_VALUES:
        return False, normalized
    return bool(default), normalized


def retention_configuration() -> dict[str, Any]:
    """Return both raw and effective retention configuration for diagnostics.

    The raw value is intentionally visible in the diagnostic archive so a Render
    environment mismatch can never be confused with an internal safety override.
    """
    raw_apply = os.getenv("STORAGE_RETENTION_APPLY")
    apply_source = "STORAGE_RETENTION_APPLY"
    if raw_apply is None:
        for alias in _RETENTION_APPLY_ALIASES:
            alias_value = os.getenv(alias)
            if alias_value is not None:
                raw_apply = alias_value
                apply_source = alias
                break
    if raw_apply is None:
        mode_value = os.getenv("STORAGE_RETENTION_MODE")
        if mode_value is not None:
            raw_apply = "true" if str(mode_value).strip().lower() in {"apply", "delete", "enabled", "on", "true", "1"} else mode_value
            apply_source = "STORAGE_RETENTION_MODE"
    env_missing = raw_apply is None
    if env_missing:
        parsed_apply = bool(RELEASE_DEFAULT_APPLY_WHEN_ENV_MISSING)
        normalized = ""
        apply_source = "RELEASE_DEFAULT_APPLY_WHEN_ENV_MISSING"
    else:
        parsed_apply, normalized = _parse_bool(raw_apply, default=False)
    try:
        batch_size = max(1, min(100, int(os.getenv("STORAGE_RETENTION_BATCH_SIZE", "20") or 20)))
    except Exception:
        batch_size = 20
    try:
        time_budget = max(5.0, min(120.0, float(os.getenv("STORAGE_RETENTION_TIME_BUDGET_SECONDS", "45") or 45)))
    except Exception:
        time_budget = 45.0
    return {
        "raw_apply_env": raw_apply,
        "normalized_apply_env": normalized,
        "parsed_apply_enabled": parsed_apply,
        "apply_config_source": apply_source,
        "apply_env_missing": env_missing,
        "release_default_apply_when_env_missing": RELEASE_DEFAULT_APPLY_WHEN_ENV_MISSING,
        "batch_size": batch_size,
        "time_budget_seconds": time_budget,
    }


def safe_maintenance_enabled() -> bool:
    return str(os.getenv('STORAGE_SAFE_MAINTENANCE_APPLY','')).strip().lower() in _TRUE_VALUES


def retention_apply_enabled() -> bool:
    return safe_maintenance_enabled() or bool(retention_configuration()["parsed_apply_enabled"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _save_state(state: dict[str, Any]) -> dict[str, Any]:
    write_json(STATE_KEY, STATE_PATH, state)
    return state


def _is_protected_key(name: str) -> bool:
    lowered = str(name or "").lower()
    return lowered.startswith(PROTECTED_PREFIXES) or any(token in lowered for token in PROTECTED)


def _oversize_documents(usage: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in usage.get("largest_kv_documents") or []:
        if not isinstance(row, dict):
            continue
        size = int(row.get("payload_bytes") or 0)
        if size < OVERSIZE_WARN_BYTES:
            continue
        rows.append({
            "name": str(row.get("name") or ""),
            "payload_bytes": size,
            "protected": _is_protected_key(str(row.get("name") or "")),
        })
    return rows


def run_storage_retention(*, apply: bool | None = None) -> dict[str, Any]:
    """Plan or execute one restart-safe, memory-bounded cleanup batch."""
    config = retention_configuration()
    requested_apply = bool(config["parsed_apply_enabled"]) if apply is None else bool(apply)
    previous = load_storage_retention_state()
    storage = get_storage_service()
    health_obj = storage.health() if hasattr(storage, "health") else None
    health = health_obj.to_dict() if hasattr(health_obj, "to_dict") else {
        "ok": True,
        "backend": storage.backend() if hasattr(storage, "backend") else "test",
    }
    production_database_required = bool(os.getenv("DATABASE_URL", "").strip())
    backend = str(health.get("backend") or "").lower()
    database_ready = bool(health.get("ok")) and (
        backend == "postgres" if production_database_required else backend in {"postgres", "local", "test"}
    )
    effective_apply = requested_apply and database_ready
    disable_reason = ""
    if not requested_apply:
        disable_reason = "STORAGE_RETENTION_APPLY er ikke aktivert i denne prosessen."
    elif not database_ready:
        disable_reason = "Autoritativ PostgreSQL er ikke skriveklar; sletting er blokkert fail-closed."

    common = {
        "apply_requested": requested_apply,
        "apply_enabled": effective_apply,
        "raw_apply_env": config["raw_apply_env"],
        "normalized_apply_env": config["normalized_apply_env"],
        "parsed_apply_enabled": config["parsed_apply_enabled"],
        "apply_config_source": config["apply_config_source"],
        "apply_env_missing": config["apply_env_missing"],
        "release_default_apply_when_env_missing": config["release_default_apply_when_env_missing"],
        "disable_reason": disable_reason,
        "database_health": health,
        "protected": PROTECTED,
        "batch_size": config["batch_size"],
        "time_budget_seconds": config["time_budget_seconds"],
    }
    if requested_apply and not database_ready:
        return _save_state({
            "state": "BLOCKED_DATABASE",
            "completed_at": _now(),
            "deleted_keys": {},
            "deleted_this_batch": 0,
            "pending_after_batch": int(previous.get("pending_after_batch") or 0),
            **common,
        })

    if safe_maintenance_enabled():
        # This explicit mode supersedes broad legacy retention, including an
        # old UI button passing apply=True. Historical candidates never delete.
        from services.safe_database_maintenance import run
        if not database_ready:
            return _save_state({**common,'state':'BLOCKED_DATABASE','policy':'PRESERVE_ALL_HISTORY','historical_deletion_enabled':False,'completed_at':_now()})
        before=storage.storage_usage_report()
        safe=run(storage=storage) if apply is not False and database_ready else {'state':'DRY_RUN'}
        effective=apply is not False and database_ready
        state='FAILED' if safe['state']=='PARTIAL' else safe['state']
        after=storage.storage_usage_report()
        trend=_capacity_trend(before,previous,datetime.now(timezone.utc))
        capacity_notice=_capacity_notice(after,previous,enabled=effective and safe['state']=='COMPLETED')
        return _save_state({**common,'state':state,'policy':'PRESERVE_ALL_HISTORY',
            'apply_requested':apply is not False,'apply_enabled':effective,
            'apply_scope':'EXPIRED_ACCESS_TOKENS_AND_ONLINE_VACUUM',
            'broad_retention_apply_requested':requested_apply,'historical_deletion_enabled':False,
            'disable_reason':'' if effective else disable_reason,
            'safe_maintenance':safe,'deleted_keys':{},'deleted_this_batch':0,'pending_after_batch':0,
            'usage_before':before,'usage_after':after,'capacity_trend':trend,'capacity_notification':capacity_notice,
            'oversize_documents':[{**r,'protected':True,'reason':'PRESERVE_ALL_HISTORY'} for r in _oversize_documents(after)],
            'completed_at':_now(),'protected':PROTECTED})

    before = storage.storage_usage_report()
    names = storage.list_json_names()
    max_items = int(config["batch_size"])
    max_seconds = float(config["time_budget_seconds"])
    started = time.monotonic()
    remaining_budget = max_items
    planned: dict[str, int] = {}
    deleted: dict[str, int] = {}
    protected_skipped: dict[str, int] = {}
    pending_after_batch = 0

    for prefix, keep in KV_LIMITS.items():
        all_candidates = sorted((name for name in names if name.startswith(prefix)), reverse=True)[max(0, keep):]
        victims = [name for name in all_candidates if not _is_protected_key(name)]
        protected_count = len(all_candidates) - len(victims)
        if protected_count:
            protected_skipped[prefix] = protected_count
        if victims:
            planned[prefix] = len(victims)
        removed = 0
        if effective_apply:
            for name in victims:
                if remaining_budget <= 0 or time.monotonic() - started >= max_seconds:
                    break
                storage.delete_json(name)
                removed += 1
                remaining_budget -= 1
            if removed:
                deleted[prefix] = removed
        pending_after_batch += max(0, len(victims) - removed) if effective_apply else len(victims)

    # Only the new optional screen's immutable run snapshots expire by age.
    # Its latest pointer and all portfolio, trades and decision records remain
    # outside this prefix. Respect the existing opt-in and batch budget.
    from quality_valuation_store import preview_expired_run_keys
    old_screens = preview_expired_run_keys(names, days=90)
    if old_screens:
        planned["quality_valuation/runs/older_than_90_days"] = len(old_screens)
    removed_screens = 0
    if effective_apply:
        for name in old_screens:
            if remaining_budget <= 0 or time.monotonic() - started >= max_seconds:
                break
            storage.delete_json(name)
            # durable_runtime also maintains a non-authoritative local mirror.
            # Remove only this feature's expired mirror after durable deletion.
            runtime_data_path(*name.split("/")).unlink(missing_ok=True)
            remaining_budget -= 1
            removed_screens += 1
        if removed_screens:
            deleted["quality_valuation/runs/older_than_90_days"] = removed_screens
    pending_after_batch += max(0, len(old_screens) - removed_screens) if effective_apply else len(old_screens)

    trimmed: dict[str, int] = {}
    public_state = "DRY_RUN" if not effective_apply else ("DEFERRED" if pending_after_batch else "PENDING")
    public_reports: dict[str, Any] = {"state": public_state}
    public_files: dict[str, Any] = {"state": public_state}
    # Public report payloads are independent of historical learning archives.
    # Prune expired report PDFs even while bounded KV deletion has a backlog.
    if effective_apply:
        from public_report_store import prune_expired_public_files, prune_expired_public_reports
        public_reports = prune_expired_public_reports()
        public_files = prune_expired_public_files()
    if not pending_after_batch:
        logs = set(storage.list_jsonl_names())
        for name, keep in JSONL_LIMITS.items():
            if name in logs:
                rows = storage.read_jsonl(name, limit=keep)
                if effective_apply:
                    storage.replace_jsonl(name, rows)
                trimmed[name] = len(rows)

    after = storage.storage_usage_report()
    completed = datetime.now(timezone.utc)
    trend = _capacity_trend(before, previous, completed)

    state_name = "PARTIAL" if effective_apply and pending_after_batch else ("COMPLETED" if effective_apply else "DRY_RUN")
    return _save_state({
        "state": state_name,
        "completed_at": completed.isoformat(timespec="seconds"),
        "planned_deleted_keys": planned,
        "deleted_keys": deleted,
        "deleted_this_batch": sum(deleted.values()),
        "pending_after_batch": pending_after_batch,
        "protected_skipped": protected_skipped,
        "retained_event_rows": trimmed,
        "public_reports": public_reports,
        "public_files": public_files,
        "usage_before": before,
        "usage_after": after,
        "oversize_documents": _oversize_documents(before),
        "capacity_trend": trend,
        **common,
    })


def load_storage_retention_state() -> dict[str, Any]:
    value = read_json(STATE_KEY, STATE_PATH, {})
    return dict(value) if isinstance(value, dict) else {}


def _capacity_trend(before, previous, completed):
    previous_usage = previous.get("usage_before") if isinstance(previous.get("usage_before"), dict) else {}
    trend: dict[str, Any] = {"status": "PENDING_SECOND_SAMPLE"}
    try:
        previous_at = datetime.fromisoformat(str(previous.get("completed_at") or "").replace("Z", "+00:00"))
        elapsed_days = max((completed - previous_at.astimezone(timezone.utc)).total_seconds() / 86400.0, 1 / 24)
        delta = int(before.get("database_bytes") or 0) - int(previous_usage.get("database_bytes") or 0)
        daily = round(delta / elapsed_days)
        remaining = int(before.get("capacity_bytes") or 0) - int(before.get("database_bytes") or 0)
        trend = {
            "status": "GROWING" if daily > 0 else "STABLE_OR_SHRINKING",
            "sample_days": round(elapsed_days, 2),
            "delta_bytes": delta,
            "estimated_daily_growth_bytes": daily,
            "estimated_days_to_capacity": round(remaining / daily, 1) if daily > 0 and remaining > 0 else None,
        }
    except Exception:
        pass

    return trend


def _capacity_notice(usage,previous,*,enabled):
    """Warn before capacity is exhausted; never delete history to silence it."""
    level=usage.get('capacity_state','UNKNOWN')
    if not enabled or level not in {'WARNING','CRITICAL'}:return {'state':'NOT_REQUIRED','capacity_state':level}
    fingerprint=_now()[:10]+':'+level
    last=previous.get('capacity_notification') or {}
    if last.get('fingerprint')==fingerprint and last.get('sent') is True:
        return {**last,'state':'ALREADY_SENT'}
    from notifier import send_pushover_alert
    try:
        sent,detail=send_pushover_alert(
            'Databasebruk: '+str(usage.get('capacity_pct'))+' % av konfigurert kapasitet. Historikken bevares. Kontroller vekst og lagringsbehov. Målingen gjelder databaserelasjoner; leverandørens totale diskbruk og WAL er ikke målt.',
            title='Databasekapasitet – '+str(level))
        return {'state':'SENT' if sent else 'FAILED','sent':bool(sent),'detail':str(detail)[:300],'fingerprint':fingerprint}
    except Exception as exc:
        return {'state':'FAILED','sent':False,'error_type':type(exc).__name__,'fingerprint':fingerprint}
