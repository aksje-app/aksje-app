"""Audit all report/NOK history; oversized or invalid documents fail coverage."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services import compact_history_codec as codec
from services.history_storage_audit import audit_scope
from services.storage_service import StorageService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--isolated-restore', required=True, choices=['all', *codec.SCOPES])
    parser.add_argument('--max-document-mib', type=int, default=24)
    parser.add_argument('--document-receipts', action='store_true')
    args = parser.parse_args()
    if args.max_document_mib <= 0:
        parser.error('document budget must be positive')
    storage = StorageService(mode='postgres', allow_local_fallback=False, initialize_schema=False)
    emit = (lambda row: print(json.dumps({'document': row}), flush=True)) if args.document_receipts else None
    scopes = codec.SCOPES if args.isolated_restore == 'all' else (args.isolated_restore,)
    results = []
    for scope in scopes:
        result = audit_scope(storage, scope, max_document_bytes=args.max_document_mib * 1024**2, emit=emit)
        print(json.dumps({'summary': result}), flush=True)
        results.append(result)
    return 0 if all(result['status'] == 'AUDITED' for result in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
