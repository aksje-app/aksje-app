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
    resource.setrlimit(resource.RLIMIT_AS, (1280 * 1024**2, 1280 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (100, 105))
    from learning_weekly_runtime import run, worker_lock
    from learning_weekly_report import deliver
    from learning_observation_engine import run_learning_maintenance
    from services.storage_service import get_storage_service
    service = get_storage_service()
    with worker_lock(service) as acquired:
        if not acquired:
            print(json.dumps({'status': 'BUSY'}))
            return
        result = run(service)
        report = deliver(service)
        observations = run_learning_maintenance(legacy_reports=False, legacy_baseline=False)
        print(json.dumps({'evaluation': result, 'delivery': report.get('state', report.get('status')),
                          'observations': observations.get('status')}, default=str))


if __name__ == '__main__':
    weekly() if sys.argv[1:] == ['--weekly'] else main()
