"""Run one dry-run, apply or restoration batch without starting application modules."""

import json
import os
from pathlib import Path
import resource
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.compact_history_maintenance import run
from services.storage_service import StorageService


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (30, 35))
    print(json.dumps(run(
        StorageService(initialize_schema=False),
        scope=os.environ['COMPACT_HISTORY_SCOPE'],
        after=os.getenv('COMPACT_HISTORY_AFTER', ''),
        mode=os.getenv('COMPACT_HISTORY_MODE', 'dry-run'),
        approval=os.getenv('COMPACT_HISTORY_APPROVAL', ''),
        limit=int(os.getenv('COMPACT_HISTORY_LIMIT', '6')),
    )))
