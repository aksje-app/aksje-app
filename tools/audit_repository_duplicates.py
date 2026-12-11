"""Compare legacy array records with their individually stored equivalents in PostgreSQL."""

import argparse
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import struct
import sys
from tempfile import TemporaryDirectory
from time import monotonic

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


def _copy_aggregate(cursor, key, path, expected_bytes):
    """Spool one native text row without JSONB expansion or repeated detoasting.

    COPY delivers a row-sized protocol message, so the runner must have room for
    the largest original text value. Parsing below still uses one element at a
    time. Two temporary files need at most twice that value's size on disk.
    """
    copy_path = path.with_suffix('.copy')
    statement = cursor.mogrify(
        "COPY (SELECT payload FROM app_kv_store WHERE name=%s) TO STDOUT WITH (FORMAT binary)",
        (key,),
    ).decode('utf-8')
    with copy_path.open('wb') as stream:
        cursor.copy_expert(statement, stream)
    digest = sha256()
    with copy_path.open('rb') as source, path.open('wb') as target:
        if source.read(19) != b'PGCOPY\n\xff\r\n\x00' + struct.pack('!ii', 0, 0):
            raise ValueError('Unexpected PostgreSQL COPY header')
        header = source.read(6)
        if len(header) != 6 or struct.unpack('!hi', header) != (1, expected_bytes):
            raise ValueError('Aggregate COPY byte count differs')
        remaining = expected_bytes
        while remaining:
            chunk = source.read(min(CHUNK, remaining))
            if not chunk:
                raise ValueError('Truncated aggregate COPY payload')
            digest.update(chunk)
            target.write(chunk)
            remaining -= len(chunk)
        if source.read(2) != b'\xff\xff' or source.read(1):
            raise ValueError('Unexpected aggregate COPY trailer')
    copy_path.unlink()
    return digest.hexdigest()


def _inventory_items(storage, conn, repository, local, max_item_bytes):
    """Read every individual document once, including aggregate-independent IDs.

    Metadata pagination and byte-bounded payload batches avoid both a query per
    aggregate entry and a batch of many 24 MiB documents. A local SQLite index
    keeps checksum memory independent of repository history length.
    """
    counts = Counter()
    fields = Counter()
    metadata_mirrors = Counter()
    namespace_digest = sha256()
    after = repository.ITEM_PREFIX + '/'
    with conn.cursor() as cursor:
        while True:
            cursor.execute("""
                SELECT name, octet_length(payload), pg_column_size(payload)
                FROM app_kv_store WHERE starts_with(name, %s) AND name > %s
                ORDER BY name LIMIT 256
            """, (repository.ITEM_PREFIX + '/', after))
            metadata = cursor.fetchall()
            if not metadata:
                break
            after = metadata[-1][0]
            batches, batch, size = [], [], 0
            for key, wire_bytes, native_bytes in metadata:
                counts['rows'] += 1
                counts['wire_bytes'] += wire_bytes
                counts['native_value_bytes'] += native_bytes
                if wire_bytes > max_item_bytes:
                    counts['oversized_item'] += 1
                    local.execute('INSERT INTO items(key, state) VALUES (?, ?)', (key, 'oversized_item'))
                    continue
                if batch and (size + wire_bytes > 16 * CHUNK or len(batch) >= 64):
                    batches.append(batch)
                    batch, size = [], 0
                batch.append(key)
                size += wire_bytes
            if batch:
                batches.append(batch)
            for keys in batches:
                cursor.execute('SELECT name, payload FROM app_kv_store WHERE name=ANY(%s) ORDER BY name', (keys,))
                rows = cursor.fetchall()
                if len(rows) != len(keys):
                    raise ValueError('Individual inventory changed within its snapshot')
                for key, raw in rows:
                    value = _load_json_document(key, raw, storage=storage, connection=conn)
                    checksum = content_hash(value)
                    if repository.name in ('strategy_runs', 'strategy_decisions') and isinstance(value, dict):
                        for field, field_value in value.items():
                            fields[field] += len(json.dumps(field_value, ensure_ascii=False, default=str).encode('utf-8'))
                        metadata = value.get('metadata')
                        quality = metadata.get('technical_quality_result') if isinstance(metadata, dict) else None
                        if isinstance(quality, dict):
                            for field, field_value in metadata.items():
                                if field != 'technical_quality_result' and field in quality:
                                    if content_hash(field_value) == content_hash(quality[field]):
                                        metadata_mirrors['exact_fields'] += 1
                                        metadata_mirrors['exact_logical_value_bytes'] += len(json.dumps(field_value, ensure_ascii=False, default=str).encode('utf-8'))
                                    else:
                                        metadata_mirrors['different_fields_preserved'] += 1
                    state = 'valid'
                    identifier = value.get(repository.id_field) if isinstance(value, dict) else None
                    if not isinstance(identifier, str) or not identifier or repository._item_key(identifier) != key:
                        counts['invalid_item_identity'] += 1
                        state = 'invalid_item_identity'
                    else:
                        counts['validated'] += 1
                    local.execute('INSERT INTO items(key, checksum, state) VALUES (?, ?, ?)', (key, checksum, state))
                    namespace_digest.update(key.encode('utf-8') + b'\0' + bytes.fromhex(checksum))
            local.commit()
    return counts, namespace_digest.hexdigest(), dict(fields), dict(metadata_mirrors)


def _audit_repository(storage, conn, repository, max_item_bytes):
    with conn.cursor() as cur, TemporaryDirectory() as directory, closing(
        sqlite3.connect(str(Path(directory) / 'inventory.sqlite'))
    ) as local:
        # All temporary state is local to the operator, never created in PostgreSQL.
        local.execute('CREATE TABLE items(key TEXT PRIMARY KEY, checksum TEXT, state TEXT NOT NULL, paired INTEGER NOT NULL DEFAULT 0)')
        local.execute('CREATE TABLE seen(key TEXT PRIMARY KEY)')
        local.execute('CREATE TABLE identical_unindexed(key TEXT PRIMARY KEY)')
        cur.execute("""
            SELECT octet_length(payload), pg_column_size(payload)
            FROM app_kv_store WHERE name=%s
        """, (repository.key,))
        sizes = cur.fetchone()
        if sizes is None:
            return {'name': repository.key, 'status': 'ABSENT'}
        logical_bytes, native_bytes = sizes

        # Preserve the discovery audit independently of content equality. The
        # bounded live index is not a complete replacement for legacy history.
        cur.execute("SELECT payload FROM app_kv_store WHERE name=%s", (repository.INDEX_KEY,))
        index_row = cur.fetchone()
        index = json.loads(index_row[0]) if index_row else []
        if not isinstance(index, list):
            raise ValueError(f'Expected index array: {repository.INDEX_KEY}')
        indexed_keys = set()
        invalid_index_entries = 0
        for entry in index:
            if isinstance(entry, dict):
                item_key = entry.get('item_key')
                identifier = entry.get(repository.id_field)
                if isinstance(identifier, str) and identifier and (not item_key or item_key == repository._item_key(identifier)):
                    indexed_keys.add(repository._item_key(identifier))
                    continue
            invalid_index_entries += 1

        path = Path(directory) / 'aggregate.json'
        aggregate_digest = _copy_aggregate(cur, repository.key, path, logical_bytes)
        inventory, item_digest, fields, metadata_mirrors = _inventory_items(storage, conn, repository, local, max_item_bytes)
        results = Counter()
        order = sha256()
        last_keepalive = monotonic()
        for ordinal, entry in enumerate(storage._iter_local_json_array(path, strict=True)):
            # A small number of large records can take longer than the server's
            # idle cutoff. Keep this same read-only snapshot alive by elapsed
            # time, including records rejected below for an invalid identity.
            if ordinal % 1000 == 0 or monotonic() - last_keepalive >= 5:
                local.commit()
                cur.execute('SELECT 1')
                last_keepalive = monotonic()
            checksum = content_hash(entry)
            order.update(bytes.fromhex(checksum))
            identifier = entry.get(repository.id_field) if isinstance(entry, dict) else None
            if not isinstance(identifier, str) or not identifier:
                results['invalid_identity'] += 1
                continue
            key = repository._item_key(identifier)
            if local.execute('INSERT OR IGNORE INTO seen(key) VALUES (?)', (key,)).rowcount == 0:
                results['repeated_identity'] += 1
            item = local.execute('SELECT checksum, state FROM items WHERE key=?', (key,)).fetchone()
            if item is None:
                results['legacy_only'] += 1
            else:
                local.execute('UPDATE items SET paired=1 WHERE key=?', (key,))
                if item[1] != 'valid':
                    results[item[1]] += 1
                elif item[0] == checksum:
                    results['identical'] += 1
                    if key not in indexed_keys:
                        local.execute('INSERT OR IGNORE INTO identical_unindexed(key) VALUES (?)', (key,))
                else:
                    results['different'] += 1
        local.commit()
        unpaired = local.execute('SELECT COUNT(*) FROM items WHERE paired=0').fetchone()[0]
        unindexed = local.execute('SELECT COUNT(*) FROM identical_unindexed').fetchone()[0]
        incomplete = inventory['oversized_item'] or inventory['invalid_item_identity'] or invalid_index_entries
        return {
            'name': repository.key,
            'status': 'INCOMPLETE' if incomplete else 'AUDITED',
            'bytes': logical_bytes,
            'native_value_bytes': native_bytes,
            'aggregate_sha256': aggregate_digest,
            'row_order_sha256': order.hexdigest(),
            'records': dict(results),
            'aggregate_rows': sum(count for kind, count in results.items() if kind != 'repeated_identity'),
            'individual_rows': inventory['rows'],
            'individual_without_aggregate_id': unpaired,
            'identical_ids_outside_index': unindexed,
            'individual_inventory': dict(inventory),
            'individual_content_sha256': item_digest,
            'strategy_top_level_logical_value_bytes': fields,
            'strategy_metadata_mirrors': metadata_mirrors,
            'invalid_index_entries': invalid_index_entries,
            'coverage': 'all aggregate elements and all individual namespace documents',
        }


def audit_all(storage, repositories, *, max_item_bytes=DEFAULT_ITEM_MIB * CHUNK, statement_timeout_seconds=5, emit=None):
    """Compare every selected repository in one repeatable, read-only snapshot."""
    if not 1 <= statement_timeout_seconds <= 120:
        raise ValueError("Statement timeout must be between 1 and 120 seconds")
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            cur.execute("SELECT set_config('statement_timeout', %s, true)", (f"{statement_timeout_seconds}s",))
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='60s'")
            cur.execute("SHOW server_encoding")
            if cur.fetchone()[0] != 'UTF8':
                raise ValueError('Audit requires a UTF-8 database')
            results = []
            for repository in repositories:
                result = _audit_repository(storage, conn, repository, max_item_bytes)
                results.append(result)
                if emit is not None:
                    emit(result)
            return results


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
    results = audit_all(storage, repositories, max_item_bytes=args.max_item_mib * CHUNK,
                        statement_timeout_seconds=120 if args.isolated_restore else 5,
                        emit=lambda result: print(json.dumps(result), flush=True))
    return 1 if any(result['status'] != 'AUDITED' for result in results) else 0


if __name__ == '__main__':
    raise SystemExit(main())
