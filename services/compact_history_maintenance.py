"""Bounded, reversible storage-only migration for explicitly scoped documents."""

from contextlib import closing
from collections import Counter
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


def _inspect(cursor, name, *, restore=False):
    """Classify every visited row, including rows intentionally left unchanged."""
    cursor.execute("""
        SELECT octet_length(payload), pg_column_size(payload), left(payload, 96)
        FROM app_kv_store WHERE name=%s
    """, (name,))
    row = cursor.fetchone()
    detail = {'name': name, 'classification': 'missing', 'wire_bytes': 0, 'native_value_bytes': 0}
    if not row:
        return detail, None
    size, native_bytes, prefix = row
    detail.update(wire_bytes=size, native_value_bytes=native_bytes)
    if not codec.eligible(name):
        detail['classification'] = 'outside_document_scope'
        return detail, None
    if size > codec.MAX_RAW:
        detail['classification'] = 'oversized_preserved'
        return detail, None
    encoded = codec.MARKER in prefix
    if size < codec.MIN_RAW and not encoded:
        detail['classification'] = 'small_preserved' if not restore else 'plain_preserved'
        return detail, None
    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (name,))
    row = cursor.fetchone()
    if row is None:
        detail['classification'] = 'missing'
        return detail, None
    raw = row[0]
    detail['sha256'] = sha256(raw.encode()).hexdigest()
    decoded = codec.decode(json.loads(raw)) if restore or encoded else None
    if restore:
        detail['classification'] = 'candidate' if decoded is not None else 'plain_preserved'
        return detail, (raw, decoded, native_bytes) if decoded is not None else None
    if decoded is not None:
        detail['classification'] = 'already_compact'
        return detail, None
    stored = codec.encode(raw)
    # Old TOAST bytes are already compressed. Require a conservative win even
    # before PostgreSQL applies storage compression to the new representation.
    # Reserve space for the immutable receipt and its heap/index entry before
    # declaring a candidate; a tiny value saving must not grow the database.
    if stored == raw or len(stored) + 2048 >= native_bytes * 0.90:
        detail['classification'] = 'insufficient_native_saving'
        return detail, None
    if codec.decode(json.loads(stored)) != raw:
        raise ValueError('Exact restoration failed')
    detail['classification'] = 'candidate'
    return detail, (raw, stored, native_bytes)


def _candidate(cursor, name, *, restore=False):
    return _inspect(cursor, name, restore=restore)[1]


def _backup_receipt(cursor, name, mode, source, stored, manifest, before_native, after_native):
    # The compacted document is also its own byte-exact recovery copy.
    # Keep the original digest separately so recovery is independently audited.
    raw = stored if mode == 'restore' else source
    receipt = {
        'mode': mode, 'name': name, 'manifest': manifest,
        'original_sha256': sha256(raw.encode()).hexdigest(),
        'wire_sha256': sha256(stored.encode()).hexdigest(),
        'before_bytes': len(source.encode()), 'after_bytes': len(stored.encode()),
        'before_native_value_bytes': before_native, 'after_native_value_bytes': after_native,
    }
    key = STATE_PREFIX + 'receipts/' + mode + '/' + sha256(name.encode()).hexdigest() + '/' + manifest + '.json'
    cursor.execute("""
        INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
        ON CONFLICT(name) DO NOTHING
    """, (key, json.dumps(receipt, separators=(',', ':'))))
    cursor.execute('SELECT pg_column_size(payload) FROM app_kv_store WHERE name=%s', (key,))
    return key, cursor.fetchone()[0]


def run(storage, *, mode='dry-run', scope, after='', approval='', limit=BATCH_SIZE,
        max_candidate_bytes=None):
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
              'documents': [], 'observations': [], 'classifications': {},
              'scanned_wire_bytes': 0, 'scanned_native_value_bytes': 0,
              'database_bytes': 0, 'complete': False}
    start = monotonic()
    candidate_bytes = 0
    # A dry run never locks or updates application data.
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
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
                observation, candidate = _inspect(cursor, name, restore=restoring)
                if candidate is not None:
                    candidate_bytes += observation['wire_bytes']
                    if max_candidate_bytes is not None and candidate_bytes > max_candidate_bytes:
                        break
                result['observations'].append(observation)
                result['scanned_wire_bytes'] += observation['wire_bytes']
                result['scanned_native_value_bytes'] += observation['native_value_bytes']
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
        result['classifications'] = dict(Counter(item['classification'] for item in result['observations']))
        # Bind approval to its scope and operation even for an empty batch.
        manifest = {'operation': 'restore' if restoring else 'apply', 'scope': scope,
                    'after': after, 'next': result['next'], 'documents': result['documents']}
        result['manifest'] = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        if dry:
            result['status'] = 'DRY_RUN'
            return result

        if approval != result['manifest']:
            raise ValueError('Current candidates differ from the approved manifest')
        conn.set_session(readonly=False, isolation_level='READ COMMITTED')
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
                receipt_key, receipt_native = _backup_receipt(
                    cursor, name, mode, source, stored, approval, item['before_toast_bytes'], native)
                if mode == 'apply' and native + receipt_native + 512 >= item['before_toast_bytes']:
                    raise ValueError('Native gain does not cover receipt and row overhead')
                item['after_toast_bytes'] = native
                item['receipt_native_value_bytes'] = receipt_native
                item['receipt'] = receipt_key
        result['status'] = 'APPLIED' if mode == 'apply' else 'RESTORED'
        result['native_value_bytes_released'] = sum(
            item['before_toast_bytes'] - item['after_toast_bytes'] - item['receipt_native_value_bytes']
            for item in result['documents'])
        return result
