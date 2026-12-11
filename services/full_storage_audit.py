"""Payload-free, full-coverage inventory of both authoritative storage tables.

The PostgreSQL transaction is read-only and repeatable. Payload batches have a
raw UTF-8 byte budget; metadata and duplicate indexes live in temporary SQLite.
Known legacy arrays are copied to a temporary file and parsed one element at a
time, never with json.loads on the whole aggregate. COPY itself can buffer one
aggregate-sized protocol message, as documented by _copy_aggregate.

This reports stored JSON syntax and raw SHA-256 matches, not resolved domain
equivalence, historical authority, or permission to remove any row. Nothing in
this module writes to PostgreSQL or resolves references into additional data.
"""

from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time

from tools.audit_repository_duplicates import REPOSITORIES, _copy_aggregate


MIB = 1024 ** 2
AGGREGATE_KEYS = frozenset(repository.ITEM_PREFIX.removesuffix('/items') + '.json'
                           for repository in REPOSITORIES)
TABLES = ('app_kv_store', 'app_jsonl_store')
VALID_STATES = ('VALID_JSON', 'VALID_JSON_ARRAY')


class _SnapshotDeadline(RuntimeError):
    pass


class _ElementBudgetExceeded(ValueError):
    pass


def _namespace(name):
    """Group by directory, limited to two components; root files stay together."""
    parts = name.split('/')
    return '/'.join(parts[:-1][:2]) if len(parts) > 1 else '(root)'


def _reject_constant(_value):
    raise ValueError('Non-finite number is not JSON')


def _check_array_element_sizes(path, limit, checkpoint):
    """Bound element input before the shared decoder can allocate its tree.

    This pass only finds byte boundaries and enforces a budget. JSON syntax is
    checked afterwards by the strict shared array iterator, not by this lexer.
    """
    opened = quoted = escaped = False
    nesting = size = 0
    with path.open('rb') as stream:
        while True:
            checkpoint()
            chunk = stream.read(65536)
            if not chunk:
                return
            for char in chunk:
                if not opened:
                    if char in b' \t\r\n':
                        continue
                    if char != ord('['):
                        raise ValueError('Aggregate is not a JSON array')
                    opened = True
                    continue
                if not quoted and nesting == 0 and char in (ord(','), ord(']')):
                    if char == ord(']'):
                        return
                    size = 0
                    continue
                if size == 0 and char in b' \t\r\n':
                    continue
                size += 1
                if size > limit:
                    raise _ElementBudgetExceeded('Aggregate element exceeds raw byte budget')
                if quoted:
                    if escaped:
                        escaped = False
                    elif char == ord('\\'):
                        escaped = True
                    elif char == ord('"'):
                        quoted = False
                elif char == ord('"'):
                    quoted = True
                elif char in (ord('N'), ord('I')):
                    # NaN/Infinity are accepted by the shared Python decoder,
                    # but are not JSON tokens. Unlike rejecting infinite parsed
                    # floats, this still permits valid numeric text such as
                    # 1e10000. Neither letter is legal outside a JSON string.
                    raise ValueError('Non-finite number is not JSON')
                elif char in (ord('['), ord('{')):
                    nesting += 1
                elif char in (ord(']'), ord('}')):
                    nesting -= 1


def _aggregate_row(storage, cursor, row, path, element_limit, aggregate_limit, checkpoint):
    if row['wire_bytes'] > aggregate_limit:
        return {**row, 'status': 'INCOMPLETE_AGGREGATE_BUDGET'}
    try:
        row['wire_sha256'] = _copy_aggregate(cursor, row['name'], path, row['wire_bytes'])
        checkpoint()
        _check_array_element_sizes(path, element_limit, checkpoint)
        elements = 0
        for _value in storage._iter_local_json_array(path, strict=True):
            checkpoint()
            elements += 1
        return {**row, 'status': 'VALID_JSON_ARRAY', 'json_valid': True,
                'aggregate_elements': elements}
    except _ElementBudgetExceeded:
        return {**row, 'status': 'INCOMPLETE_ARRAY_ELEMENT_BUDGET'}
    except (ValueError, RecursionError, UnicodeError) as exc:
        return {**row, 'status': 'INVALID_JSON', 'json_valid': False,
                'error_type': type(exc).__name__}
    finally:
        path.unlink(missing_ok=True)


def _payload_batches(metadata, maximum):
    batch, size = [], 0
    for entry in metadata:
        wire = entry[2]
        if batch and size + wire > maximum:
            yield batch
            batch, size = [], 0
        batch.append(entry)
        size += wire
    if batch:
        yield batch


def _metadata_page(cursor, table, after, page_rows):
    # Reuse each primary key's native ordering/collation. Forcing C collation
    # would defeat the production en_US.UTF8 name index and repeatedly sort
    # hundreds of thousands of rows. JSONL uses its global id primary key while
    # retaining both name and id in every evidence identity.
    if table == 'app_kv_store':
        where = '' if after is None else 'WHERE name > %s'
        params = (page_rows,) if after is None else (after[0], page_rows)
        cursor.execute('SELECT name, NULL::bigint, octet_length(payload), pg_column_size(payload) '
                       'FROM app_kv_store ' + where + ' ORDER BY name LIMIT %s', params)
    else:
        where = '' if after is None else 'WHERE id > %s'
        params = (page_rows,) if after is None else (after[1], page_rows)
        cursor.execute('SELECT name, id, octet_length(payload), pg_column_size(payload) '
                       'FROM app_jsonl_store ' + where + ' ORDER BY id LIMIT %s', params)
    return cursor.fetchall()


def _fetch_payloads(cursor, table, metadata):
    if table == 'app_kv_store':
        cursor.execute('SELECT name, NULL::bigint, payload FROM app_kv_store '
                       'WHERE name=ANY(%s) ORDER BY name', ([entry[0] for entry in metadata],))
    else:
        cursor.execute('SELECT name, id, payload FROM app_jsonl_store '
                       'WHERE id=ANY(%s) ORDER BY id', ([entry[1] for entry in metadata],))
    values = cursor.fetchall()
    if [(row[0], row[1]) for row in values] != [(row[0], row[1]) for row in metadata]:
        raise RuntimeError('Payload identities differ from the repeatable snapshot inventory')
    return values


def _new_local(path):
    local = sqlite3.connect(str(path))
    local.execute('PRAGMA cache_size=-4096')
    local.execute('PRAGMA temp_store=FILE')
    local.execute('''CREATE TABLE inventory (
        table_name TEXT NOT NULL, name TEXT NOT NULL, row_id INTEGER NOT NULL,
        namespace TEXT NOT NULL, wire_bytes INTEGER NOT NULL, native_bytes INTEGER NOT NULL,
        wire_sha256 TEXT, status TEXT NOT NULL, json_valid INTEGER,
        PRIMARY KEY(table_name, name, row_id))''')
    return local


def audit_all(storage, *, max_document_bytes=64 * MIB, max_batch_bytes=64 * MIB,
              metadata_page_rows=128, statement_timeout_seconds=30,
              max_snapshot_seconds=1800, max_aggregate_bytes=256 * MIB, emit=None):
    """Audit every KV and JSONL row in one bounded, read-only snapshot.

    ``emit`` receives payload-free row, namespace, duplicate_group and
    duplicate_member dictionaries. Stream it to a JSONL file rather than a
    growing Python list for large datasets. The returned summary is bounded;
    it never collects all keys, namespace results, or duplicate memberships.
    Oversize/invalid/unvisited rows make the result INCOMPLETE. A database or
    output failure raises and must never be interpreted as completed coverage.
    """
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Full audit requires authoritative PostgreSQL without local fallback')
    if not (0 < max_document_bytes <= max_batch_bytes <= 128 * MIB):
        raise ValueError('Raw document/batch budgets must be positive and at most 128 MiB')
    if not (1 <= metadata_page_rows <= 1024 and 1 <= statement_timeout_seconds <= 120
            and 0 < max_snapshot_seconds <= 7200 and max_aggregate_bytes > 0):
        raise ValueError('Invalid audit timeout, metadata page size or aggregate budget')
    if emit is None:
        emit = lambda _event: None
    counts, digest = Counter(), sha256()
    result = {'audit_version': 1, 'coverage': 'all rows of app_kv_store and app_jsonl_store',
              'json_scope': 'stored JSON syntax; references and compressed histories are not expanded',
              'duplicates_are_deletion_authority': False, 'rows': 0, 'wire_bytes': 0,
              'native_value_bytes': 0, 'hashed_rows': 0, 'valid_json_rows': 0,
              'max_payload_batch_bytes_observed': 0, 'tables': {},
              'budgets': {'max_document_bytes': max_document_bytes, 'max_batch_bytes': max_batch_bytes,
                          'metadata_page_rows': metadata_page_rows, 'max_snapshot_seconds': max_snapshot_seconds,
                          'statement_timeout_seconds': statement_timeout_seconds,
                          'max_aggregate_bytes': max_aggregate_bytes}}
    started = last_heartbeat = time.monotonic()
    deadline_reached = False
    with TemporaryDirectory(prefix='full-storage-audit-') as directory, closing(
            _new_local(Path(directory) / 'inventory.sqlite')) as local:
        def record(item):
            local.execute('INSERT INTO inventory VALUES (?,?,?,?,?,?,?,?,?)', (
                item['table'], item['name'], item['id'] if item['id'] is not None else -1,
                item['namespace'], item['wire_bytes'], item['native_value_bytes'],
                item['wire_sha256'], item['status'], item['json_valid']))
            counts[item['status']] += 1
            result['rows'] += 1
            result['wire_bytes'] += item['wire_bytes']
            result['native_value_bytes'] += item['native_value_bytes']
            result['hashed_rows'] += int(item['wire_sha256'] is not None)
            result['valid_json_rows'] += int(item['json_valid'] is True)
            table_result = result['tables'][item['table']]
            table_result['rows'] += 1
            table_result['wire_bytes'] += item['wire_bytes']
            table_result['native_value_bytes'] += item['native_value_bytes']
            digest.update(json.dumps(item, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode())
            digest.update(b'\n')
            emit(item)

        with closing(storage._conn()) as conn:
            conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
            with conn, conn.cursor() as cursor:
                cursor.execute("SELECT set_config('statement_timeout', %s, true)",
                               (f'{statement_timeout_seconds}s',))
                cursor.execute("SET LOCAL idle_in_transaction_session_timeout='60s'")
                cursor.execute("SELECT current_database(), transaction_timestamp(), "
                               "pg_database_size(current_database()), current_setting('server_encoding'), "
                               "current_setting('transaction_read_only'), current_setting('transaction_isolation')")
                database, timestamp, database_bytes, encoding, read_only, isolation = cursor.fetchone()
                if encoding != 'UTF8':
                    raise ValueError('Full audit requires a UTF-8 database')
                result.update(database=database, snapshot_at=str(timestamp), database_bytes=database_bytes,
                              transaction_read_only=read_only, transaction_isolation=isolation)
                for table in TABLES:
                    cursor.execute('SELECT count(*), pg_total_relation_size(%s) FROM ' + table, (table,))
                    expected, physical = cursor.fetchone()
                    result['tables'][table] = {'expected_rows': expected, 'rows': 0,
                                               'wire_bytes': 0, 'native_value_bytes': 0,
                                               'physical_relation_bytes': physical}

                def checkpoint():
                    nonlocal last_heartbeat
                    now = time.monotonic()
                    if now - started > max_snapshot_seconds:
                        raise _SnapshotDeadline('Snapshot time budget exceeded')
                    if now - last_heartbeat > 5:
                        cursor.execute('SELECT 1')
                        last_heartbeat = now

                try:
                    for table in TABLES:
                        after = None
                        while True:
                            checkpoint()
                            metadata = _metadata_page(cursor, table, after, metadata_page_rows)
                            if not metadata:
                                break
                            # Process contiguous bounded runs so even emitted
                            # row order agrees with the metadata keyset order.
                            offset = 0
                            while offset < len(metadata):
                                checkpoint()
                                name, row_id, wire, native = metadata[offset]
                                item = {'kind': 'row', 'table': table, 'name': name, 'id': row_id,
                                        'namespace': _namespace(name), 'wire_bytes': wire,
                                        'native_value_bytes': native, 'wire_sha256': None, 'json_valid': None}
                                if table == 'app_kv_store' and name in AGGREGATE_KEYS:
                                    record(_aggregate_row(storage, cursor, item, Path(directory) / 'aggregate.json',
                                                          max_document_bytes, max_aggregate_bytes, checkpoint))
                                    offset += 1
                                    continue
                                if wire > max_document_bytes:
                                    record({**item, 'status': 'INCOMPLETE_OVERSIZED'})
                                    offset += 1
                                    continue
                                pending = []
                                while offset < len(metadata):
                                    row = metadata[offset]
                                    if row[2] > max_document_bytes or (table == 'app_kv_store' and row[0] in AGGREGATE_KEYS):
                                        break
                                    pending.append(row)
                                    offset += 1
                                for batch in _payload_batches(pending, max_batch_bytes):
                                    checkpoint()
                                    result['max_payload_batch_bytes_observed'] = max(
                                        result['max_payload_batch_bytes_observed'], sum(row[2] for row in batch))
                                    for meta, loaded in zip(batch, _fetch_payloads(cursor, table, batch)):
                                        checkpoint()
                                        name, row_id, wire, native = meta
                                        raw = loaded[2]
                                        encoded = raw.encode('utf-8')
                                        if len(encoded) != wire:
                                            raise RuntimeError('UTF-8 payload size differs from metadata')
                                        item = {'kind': 'row', 'table': table, 'name': name, 'id': row_id,
                                                'namespace': _namespace(name), 'wire_bytes': wire,
                                                'native_value_bytes': native,
                                                'wire_sha256': sha256(encoded).hexdigest(),
                                                'status': 'VALID_JSON', 'json_valid': True}
                                        del encoded
                                        try:
                                            json.loads(raw, parse_constant=_reject_constant)
                                        except (ValueError, RecursionError) as exc:
                                            item.update(status='INVALID_JSON', json_valid=False,
                                                        error_type=type(exc).__name__)
                                        record(item)
                                        del raw, loaded
                                local.commit()
                            after = (metadata[-1][0], metadata[-1][1])
                            local.commit()
                except _SnapshotDeadline:
                    deadline_reached = True
                    result['incomplete_reason'] = 'SNAPSHOT_TIME_BUDGET'
        # Release the PostgreSQL snapshot before grouping local metadata.
        local.commit()
        namespace_count = duplicate_groups = duplicate_rows = 0
        for table, namespace, rows, wire, native, valid, hashed in local.execute('''
                SELECT table_name, namespace, count(*), sum(wire_bytes), sum(native_bytes),
                       sum(CASE WHEN json_valid=1 THEN 1 ELSE 0 END),
                       sum(CASE WHEN wire_sha256 IS NOT NULL THEN 1 ELSE 0 END)
                FROM inventory GROUP BY table_name, namespace ORDER BY table_name, namespace'''):
            namespace_count += 1
            emit({'kind': 'namespace', 'table': table, 'namespace': namespace, 'rows': rows,
                  'wire_bytes': wire, 'native_value_bytes': native, 'valid_json_rows': valid,
                  'hashed_rows': hashed})
        local.execute('CREATE INDEX inventory_hash ON inventory(wire_sha256, wire_bytes)')
        for checksum, wire, rows, names, native in local.execute('''
                SELECT wire_sha256, wire_bytes, count(*), count(DISTINCT name), sum(native_bytes)
                FROM inventory WHERE wire_sha256 IS NOT NULL GROUP BY wire_sha256, wire_bytes
                HAVING count(DISTINCT name)>1 ORDER BY wire_sha256, wire_bytes'''):
            duplicate_groups += 1
            duplicate_rows += rows
            emit({'kind': 'duplicate_group', 'wire_sha256': checksum, 'wire_bytes_each': wire,
                  'rows': rows, 'distinct_names': names, 'total_wire_bytes': rows * wire,
                  'total_native_value_bytes': native, 'safe_to_delete': False,
                  'meaning': 'exact raw UTF-8 SHA-256 matches; requires independent semantic review'})
            for table, name, row_id, state in local.execute('''
                    SELECT table_name, name, row_id, status FROM inventory
                    WHERE wire_sha256=? AND wire_bytes=? ORDER BY table_name, name, row_id''', (checksum, wire)):
                emit({'kind': 'duplicate_member', 'wire_sha256': checksum, 'table': table, 'name': name,
                      'id': None if table == 'app_kv_store' else row_id, 'status': state})
    expected = sum(table['expected_rows'] for table in result['tables'].values())
    result.update(expected_rows=expected, unvisited_rows=expected - result['rows'],
                  classifications=dict(counts), coverage_sha256=digest.hexdigest(),
                  namespace_count=namespace_count, duplicate_groups=duplicate_groups,
                  duplicate_rows=duplicate_rows,
                  status='AUDITED' if not deadline_reached and result['valid_json_rows'] == expected
                         and result['hashed_rows'] == expected and result['rows'] == expected else 'INCOMPLETE')
    return result
