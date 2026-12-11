"""Render cron entry point for independent Learning 2.0 work."""
import json
import os
from pathlib import Path
import subprocess
import sys

WALL_SECONDS = 150


def run():
    from learning_weekly_runtime import STATE
    from services.storage_service import get_storage_service

    storage = get_storage_service()
    env = {**os.environ, 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1',
           'MKL_NUM_THREADS': '1', 'NUMEXPR_NUM_THREADS': '1'}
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
    return {'status': status}


def preflight():
    """Read-only technical acceptance for a candidate Render worker."""
    from learning_weekly_runtime import shadow_mode
    from services.production_restart import selected
    from services.storage_service import get_storage_service

    if os.getenv('APP_ENVIRONMENT') != 'production' or not shadow_mode():
        raise ValueError('Produksjonssjekken krever aktiv Shadow Mode')
    required = ('DATABASE_URL', 'NOK_DEPLOYMENT_ID', 'NOK_APPROVAL_CERTIFICATE',
                'NOK_APPROVAL_CERT_SHA256', 'PUSHOVER_APP_TOKEN', 'PUSHOVER_USER_KEY', 'REPORT_PUBLIC_BASE_URL')
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise ValueError('Mangler Render-konfigurasjon: ' + ', '.join(missing))
    storage = get_storage_service()
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Produksjonssjekken krever PostgreSQL uten lokal fallback')
    chosen = selected('autonomy', storage=storage, require_running=False)
    if not chosen:
        raise ValueError('Mangler autoritativ NOK-journal for Autonomi')
    return {'status': 'READY', 'mode': 'SHADOW',
            'journal_events': len(chosen['bundle']['accounts']['autonomy']['events'])}


if __name__ == '__main__':
    preflight_only = os.getenv('LEARNING_2_PREFLIGHT_ONLY', 'true').strip().lower() != 'false'
    if sys.argv[1:] == ['--preflight'] or (os.getenv('RENDER') == 'true' and preflight_only):
        try:
            print(json.dumps(preflight()))
        except (ValueError, OSError, KeyError) as exc:
            print(json.dumps({'status': 'BLOCKED', 'reason_type': type(exc).__name__}))
            raise SystemExit(1) from None
        raise SystemExit(0)
    result = run()
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'EXITED' else 1)
