"""Approved, reversible sharing of one complete canonical/delivery pair."""
from contextlib import closing
from hashlib import sha256
import json
import re
from time import monotonic

from services import canonical_report_storage as canonical
from services import compact_history_codec as codec
from services import storage_references as refs
from services.diagnostic_retention import _bound, _lock
from services.history_storage_audit import AuditBudgetExceeded, _load

RECEIPTS = 'maintenance/canonical_report_references_v1/'
MAX_RAW = codec.MAX_RAW
_RECEIPT_PATH = re.compile(re.escape(RECEIPTS) + r'([0-9a-f]{64})/([0-9a-f]{64})\.json')


def _hash(raw):
    return sha256(raw.encode()).hexdigest()


def _source(loaded):
    value = loaded['value']
    if not isinstance(value, dict):
        return None
    raw = canonical.wire(value)
    if _hash(raw) == loaded['wire_sha256']:
        original_format = 'plain'
    elif _hash(codec.encode(raw)) == loaded['wire_sha256']:
        original_format = 'compact'
    else:
        return None
    return {'wire_sha256': loaded['wire_sha256'], 'native_value_bytes': loaded['native_value_bytes'],
            'value_sha256': refs.content_hash(value), 'original_order': list(value),
            'original_format': original_format}


def _plan(cursor, name):
    record = _load(cursor, name, MAX_RAW)
    if record is None:
        return None, 'MISSING'
    source = _source(record)
    if source is None:
        return None, 'REFERENCED_OR_NONCANONICAL_WIRE_PRESERVED'
    value = record['value']
    canonical.validate_record(name, value)
    delivery_key = canonical.DELIVERY_PREFIX + value['run_id'] + '.json'
    if '/' in value['run_id'] or '\\' in value['run_id']:
        return None, 'INVALID_RUN_ID_PRESERVED'
    delivery = _load(cursor, delivery_key, MAX_RAW)
    if delivery is None:
        return None, 'NO_DELIVERY_COPY'
    delivery_source = _source(delivery)
    if delivery_source is None or not isinstance(delivery['value'], dict):
        return None, 'REFERENCED_OR_NONCANONICAL_DELIVERY_PRESERVED'
    if delivery['value'].get('run_id') != value['run_id']:
        return None, 'DELIVERY_IDENTITY_DIFFERS'
    encoded, target = canonical.encoded_result(value)
    payload = value['payload']
    fields = canonical.matching_fields(delivery['value'], payload, target, exact_wire=True)
    if not fields:
        return None, 'NO_EXACT_LARGE_FIELDS'
    target_plain = canonical.wire(payload)
    target_raw = codec.encode(target_plain)
    existing = _load(cursor, target, MAX_RAW)
    if existing is not None and canonical.wire(existing['value']) != target_plain:
        return None, 'DIFFERENT_SHARED_SERIALIZATION_PRESERVED'
    stored = {
        name: codec.encode(canonical.wire(encoded)),
        delivery_key: canonical.wire(refs.referenced_fields(delivery['value'], fields)),
    }
    sources = {name: source, delivery_key: delivery_source}
    for key, item in sources.items():
        item['after_wire_sha256'] = _hash(stored[key])
    manifest_data = {'sources': sources, 'target': target,
                     'target_sha256': existing['wire_sha256'] if existing else _hash(target_raw),
                     'target_exists': existing is not None, 'fields': fields}
    return {
        'manifest': _hash(json.dumps(manifest_data, sort_keys=True)),
        'sources': sources, 'stored': stored, 'target': target,
        'target_raw': target_raw, 'target_exists': existing is not None,
        'target_wire_sha256': existing['wire_sha256'] if existing else _hash(target_raw),
        'fields': sorted(fields),
        'before_native_value_bytes': sum(item['native_value_bytes'] for item in sources.values()),
    }, 'CANDIDATE'


def _recover(value, source):
    order = source['original_order']
    if (not isinstance(value, dict) or not isinstance(order, list)
            or len(order) != len(set(order)) or set(order) != set(value)):
        raise ValueError('Original report field order is invalid')
    raw = canonical.wire({field: value[field] for field in order})
    if source['original_format'] == 'compact':
        raw = codec.encode(raw)
    elif source['original_format'] != 'plain':
        raise ValueError('Original report wire format is invalid')
    if _hash(raw) != source['wire_sha256']:
        raise ValueError('Report original wire checksum cannot be recovered')
    return raw


class NoNativeGain(ValueError):
    pass


def run(storage, *, name, mode='dry-run', approval=''):
    if not canonical.is_result_name(name) or mode not in {'dry-run', 'apply'}:
        raise ValueError('Expected one canonical result and dry-run/apply mode')
    if not refs.authoritative_postgres(storage):
        raise ValueError('Maintenance requires authoritative PostgreSQL')
    if mode == 'apply' and not approval:
        raise ValueError('An approved manifest is required')
    started = monotonic()
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            _bound(cur)
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='30s'")
            if not _lock(cur):
                return {'status': 'DEFERRED_REPORT_OR_MAINTENANCE', 'name': name}
            try:
                plan, reason = _plan(cur, name)
            except AuditBudgetExceeded:
                return {'status': 'OVERSIZED_PRESERVED', 'name': name}
        if plan is None:
            return {'status': reason, 'name': name}
        result = {key: plan[key] for key in (
            'manifest', 'target', 'target_exists', 'target_wire_sha256',
            'sources', 'fields', 'before_native_value_bytes',
        )}
        result['name'] = name
        if mode == 'dry-run':
            return {**result, 'status': 'DRY_RUN'}
        if approval != plan['manifest']:
            raise ValueError('Current report pair differs from the approved manifest')
        conn.set_session(readonly=False, isolation_level='READ COMMITTED')
        try:
            with conn, conn.cursor() as cur:
                _bound(cur)
                cur.execute("SET LOCAL idle_in_transaction_session_timeout='30s'")
                if not _lock(cur):
                    return {**result, 'status': 'DEFERRED_REPORT_OR_MAINTENANCE'}
                names = sorted(plan['sources'])
                cur.execute('SELECT name,payload FROM app_kv_store WHERE name=ANY(%s) ORDER BY name FOR UPDATE SKIP LOCKED',
                            (names,))
                actual = {key: _hash(raw) for key, raw in cur.fetchall()}
                if len(actual) != len(names) or any(actual[key] != source['wire_sha256'] for key, source in plan['sources'].items()):
                    raise ValueError('Report source changed or is currently in use')
                created = False
                if not plan['target_exists']:
                    cur.execute("""INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
                        ON CONFLICT(name) DO NOTHING RETURNING name""", (plan['target'], plan['target_raw']))
                    created = cur.fetchone() is not None
                target = _load(cur, plan['target'], MAX_RAW, lock=True)
                if target is None or target['wire_sha256'] != plan['target_wire_sha256']:
                    raise ValueError('Canonical shared source changed')
                if monotonic() - started > 30 or not _lock(cur):
                    raise TimeoutError('Report maintenance budget or report lock changed')
                for key, raw in plan['stored'].items():
                    cur.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (raw, key))
                after_native = target['native_value_bytes'] if created else 0
                for key, source in plan['sources'].items():
                    value = _load(cur, key, MAX_RAW)
                    if value['wire_sha256'] != source['after_wire_sha256']:
                        raise ValueError('Shared report read-back differs')
                    _recover(value['value'], source)
                    after_native += value['native_value_bytes']
                receipt_key = RECEIPTS + _hash(name) + '/' + plan['manifest'] + '.json'
                receipt = {**result, 'sources': plan['sources'], 'created_target': created,
                           'after_native_value_bytes': after_native}
                receipt_wire = canonical.wire(receipt)
                # Include the complete receipt wire and a row/index reserve.
                reserve = len(receipt_wire.encode()) + (2 if created else 1) * 512
                if after_native + reserve >= plan['before_native_value_bytes']:
                    raise NoNativeGain('Shared report does not reduce native values plus receipt reserve')
                if not _lock(cur):
                    raise RuntimeError('Report started before maintenance commit')
                cur.execute("""INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
                    ON CONFLICT(name) DO NOTHING""", (receipt_key, receipt_wire))
                cur.execute('SELECT pg_column_size(payload) FROM app_kv_store WHERE name=%s', (receipt_key,))
                receipt_native = cur.fetchone()[0]
                result.update(after_document_native_value_bytes=after_native,
                              after_native_value_bytes=after_native + receipt_native,
                              receipt_native_value_bytes=receipt_native, overhead_reserve_bytes=reserve,
                              native_value_bytes_released=plan['before_native_value_bytes'] - after_native - receipt_native,
                              receipt=receipt_key)
            return {**result, 'status': 'APPLIED'}
        except NoNativeGain:
            return {**result, 'status': 'NO_NATIVE_GAIN_ROLLED_BACK'}


def restore(storage, *, receipt_key, mode='dry-restore', approval=''):
    receipt_path = _RECEIPT_PATH.fullmatch(receipt_key) if isinstance(receipt_key, str) else None
    if not receipt_path or mode not in {'dry-restore', 'restore'}:
        raise ValueError('Invalid report recovery request')
    if not refs.authoritative_postgres(storage):
        raise ValueError('Recovery requires authoritative PostgreSQL')
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=mode == 'dry-restore', isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            _bound(cur)
            if not _lock(cur):
                return {'status': 'DEFERRED_REPORT_OR_MAINTENANCE'}
            cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (receipt_key,))
            row = cur.fetchone()
            if row is None:
                raise ValueError('Recovery receipt is missing')
            manifest = _hash(row[0])
            if mode == 'restore' and approval != manifest:
                raise ValueError('The exact report recovery receipt must be approved')
            receipt = json.loads(row[0])
            names = sorted(receipt['sources'])
            if (len(names) != 2 or not canonical.is_result_name(names[0])
                    or not canonical.is_delivery_name(names[1])
                    or receipt.get('name') != names[0]
                    or receipt_path[1] != _hash(names[0])
                    or receipt_path[2] != receipt.get('manifest')):
                raise ValueError('Recovery receipt is outside report pair scope')
            originals, values = {}, {}
            for name in names:
                if mode == 'restore':
                    cur.execute('SELECT name FROM app_kv_store WHERE name=%s FOR UPDATE SKIP LOCKED', (name,))
                    if cur.fetchone() is None:
                        raise ValueError('Report recovery source is in use')
                value = _load(cur, name, MAX_RAW, lock=mode == 'restore')
                source = receipt['sources'][name]
                if value is None or value['wire_sha256'] != source['after_wire_sha256']:
                    raise ValueError('Report recovery source changed; preserve newer state')
                values[name] = value['value']
                originals[name] = _recover(value['value'], source)
            canonical.validate_record(names[0], values[names[0]])
            run_id = values[names[0]]['run_id']
            if names[1] != canonical.DELIVERY_PREFIX + run_id + '.json' or values[names[1]].get('run_id') != run_id:
                raise ValueError('Recovery receipt report identities differ')
            if mode == 'restore':
                if not _lock(cur):
                    raise RuntimeError('Report started before recovery commit')
                for name, raw in originals.items():
                    cur.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (raw, name))
                    cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (name,))
                    if cur.fetchone()[0] != raw:
                        raise ValueError('Report recovery read-back differs')
            return {'status': 'RESTORED' if mode == 'restore' else 'DRY_RESTORE',
                    'manifest': manifest, 'sources': len(originals), 'immutable_target_retained': True}
