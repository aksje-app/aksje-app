"""Separate, killable worker; only experiment namespace is persisted."""
import os
import sys
from time import process_time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'

def main():
    import json
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (45, 45))
    from learning_runtime import run_forward_batch, backfill_legacy_batch
    # Reserve CPU for completing an in-flight observation and saving its
    # checkpoint. Legacy imports can use the next quiet cycle.
    result = run_forward_batch(limit=2, cpu_deadline=28)
    if process_time() < 22:
        result['backfill'] = backfill_legacy_batch(limit=1)
    else:
        result['backfill'] = {'status': 'DEFERRED_CPU_BUDGET'}
    print(json.dumps(result, default=str))

def weekly():
    os.environ["LEARNING_WORKER_PHASE_LOG_ONLY"] = "1"
    import json
    import resource
    from datetime import datetime, timezone
    resource.setrlimit(resource.RLIMIT_AS, (1280 * 1024**2, 1280 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (100, 105))
    from learning_prospective import advance as collect_day
    from learning_weekly_runtime import run, worker_lock
    from learning_weekly_report import deliver
    from learning_observation_engine import run_learning_maintenance
    from services.learning_independent_verification import run_due as verify_prices
    from services.learning_measurement_audit import run_due as audit_measurements
    from services.storage_service import get_storage_service
    service = get_storage_service()
    with worker_lock(service) as acquired:
        if not acquired:
            print(json.dumps({'status': 'BUSY'}))
            return
        measurement_audit = audit_measurements(service)
        result = run(service)
        report = deliver(service)
        collection = {}
        if process_time() < 35:
            try:
                collection = collect_day(service, now=datetime.now(timezone.utc))
            except Exception as exc:
                collection = {'status': type(exc).__name__}
        observations = {'status': 'DEFERRED_CPU_BUDGET'}
        if process_time() < 55:
            observations = run_learning_maintenance(legacy_reports=False, legacy_baseline=False)
        try:
            from services.oslo_entry_timing import advance as advance_oslo_timing

            entry_timing = (advance_oslo_timing(service) if process_time() < 55
                            else {'status': 'DEFERRED_CPU_BUDGET'})
        except Exception as exc:
            entry_timing = {'status': 'FAILED', 'error_type': type(exc).__name__}
        intake = {}
        if process_time() < 35:
            from learning_source_intake import advance_forward_queue, journal_readiness
            from learning_source_replay import JOURNAL_STATUS, advance_one
            try:
                queued = advance_forward_queue(service, now=datetime.now(timezone.utc))
                intake = advance_one(service) if process_time() < 35 else {}
                if queued:
                    intake['forward_queue'] = queued
                readiness = journal_readiness(service)
                previous = service.read_json(JOURNAL_STATUS, {}) or {}
                if (previous.get('status'), previous.get('source_event_sha256')) != (
                        readiness['status'], readiness.get('source_event_sha256')):
                    service.write_json(JOURNAL_STATUS, readiness)
            except Exception as exc:
                intake = {'status': type(exc).__name__}
        research = {}
        if process_time() < 55:
            from staged_entry_history_audit import run_once as audit_staging
            from strategy_history_worker import run_once as history
            from portfolio_history_optimizer import run_once as optimize
            from services.history_research_notifications import run_once as notify
            for name, operation in (('staged_entry_audit', audit_staging), ('strategy_history', history),
                                    ('portfolio_historical_optimization', optimize),
                                    ('historical_research_notifications', notify)):
                if process_time() >= 55:
                    research[name] = 'DEFERRED_CPU_BUDGET'
                    break
                try:
                    research[name] = operation().get('status')
                except Exception as exc:
                    research[name] = type(exc).__name__
        try:
            independent_prices = verify_prices(service)
        except Exception as exc:
            independent_prices = {'status': 'VERIFICATION_STORAGE_FAILED', 'error_type': type(exc).__name__}
        print(json.dumps({'measurement_audit': measurement_audit, 'independent_prices': independent_prices,
                          'oslo_entry_timing': entry_timing,
                          'evaluation': result, 'delivery': report.get('state', report.get('status')),
                          'observations': observations.get('status'), 'research': research, 'intake': intake, 'collection': collection}, default=str))


if __name__ == '__main__':
    weekly() if sys.argv[1:] == ['--weekly'] else main()
