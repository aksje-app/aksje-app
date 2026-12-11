"""Run one explicitly approved, bounded NOK reference maintenance batch."""
import json
import os
from pathlib import Path
import resource
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.nok_preparation_maintenance import run, restore
from services.storage_service import StorageService


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (40, 45))
    storage = StorageService(mode='postgres', allow_local_fallback=False, initialize_schema=False)
    mode = os.getenv('NOK_REFERENCES_MODE', 'dry-run')
    approval = os.getenv('NOK_REFERENCES_APPROVAL', '')
    if mode in {'dry-restore', 'restore'}:
        result = restore(storage, receipt_key=os.environ['NOK_REFERENCES_RECEIPT'], mode=mode, approval=approval)
    else:
        result = run(storage, mode=mode, after=os.getenv('NOK_REFERENCES_AFTER', ''), approval=approval,
                     limit=int(os.getenv('NOK_REFERENCES_LIMIT', '3')))
    print(json.dumps(result))
