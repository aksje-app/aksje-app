"""Compare legacy array records with their individually stored equivalents on a restore."""

from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from repositories.application import (
    ActivationAnalysisRepository, MarketSnapshotRepository, StrategyAccountSnapshotRepository,
    StrategyDecisionRepository, StrategyFillRepository, StrategyOrderRepository, StrategyRunRepository,
)
from services.storage_references import content_hash
from services.storage_service import StorageService, _load_json_document

REPOSITORIES = (
    ActivationAnalysisRepository, MarketSnapshotRepository, StrategyAccountSnapshotRepository,
    StrategyDecisionRepository, StrategyFillRepository, StrategyOrderRepository, StrategyRunRepository,
)
CHUNK = 1024**2
MAX_DOCUMENT_CHARS = 180 * 1024**2


def audit(storage, repository):
    """Hash the legacy bytes and comparison sequence without rewriting either store."""
    with closing(storage._conn()) as conn, TemporaryDirectory() as directory:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='5s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='15s'")
            digest = sha256()
            path = Path(directory) / 'aggregate.json'
            with path.open('wb') as output:
                for offset in range(1, MAX_DOCUMENT_CHARS + CHUNK, CHUNK):
                    cur.execute("""
                        SELECT substring(payload FROM %s FOR %s) FROM app_kv_store WHERE name=%s
                    """, (offset, CHUNK, repository.key))
                    row = cur.fetchone()
                    if row is None:
                        return {'name': repository.key, 'status': 'ABSENT'}
                    if not row[0]:
                        break
                    if offset > MAX_DOCUMENT_CHARS:
                        raise ValueError('Aggregate exceeds the audit size budget')
                    chunk = row[0].encode('utf-8')
                    digest.update(chunk)
                    output.write(chunk)

            results = Counter()
            order = sha256()
            seen = set()
            for entry in storage._iter_local_json_array(path):
                identifier = entry.get(repository.id_field) if isinstance(entry, dict) else None
                if not isinstance(identifier, str) or not identifier:
                    results['invalid_identity'] += 1
                    continue
                key = repository._item_key(identifier)
                checksum = content_hash(entry)
                order.update(bytes.fromhex(checksum))
                if key in seen:
                    results['repeated_identity'] += 1
                seen.add(key)
                cur.execute("""
                    SELECT CASE WHEN octet_length(payload) <= %s THEN payload END
                    FROM app_kv_store WHERE name=%s
                """, (24 * CHUNK, key))
                item = cur.fetchone()
                if item is None:
                    results['legacy_only'] += 1
                elif item[0] is None:
                    results['oversized_item'] += 1
                elif content_hash(_load_json_document(key, item[0], storage=storage, connection=conn)) == checksum:
                    results['identical'] += 1
                else:
                    results['different'] += 1
            return {'name': repository.key, 'status': 'AUDITED', 'bytes': path.stat().st_size,
                    'aggregate_sha256': digest.hexdigest(), 'row_order_sha256': order.hexdigest(),
                    'records': dict(results)}


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--isolated-restore':
        raise SystemExit('Usage: audit_repository_duplicates.py --isolated-restore <repository JSON key>')
    storage = StorageService(initialize_schema=False)
    for repository_type in REPOSITORIES:
        repository = repository_type(storage)
        if repository.key == sys.argv[2]:
            print(json.dumps(audit(storage, repository)))
            break
    else:
        raise SystemExit('Unknown repository key')
