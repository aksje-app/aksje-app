"""Complete read-only inventory of report and NOK history, with bounded documents.

Every key in the selected scope receives a classification. An oversized source
or dependency is explicitly INCOMPLETE; it is never counted as a nonduplicate.
Only hashes, sizes and field names leave this audit, never domain payloads.
"""
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
import json

from repositories.application import MarketSnapshotRepository, StrategyRunRepository
from services import compact_history_codec as codec
from services import storage_references as refs


class AuditBudgetExceeded(ValueError):
    pass


def _bytes(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':'), default=str).encode())


def _load(cursor, name, limit, *, lock=False):
    cursor.execute("""
        SELECT octet_length(payload), pg_column_size(payload),
               CASE WHEN octet_length(payload)<=%s THEN payload END
        FROM app_kv_store WHERE name=%s
    """ + (' FOR SHARE' if lock else ''), (limit, name))
    row = cursor.fetchone()
    if row is None:
        return None
    size, native, raw = row
    if raw is None:
        raise AuditBudgetExceeded('Source or reference exceeds the document budget')
    value = json.loads(raw)
    if codec.can_decode(name):
        decoded = codec.decode(value, limit=limit)
        if decoded is not None:
            value = json.loads(decoded)

    reference_bytes = 0

    def load_many(keys):
        nonlocal reference_bytes
        found = {}
        for key in keys:
            cursor.execute("""
                SELECT CASE WHEN octet_length(payload)<=%s THEN payload END
                FROM app_kv_store WHERE name=%s
            """ + (' FOR SHARE' if lock else ''), (limit, key))
            target = cursor.fetchone()
            if target is not None:
                if target[0] is None:
                    raise AuditBudgetExceeded('Reference exceeds the document budget')
                target_raw = target[0]
                decoded_target = json.loads(target_raw)
                if codec.can_decode(key):
                    unpacked = codec.decode(decoded_target, limit=limit)
                    if unpacked is not None:
                        target_raw = unpacked
                reference_bytes += len(target_raw.encode())
                if reference_bytes > limit:
                    raise AuditBudgetExceeded('Combined references exceed the document budget')
                if target_raw != target[0]:
                    decoded_target = json.loads(target_raw)
                found[key] = decoded_target
        return found

    if refs.can_contain_references(name) and refs.has_references(value):
        def validate_value(value):
            if _bytes(value) > limit:
                raise AuditBudgetExceeded('Expanded document exceeds the document budget')
        value = refs.resolve_references(value, load_many, validate_value=validate_value)
    return {
        'wire_bytes': size, 'native_value_bytes': native,
        'wire_sha256': sha256(raw.encode()).hexdigest(),
        'value': value,
    }


def _comparison(cursor, embedded, key, limit):
    target = _load(cursor, key, limit)
    result = {'target': key, 'embedded_value_bytes': _bytes(embedded)}
    if target is None:
        return {**result, 'classification': 'missing'}
    digest = refs.content_hash(embedded)
    return {**result, 'classification': 'identical' if refs.content_hash(target['value']) == digest else 'different',
            'embedded_sha256': digest, 'target_wire_sha256': target['wire_sha256']}


def inspect(cursor, name, limit):
    loaded = _load(cursor, name, limit)
    if loaded is None:
        return {'name': name, 'status': 'MISSING'}
    value = loaded.pop('value')
    result = {'name': name, 'status': 'AUDITED', **loaded,
              'value_sha256': refs.content_hash(value), 'comparisons': {}}
    if not isinstance(value, dict):
        return {**result, 'status': 'INVALID_DOCUMENT'}
    result['fields'] = {field: _bytes(item) for field, item in value.items()}
    if name.startswith(codec.SCOPES[0]):
        payload = value.get('payload')
        if not isinstance(payload, dict):
            return {**result, 'status': 'INVALID_DOCUMENT'}
        # The domain's content_hash uses UTF-8, unlike storage reference hashes.
        domain_hash = sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                       separators=(',', ':'), default=str).encode()).hexdigest()
        result['canonical_hash_valid'] = domain_hash == value.get('content_hash')
        if not result['canonical_hash_valid']:
            result['status'] = 'CANONICAL_CHECKSUM_MISMATCH'
        run_id = value.get('run_id')
        if not isinstance(run_id, str) or '/' in run_id or '\\' in run_id or not run_id:
            return {**result, 'status': 'INVALID_DOCUMENT'}
        key = 'market_intelligence/runs/' + run_id + '.json'
        delivery = _load(cursor, key, limit)
        result['delivery_present'] = delivery is not None
        other = delivery['value'] if delivery and isinstance(delivery['value'], dict) else {}
        for field, item in payload.items():
            result['comparisons'][field] = {
                'classification': ('missing' if field not in other else
                                   'identical' if refs.content_hash(item) == refs.content_hash(other[field]) else 'different'),
                'embedded_value_bytes': _bytes(item),
            }
    elif name.startswith(codec.SCOPES[1]):
        snapshot, run = value.get('market_snapshot'), value.get('parallel_strategy_run')
        if isinstance(snapshot, dict) and snapshot.get('snapshot_id'):
            result['comparisons']['market_snapshot'] = _comparison(
                cursor, snapshot, MarketSnapshotRepository._item_key(snapshot['snapshot_id']), limit)
        if isinstance(run, dict) and run.get('strategy_run_id'):
            result['comparisons']['parallel_strategy_run'] = _comparison(
                cursor, run, StrategyRunRepository._item_key(run['strategy_run_id']), limit)
            result['comparisons']['immutable_strategy_version'] = _comparison(
                cursor, run, refs.version_key(run), limit)
    else:
        result['independent_learning_model_retained'] = True
    return result


def audit_scope(storage, scope, *, max_document_bytes=codec.MAX_RAW, emit=None):
    """Audit every row of one scope in one repeatable snapshot, no sampling."""
    if scope not in codec.SCOPES or max_document_bytes <= 0:
        raise ValueError('Invalid history scope or budget')
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Audit requires authoritative PostgreSQL')
    counts, fields, comparisons = Counter(), Counter(), defaultdict(Counter)
    dataset = sha256()
    result = {'scope': scope, 'rows': 0, 'wire_bytes': 0, 'native_value_bytes': 0}
    after = scope
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='10s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='60s'")
            cur.execute('SELECT current_database(), transaction_timestamp(), pg_database_size(current_database())')
            database, timestamp, database_bytes = cur.fetchone()
            result.update(database=database, snapshot_at=str(timestamp), database_bytes=database_bytes)
            while True:
                cur.execute("""SELECT name, octet_length(payload), pg_column_size(payload)
                    FROM app_kv_store WHERE starts_with(name,%s) AND name>%s
                    ORDER BY name LIMIT 64""", (scope, after))
                page = cur.fetchall()
                if not page:
                    break
                for name, wire, native in page:
                    result['rows'] += 1
                    result['wire_bytes'] += wire
                    result['native_value_bytes'] += native
                    try:
                        item = inspect(cur, name, max_document_bytes)
                    except AuditBudgetExceeded:
                        item = {'name': name, 'status': 'INCOMPLETE_OVERSIZED',
                                'wire_bytes': wire, 'native_value_bytes': native}
                    except (codec.CompactHistoryError, refs.StorageReferenceError, json.JSONDecodeError) as exc:
                        item = {'name': name, 'status': 'INVALID_DOCUMENT_OR_REFERENCE',
                                'wire_bytes': wire, 'native_value_bytes': native,
                                'error_type': type(exc).__name__}
                    counts[item['status']] += 1
                    fields.update(item.get('fields', {}))
                    for field, comparison in item.get('comparisons', {}).items():
                        classification = comparison['classification']
                        comparisons[field][classification + '_rows'] += 1
                        comparisons[field][classification + '_value_bytes'] += comparison['embedded_value_bytes']
                    dataset.update(json.dumps(item, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode())
                    dataset.update(b'\n')
                    if emit is not None:
                        emit(item)
                after = page[-1][0]
    result.update(classifications=dict(counts), field_value_bytes=dict(fields),
                  comparisons={key: dict(value) for key, value in comparisons.items()},
                  coverage_sha256=dataset.hexdigest(), last_key=after,
                  status='AUDITED' if counts.get('AUDITED', 0) == result['rows'] else 'INCOMPLETE')
    return result
