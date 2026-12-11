"""Bounded, reversible storage-only migration for explicitly scoped documents."""

from contextlib import closing
from hashlib import sha256
import json
from time import monotonic

from services import compact_history_codec as codec
from services.diagnostic_retention import _bound, _lock

STATE_PREFIX = 'maintenance/compact_history_v1/'
BATCH_SIZE = 6
TIME_BUDGET = 20


def _read_batch(cursor, scope, after, limit):
    cursor.execute("""
        SELECT name FROM app_kv_store
        WHERE name > %s AND starts_with(name, %s)
        ORDER BY name LIMIT %s
    """, (after or scope, scope, limit))
    return [row[0] for row in cursor.fetchall()]


def _candidate(cursor, name, *, restore=False):
    cursor.execute("""
        SELECT payload, pg_column_size(payload) FROM app_kv_store
        WHERE name=%s AND octet_length(payload) BETWEEN %s AND %s
    """, (name, codec.MIN_RAW if not restore else 0, codec.MAX_RAW))
    row = cursor.fetchone()
    if not row or not codec.eligible(name):
        return None
    raw, native_bytes = row
    decoded = codec.decode(json.loads(raw)) if restore or raw.startswith(
        '{"' + codec.MARKER + '":'
    ) else None
    if restore:
        return (raw, decoded, native_bytes) if decoded is not None else None
    if decoded is not None:
        return None
    stored = codec.encode(raw)
    # Old TOAST bytes are already compressed. Require a conservative win even
    # before PostgreSQL applies storage compression to the new representation.
    if stored == raw or len(stored) + 4 >= native_bytes * 0.90:
        return None
    if codec.decode(json.loads(stored)) != raw:
        raise ValueError('Exact restoration failed')
    return raw, stored, native_bytes


def _backup_receipt(cursor, name, mode, source, stored, manifest):
    # The compacted document is also its own byte-exact recovery copy.
    # Keep the original digest separately so recovery is independently audited.
    raw = stored if mode == 'restore' else source
    receipt = {
        'mode': mode, 'name': name, 'manifest': manifest,
        'original_sha256': sha256(raw.encode()).hexdigest(),
        'wire_sha256': sha256(stored.encode()).hexdigest(),
        'before_bytes': len(source.encode()), 'after_bytes': len(stored.encode()),
    }
    key = STATE_PREFIX + 'receipts/' + mode + '/' + sha256(name.encode()).hexdigest() + '.json'
    cursor.execute("""
        INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
        ON CONFLICT(name) DO UPDATE SET payload=EXCLUDED.payload,updated_at=EXCLUDED.updated_at
    """, (key, json.dumps(receipt, separators=(',', ':'))))


def run(storage, *, mode='dry-run', scope, after='', approval='', limit=BATCH_SIZE):
    if scope not in codec.SCOPES or mode not in ('dry-run', 'dry-restore', 'apply', 'restore'):
        raise ValueError('Invalid maintenance scope or mode')
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Maintenance requires authoritative PostgreSQL')
    if after and not (after.startswith(scope) and len(after) <= 512):
        raise ValueError('Invalid resume cursor')
    dry = mode.startswith('dry-')
    restoring = mode in ('dry-restore', 'restore')
    if not dry and not approval:
        raise ValueError('An approved dry-run manifest is required')
    if not 1 <= limit <= BATCH_SIZE:
        raise ValueError('Invalid batch limit')

    result = {'mode': mode, 'scope': scope, 'after': after, 'next': after, 'scanned': 0,
              'documents': [], 'database_bytes': 0, 'complete': False}
    start = monotonic()
    # A dry run never locks or updates application data.
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cursor:
            _bound(cursor)
            if not _lock(cursor):
                result['status'] = 'DEFERRED_REPORT_OR_MAINTENANCE'
                return result
            cursor.execute('SELECT pg_database_size(current_database())')
            result['database_bytes'] = cursor.fetchone()[0]
            names = _read_batch(cursor, scope, after, limit)
            for name in names:
                if monotonic() - start >= TIME_BUDGET:
                    break
                candidate = _candidate(cursor, name, restore=restoring)
                result['scanned'] += 1
                result['next'] = name
                if candidate is None:
                    continue
                raw, stored, native = candidate
                result['documents'].append({
                    'name': name, 'sha256': sha256(raw.encode()).hexdigest(),
                    'before_bytes': len(raw.encode()), 'before_toast_bytes': native,
                    'after_bytes': len(stored.encode()),
                })
        result['complete'] = result['scanned'] == len(names) and len(names) < limit
        result['manifest'] = sha256(json.dumps(result['documents'], sort_keys=True).encode()).hexdigest()
        if dry:
            result['status'] = 'DRY_RUN'
            return result

        if approval != result['manifest']:
            raise ValueError('Current candidates differ from the approved manifest')
        conn.set_session(readonly=False)
        with conn, conn.cursor() as cursor:
            _bound(cursor)
            if not _lock(cursor):
                result['status'] = 'DEFERRED_REPORT_OR_MAINTENANCE'
                return result
            for item in result['documents']:
                if monotonic() - start >= TIME_BUDGET:
                    raise TimeoutError('Maintenance budget exceeded before commit')
                if not _lock(cursor):
                    raise RuntimeError('Report started before maintenance committed')
                name = item['name']
                cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s FOR UPDATE SKIP LOCKED', (name,))
                current = cursor.fetchone()
                if not current or sha256(current[0].encode()).hexdigest() != item['sha256']:
                    raise ValueError('Candidate changed or is currently in use')
                source = current[0]
                stored = codec.decode(json.loads(source)) if mode == 'restore' else codec.encode(source)
                cursor.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (stored, name))
                cursor.execute('SELECT payload, pg_column_size(payload) FROM app_kv_store WHERE name=%s', (name,))
                actual, native = cursor.fetchone()
                if actual != stored or (mode == 'apply' and native >= item['before_toast_bytes']):
                    raise ValueError('Read-back or physical payload-size check failed')
                _backup_receipt(cursor, name, mode, source, stored, approval)
                item['after_toast_bytes'] = native
        result['status'] = 'APPLIED' if mode == 'apply' else 'RESTORED'
        return result
