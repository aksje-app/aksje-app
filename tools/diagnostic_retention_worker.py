"""Run only allowlisted diagnostic retention on the independently scheduled worker."""
import json
import os
import resource
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.diagnostic_retention import run
from services.storage_service import StorageService


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (35, 40))
    storage = StorageService(initialize_schema=False)
    print(json.dumps(run(storage, enabled=os.getenv('DIAGNOSTIC_RETENTION_APPLY') == 'true')))
