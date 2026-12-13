"""Run one dry-run, apply or restoration batch without starting application modules."""

import json
import os
from pathlib import Path
import resource
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.compact_history_maintenance import run
from services.database_maintenance import run_scheduled_compaction
from services.storage_service import StorageService


def main():
    storage = StorageService(initialize_schema=False)
    scope = os.environ['COMPACT_HISTORY_SCOPE']
    mode = os.getenv('COMPACT_HISTORY_MODE', 'dry-run')
    limit = int(os.getenv('COMPACT_HISTORY_LIMIT', '6'))
    if mode == 'scheduled':
        return run_scheduled_compaction(storage, scope=scope, limit=limit,
                                        apply=os.getenv('COMPACT_HISTORY_AUTO_APPLY') == 'true')
    return run(storage, scope=scope, mode=mode, limit=limit,
               after=os.getenv('COMPACT_HISTORY_AFTER', ''),
               approval=os.getenv('COMPACT_HISTORY_APPROVAL', ''))


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (30, 35))
    print(json.dumps(main()))
