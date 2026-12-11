"""Render cron entry point for independent Learning 2.0 work."""
import json
import resource
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, process_time

WALL_SECONDS = 150


def run():
    from learning_weekly_runtime import STATE
    from services.storage_service import get_storage_service

    storage = get_storage_service()
    env = {**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1',
           'MKL_NUM_THREADS': '1', 'NUMEXPR_NUM_THREADS': '1'}
    started = monotonic()
    process = subprocess.Popen([sys.executable, str(Path(__file__).parent / 'tools' / 'learning_shadow_worker.py'),
                                '--weekly'], env=env)
    try:
        code = process.wait(timeout=WALL_SECONDS)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        status = 'TIMEOUT_CHECKPOINT_RETAINED'
    else:
        status = 'EXITED' if code == 0 else f'FAILED_EXIT_{code}'
    if (storage.read_json(STATE, {}) or {}).get('worker_exit') != status:
        storage.mutate_json(STATE, lambda state: {**(state or {}), 'worker_exit': status}, default={})
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {'status': status, 'wall_seconds': round(monotonic() - started, 2),
            'cpu_seconds': round(usage.ru_utime + usage.ru_stime, 2), 'max_rss_kib': usage.ru_maxrss}


def preflight(storage=None, *, preview_day=None):
    """Read-only technical acceptance for a candidate Render worker."""
    from learning_weekly_runtime import shadow_mode
    from services.production_restart import selected_snapshot
    from services.storage_service import StorageService

    if os.getenv('APP_ENVIRONMENT') != 'production' or not shadow_mode():
        raise ValueError('Produksjonssjekken krever aktiv Shadow Mode')
    required = ('DATABASE_URL', 'NOK_DEPLOYMENT_ID', 'NOK_APPROVAL_CERTIFICATE',
                'NOK_APPROVAL_CERT_SHA256', 'PUSHOVER_APP_TOKEN', 'PUSHOVER_USER_KEY', 'REPORT_PUBLIC_BASE_URL')
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise ValueError('Mangler Render-konfigurasjon: ' + ', '.join(missing))
    storage = storage or StorageService(initialize_schema=False)
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Produksjonssjekken krever PostgreSQL uten lokal fallback')
    with selected_snapshot('autonomy', storage=storage, event_day=preview_day) as chosen:
        if not chosen:
            raise ValueError('Mangler autoritativ NOK-journal for Autonomi')
        result = {'status': 'READY', 'mode': 'SHADOW',
                  'journal_events': len(chosen['bundle']['accounts']['autonomy']['events'])}
        if preview_day is not None:
            from learning_prospective import _collect_day
            observed = _collect_day(chosen, preview_day)
            result['read_only_preview'] = {'day': observed['session'], 'runs': len(observed['runs']),
                                           'outcome_events': len(observed['outcome_events']),
                                           'quality_issues': observed['issues']}
        return result


if __name__ == '__main__':
    preflight_only = os.getenv('LEARNING_2_PREFLIGHT_ONLY', 'true').strip().lower() != 'false'
    if sys.argv[1:] == ['--preflight'] or (os.getenv('RENDER') == 'true' and preflight_only):
        import signal
        from datetime import datetime, timedelta, timezone

        def preflight_timeout(*_args):
            raise TimeoutError('Preflight exceeded worker wall budget')

        for variable in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
            os.environ[variable] = '1'
        resource.setrlimit(resource.RLIMIT_AS, (1280 * 1024**2,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (100, 105))
        signal.signal(signal.SIGALRM, preflight_timeout)
        signal.alarm(WALL_SECONDS)
        start, cpu = monotonic(), process_time()
        try:
            result = preflight(preview_day=datetime.now(timezone.utc).date() - timedelta(days=1))
            result.update(wall_seconds=round(monotonic() - start, 2),
                          cpu_seconds=round(process_time() - cpu, 2),
                          max_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            print(json.dumps(result))
        except (ValueError, OSError, KeyError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'reason_type': type(exc).__name__}))
            raise SystemExit(1) from None
        raise SystemExit(0)
    result = run()
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'EXITED' else 1)
