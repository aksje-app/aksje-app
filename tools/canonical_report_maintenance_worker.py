"""Run one explicitly approved canonical/delivery-pair storage migration."""
import json
import os
from pathlib import Path
import resource
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.canonical_report_maintenance import run, restore
from services.storage_service import StorageService


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (40, 45))
    storage = StorageService(mode='postgres', allow_local_fallback=False, initialize_schema=False)
    mode = os.getenv('CANONICAL_REPORT_MODE', 'dry-run')
    approval = os.getenv('CANONICAL_REPORT_APPROVAL', '')
    if mode in {'dry-restore', 'restore'}:
        result = restore(storage, receipt_key=os.environ['CANONICAL_REPORT_RECEIPT'], mode=mode, approval=approval)
    else:
        result = run(storage, name=os.environ['CANONICAL_REPORT_NAME'], mode=mode, approval=approval)
    print(json.dumps(result))
