"""Compare legacy array records with their individually stored equivalents in PostgreSQL."""

import argparse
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
DEFAULT_ITEM_MIB = 24


def _audit_repository(storage, conn, repository, max_item_bytes):
    with conn.cursor() as cur, TemporaryDirectory() as directory:
        cur.execute("""
            SELECT octet_length(payload), pg_column_size(payload)
            FROM app_kv_store WHERE name=%s
        """, (repository.key,))
        sizes = cur.fetchone()
        if sizes is None:
            return {'name': repository.key, 'status': 'ABSENT'}
        logical_bytes, native_bytes = sizes

        cur.execute("SELECT COUNT(*) FROM app_kv_store WHERE starts_with(name, %s)",
                    (repository.ITEM_PREFIX + '/',))
        item_rows = cur.fetchone()[0]
        cur.execute("SELECT payload FROM app_kv_store WHERE name=%s", (repository.INDEX_KEY,))
        index_row = cur.fetchone()
        index = json.loads(index_row[0]) if index_row else []
        if not isinstance(index, list):
            raise ValueError(f'Expected index array: {repository.INDEX_KEY}')
        indexed_keys = set()
        for entry in index:
            if isinstance(entry, dict):
                item_key = entry.get('item_key')
                identifier = entry.get(repository.id_field)
                if identifier and (not item_key or item_key == repository._item_key(identifier)):
                    indexed_keys.add(repository._item_key(identifier))

        digest = sha256()
        path = Path(directory) / 'aggregate.json'
        with path.open('wb') as output:
            # In UTF-8 there can be at most as many characters as there are bytes.
            for offset in range(1, logical_bytes + 1, CHUNK):
                cur.execute("""
                    SELECT substring(payload FROM %s FOR %s) FROM app_kv_store WHERE name=%s
                """, (offset, CHUNK, repository.key))
                chunk = cur.fetchone()[0].encode('utf-8')
                digest.update(chunk)
                output.write(chunk)
                if not chunk:
                    break
        if path.stat().st_size != logical_bytes:
            raise ValueError(f'Aggregate byte count differs: {repository.key}')

        results = Counter()
        order = sha256()
        seen = set()
        paired = set()
        identical_unindexed = set()
        for entry in storage._iter_local_json_array(path, strict=True):
            checksum = content_hash(entry)
            order.update(bytes.fromhex(checksum))
            identifier = entry.get(repository.id_field) if isinstance(entry, dict) else None
            if not isinstance(identifier, str) or not identifier:
                results['invalid_identity'] += 1
                continue
            key = repository._item_key(identifier)
            if key in seen:
                results['repeated_identity'] += 1
            seen.add(key)
            cur.execute("""
                SELECT CASE WHEN octet_length(payload) <= %s THEN payload END
                FROM app_kv_store WHERE name=%s
            """, (max_item_bytes, key))
            item = cur.fetchone()
            if item is None:
                results['legacy_only'] += 1
                continue
            paired.add(key)
            if item[0] is None:
                results['oversized_item'] += 1
            elif content_hash(_load_json_document(key, item[0], storage=storage, connection=conn)) == checksum:
                results['identical'] += 1
                if key not in indexed_keys:
                    identical_unindexed.add(key)
            else:
                results['different'] += 1
        return {
            'name': repository.key,
            'status': 'INCOMPLETE' if results['oversized_item'] else 'AUDITED',
            'bytes': logical_bytes,
            'native_value_bytes': native_bytes,
            'aggregate_sha256': digest.hexdigest(),
            'row_order_sha256': order.hexdigest(),
            'records': dict(results),
            'aggregate_rows': sum(count for kind, count in results.items() if kind != 'repeated_identity'),
            'individual_rows': item_rows,
            'individual_without_aggregate_id': item_rows - len(paired),
            'identical_ids_outside_index': len(identical_unindexed),
        }


def audit_all(storage, repositories, *, max_item_bytes=DEFAULT_ITEM_MIB * CHUNK):
    """Compare every selected repository in one repeatable, read-only snapshot."""
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='5s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='60s'")
            cur.execute("SHOW server_encoding")
            if cur.fetchone()[0] != 'UTF8':
                raise ValueError('Audit requires a UTF-8 database')
            return [_audit_repository(storage, conn, repository, max_item_bytes) for repository in repositories]


def audit(storage, repository):
    return audit_all(storage, [repository])[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--isolated-restore', metavar='KEY_OR_ALL')
    target.add_argument('--production-read-only', metavar='KEY')
    parser.add_argument('--max-item-mib', type=int, default=DEFAULT_ITEM_MIB)
    args = parser.parse_args()
    if args.max_item_mib <= 0:
        parser.error('--max-item-mib must be positive')
    storage = StorageService(mode='postgres', allow_local_fallback=False, initialize_schema=False)
    repositories = [repository_type(storage) for repository_type in REPOSITORIES]
    if args.isolated_restore != 'all':
        key = args.production_read_only or args.isolated_restore
        repositories = [repository for repository in repositories if repository.key == key]
    if not repositories:
        parser.error('unknown repository key')
    results = audit_all(storage, repositories, max_item_bytes=args.max_item_mib * CHUNK)
    for result in results:
        print(json.dumps(result))
    return 1 if any(result['status'] != 'AUDITED' for result in results) else 0


if __name__ == '__main__':
    raise SystemExit(main())
