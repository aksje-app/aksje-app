"""Replace only proven NOK input copies with existing immutable references.

No new domain payload is created, no source target is removed, and the decoded
preparation is checked before and after each update in the same transaction.
The scope excludes journals, learning receipts and all Learning 2.0 stores.
"""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import re
from time import monotonic

from repositories.application import MarketSnapshotRepository
from services import compact_history_codec as codec
from services import storage_references as refs
from services.diagnostic_retention import _bound, _lock
from services.history_storage_audit import AuditBudgetExceeded, _load

SCOPE = codec.SCOPES[1]
RECEIPTS = 'maintenance/nok_preparation_references_v1/'
MAX_BATCH = 3
_RECEIPT_PATH = re.compile(re.escape(RECEIPTS) + r'([0-9a-f]{64})/([0-9a-f]{64})\.json')


def _wire(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def _ordered(value, order):
    if (not isinstance(value, dict) or not isinstance(order, list)
            or any(not isinstance(field, str) for field in order)
            or len(order) != len(set(order)) or set(order) != set(value)):
        raise ValueError('Invalid original NOK field order')
    return {field: value[field] for field in order}


def _recover(value, recipe):
    """Replay only recorded object-root orders, preserving every nested value."""
    field_orders = recipe.get('referenced_field_orders', {})
    if (not isinstance(field_orders, dict)
            or set(field_orders).difference(recipe['fields'])):
        raise ValueError('Invalid referenced NOK field order recipe')
    restored = dict(value)
    for field, order in field_orders.items():
        restored[field] = _ordered(restored[field], order)
    raw = _wire(_ordered(restored, recipe['original_order']))
    if recipe['original_format'] == 'compact':
        raw = codec.encode(raw)
    elif recipe['original_format'] != 'plain':
        raise ValueError('Invalid original NOK wire format')
    if sha256(raw.encode()).hexdigest() != recipe['wire_sha256']:
        raise ValueError('Exact original NOK wire checksum cannot be reconstructed')
    return raw


def _plan(cursor, name, *, lock=False):
    loaded = _load(cursor, name, codec.MAX_RAW, lock=lock)
    if loaded is None:
        return {'name': name, 'classification': 'missing'}, None
    prepared = loaded.pop('value')
    detail = {'name': name, **loaded, 'classification': 'no_exact_existing_target'}
    if not isinstance(prepared, dict) or not codec.eligible(name):
        return {**detail, 'classification': 'invalid_preserved'}, None
    original = _wire(prepared)
    if sha256(original.encode()).hexdigest() == loaded['wire_sha256']:
        original_format = 'plain'
    elif sha256(codec.encode(original).encode()).hexdigest() == loaded['wire_sha256']:
        original_format = 'compact'
    else:
        # This first migration handles plain or losslessly packed preparations.
        # Existing reference layouts require their own serialization recipe.
        return {**detail, 'classification': 'referenced_or_noncanonical_wire_preserved'}, None
    fields, field_orders = {}, {}
    snapshot = prepared.get('market_snapshot')
    run = prepared.get('parallel_strategy_run')
    for field, value, key in (
        ('market_snapshot', snapshot,
         MarketSnapshotRepository._item_key(snapshot['snapshot_id'])
         if isinstance(snapshot, dict) and snapshot.get('snapshot_id') else None),
        ('parallel_strategy_run', run,
         refs.version_key(run) if isinstance(run, dict) and run.get('strategy_run_id') else None),
    ):
        if key is None:
            continue
        target = _load(cursor, key, codec.MAX_RAW, lock=lock)
        if target is None:
            continue
        target_value = target['value']
        if not isinstance(target_value, dict) or set(target_value) != set(value):
            continue
        order = list(value)
        # The strategy reference resolver moves its referenced decisions field
        # to the end of the run object. Reorder this one object root only, then
        # demand exact serialization of every nested field and array. Canonical
        # hash equality alone would conceal additional order/value differences.
        if _wire(_ordered(target_value, order)) == _wire(value):
            fields[field] = refs.reference(key, value)
            if list(target_value) != order:
                field_orders[field] = order
    if not fields:
        return detail, None
    encoded = refs.referenced_fields(prepared, fields)
    wire = codec.encode(json.dumps(encoded, ensure_ascii=False, default=str))
    if len(wire.encode()) + 4 >= loaded['native_value_bytes'] * 0.90:
        return {**detail, 'classification': 'insufficient_native_saving'}, None
    detail.update(classification='candidate', value_sha256=refs.content_hash(prepared),
                  after_wire_bytes=len(wire.encode()), after_wire_sha256=sha256(wire.encode()).hexdigest(),
                  original_format=original_format, original_order=list(prepared),
                  referenced_field_orders=field_orders,
                  fields={field: refs.reference_info(value) for field, value in fields.items()})
    reserve = len(_wire({**detail, 'manifest': '0' * 64, 'decoded_value_unchanged': True,
                         'after_native_value_bytes': len(wire.encode()) + 4}).encode()) + 1024
    detail['overhead_reserve_bytes'] = reserve
    if len(wire.encode()) + 4 + reserve >= loaded['native_value_bytes'] * 0.90:
        return {**detail, 'classification': 'insufficient_native_saving'}, None
    return detail, wire


def run(storage, *, mode='dry-run', after='', limit=MAX_BATCH, approval=''):
    if mode not in {'dry-run', 'apply'} or not 1 <= limit <= MAX_BATCH:
        raise ValueError('Invalid maintenance mode or batch size')
    if after and (not after.startswith(SCOPE) or len(after) > 512):
        raise ValueError('Invalid resume cursor')
    if not refs.authoritative_postgres(storage):
        raise ValueError('Maintenance requires authoritative PostgreSQL')
    if mode == 'apply' and not approval:
        raise ValueError('An approved manifest is required')
    result = {'scope': SCOPE, 'mode': mode, 'after': after, 'next': after,
              'observations': [], 'documents': [], 'scanned': 0, 'complete': False}
    start = monotonic()
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            _bound(cur)
            if not _lock(cur):
                return {**result, 'status': 'DEFERRED_REPORT_OR_MAINTENANCE'}
            cur.execute("""SELECT name FROM app_kv_store
                WHERE starts_with(name,%s) AND name>%s ORDER BY name LIMIT %s""",
                        (SCOPE, after or SCOPE, limit))
            names = [row[0] for row in cur.fetchall()]
            for name in names:
                if monotonic() - start >= 20:
                    break
                try:
                    detail, wire = _plan(cur, name)
                except AuditBudgetExceeded:
                    detail, wire = {'name': name, 'classification': 'oversized_preserved'}, None
                result['observations'].append(detail)
                result['next'] = name
                result['scanned'] += 1
                if wire is not None:
                    result['documents'].append(detail)
        result['complete'] = result['scanned'] == len(names) and len(names) < limit
        result['classifications'] = dict(Counter(item['classification'] for item in result['observations']))
        manifest = {'scope': SCOPE, 'after': after, 'next': result['next'], 'documents': result['documents']}
        result['manifest'] = sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
        if mode == 'dry-run':
            return {**result, 'status': 'DRY_RUN'}
        if approval != result['manifest']:
            raise ValueError('Current candidates differ from the approved manifest')
        conn.set_session(readonly=False, isolation_level='READ COMMITTED')
        with conn, conn.cursor() as cur:
            _bound(cur)
            if not _lock(cur):
                return {**result, 'status': 'DEFERRED_REPORT_OR_MAINTENANCE'}
            for expected in result['documents']:
                if monotonic() - start >= 40:
                    raise TimeoutError('Maintenance budget exceeded')
                name = expected['name']
                cur.execute('SELECT name FROM app_kv_store WHERE name=%s FOR UPDATE SKIP LOCKED', (name,))
                if cur.fetchone() is None:
                    raise ValueError('Preparation disappeared or is in use')
                actual, wire = _plan(cur, name, lock=True)
                if wire is None or actual != expected:
                    raise ValueError('Preparation or immutable dependency changed')
                if not _lock(cur):
                    raise RuntimeError('Report started during maintenance')
                cur.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (wire, name))
                restored = _load(cur, name, codec.MAX_RAW)
                recovered = _recover(restored['value'], expected)
                if (restored['wire_sha256'] != expected['after_wire_sha256']
                        or refs.content_hash(restored['value']) != expected['value_sha256']
                        or sha256(recovered.encode()).hexdigest() != expected['wire_sha256']
                        or restored['native_value_bytes'] >= expected['native_value_bytes']):
                    raise ValueError('NOK reconstruction or native size verification failed')
                receipt = {**expected, 'after_native_value_bytes': restored['native_value_bytes'],
                           'manifest': approval, 'decoded_value_unchanged': True}
                key = RECEIPTS + sha256(name.encode()).hexdigest() + '/' + approval + '.json'
                receipt_wire = json.dumps(receipt, separators=(',', ':'))
                if restored['native_value_bytes'] + len(receipt_wire.encode()) + 512 >= expected['native_value_bytes']:
                    raise ValueError('NOK native gain does not cover receipt and row overhead')
                cur.execute("""INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
                    ON CONFLICT(name) DO NOTHING""",
                            (key, receipt_wire))
                cur.execute('SELECT pg_column_size(payload) FROM app_kv_store WHERE name=%s', (key,))
                expected['receipt_native_value_bytes'] = cur.fetchone()[0]
                expected['after_native_value_bytes'] = restored['native_value_bytes']
                expected['receipt'] = key
    return {**result, 'status': 'APPLIED', 'native_value_bytes_released': sum(
        item['native_value_bytes'] - item['after_native_value_bytes'] - item['receipt_native_value_bytes']
        for item in result['documents'])}


def restore(storage, *, receipt_key, mode='dry-restore', approval=''):
    """Restore original wire bytes without deleting targets used by other rows."""
    receipt_path = _RECEIPT_PATH.fullmatch(receipt_key) if isinstance(receipt_key, str) else None
    if not receipt_path or mode not in {'dry-restore', 'restore'}:
        raise ValueError('Invalid NOK recovery request')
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
            manifest = sha256(row[0].encode()).hexdigest()
            if mode == 'restore' and approval != manifest:
                raise ValueError('Exact recovery receipt approval is required')
            receipt = json.loads(row[0])
            name = receipt['name']
            if (not name.startswith(SCOPE) or not codec.eligible(name)
                    or receipt_path[1] != sha256(name.encode()).hexdigest()
                    or receipt_path[2] != receipt.get('manifest')):
                raise ValueError('Recovery receipt is outside NOK scope')
            if mode == 'restore':
                cur.execute('SELECT name FROM app_kv_store WHERE name=%s FOR UPDATE SKIP LOCKED', (name,))
                if cur.fetchone() is None:
                    raise ValueError('Recovery source is missing or in use')
            current = _load(cur, name, codec.MAX_RAW, lock=mode == 'restore')
            if current is None or current['wire_sha256'] != receipt['after_wire_sha256']:
                raise ValueError('Recovery source changed; preserve newer state')
            raw = _recover(current['value'], receipt)
            if mode == 'restore':
                if not _lock(cur):
                    raise RuntimeError('Report started before recovery commit')
                cur.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (raw, name))
                cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (name,))
                if cur.fetchone()[0] != raw:
                    raise ValueError('Recovery read-back failed')
            return {'status': 'RESTORED' if mode == 'restore' else 'DRY_RESTORE',
                    'manifest': manifest, 'name': name, 'wire_sha256': receipt['wire_sha256'],
                    'immutable_targets_retained': True}
