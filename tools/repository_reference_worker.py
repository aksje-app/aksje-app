"""Run one manifest-approved strategy-history migration or byte-exact restore."""
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.repository_reference_maintenance import run, restore
from services.storage_service import StorageService

if __name__ == '__main__':
    storage = StorageService(mode='postgres', allow_local_fallback=False, initialize_schema=False)
    mode = os.getenv('REPOSITORY_REFERENCE_MODE', 'dry-run')
    common = {'mode': mode, 'approval': os.getenv('REPOSITORY_REFERENCE_APPROVAL', '')}
    if mode in ('dry-restore', 'restore'):
        result = restore(storage, receipt_key=os.environ['REPOSITORY_REFERENCE_RECEIPT'], **common)
    else:
        result = run(storage, name=os.environ['REPOSITORY_REFERENCE_NAME'], **common)
    print(json.dumps(result))
