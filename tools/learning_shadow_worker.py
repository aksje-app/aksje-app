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

if __name__ == '__main__':
    main()
