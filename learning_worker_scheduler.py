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


if __name__ == '__main__':
    result = run()
    print(json.dumps(result))
    raise SystemExit(0 if result['status'] == 'EXITED' else 1)
