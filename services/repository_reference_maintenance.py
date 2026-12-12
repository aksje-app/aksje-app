"""Conservative, manifest-approved deduplication of historical strategy results.

Only exact raw duplicates are aliased. Each completed run remains independently
addressable; immutable shared versions retain every embedded decision, including
versions which differ from the current decision item. No aggregate, index,
financial history, Learning 2.0 record or restart state is deleted.
"""
from contextlib import closing
from hashlib import sha256
import json
import re
from time import monotonic

from repositories.application import StrategyDecisionRepository, StrategyRunRepository
from services.diagnostic_retention import _bound, _lock
from services import compact_history_codec as codec
from services.storage_references import (
    FIELDS, content_hash, has_references, reference, reference_info, referenced_fields, resolve_references, version_key,
)
from services.storage_service import _load_json_document

RUN_SCOPE = StrategyRunRepository.ITEM_PREFIX + '/'
DECISION_SCOPE = StrategyDecisionRepository.ITEM_PREFIX + '/'
STATE_PREFIX = 'maintenance/repository_references_v1/'
MAX_RAW = 24 * 1024**2
TIME_BUDGET = 25


def _wire(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def _digest(raw):
    return sha256(raw.encode('utf-8')).hexdigest()


def _restore_wire(value, order):
    if order:
        if not isinstance(value, dict) or set(order) != set(value):
            raise ValueError('Recovered source fields differ')
        value = {key: value[key] for key in order}
    return _wire(value)


def _metadata(cursor, keys, *, lock=False):
    result = {}
    # Source bytes never cross the wire here. SHA-256 comparisons establish
    # exact duplication; IDs alone are insufficient.
    for offset in range(0, len(keys), 128):
        cursor.execute("""
            SELECT name, octet_length(payload), pg_column_size(payload),
                   encode(sha256(convert_to(payload, 'UTF8')), 'hex')
            FROM app_kv_store WHERE name=ANY(%s) ORDER BY name
        """ + (' FOR SHARE' if lock else ''), (keys[offset:offset + 128],))
        result.update({row[0]: {'bytes': row[1], 'native': row[2], 'sha256': row[3]} for row in cursor.fetchall()})
    return result


def _reference_wire_value(name, raw):
    value = json.loads(raw)
    if codec.can_decode(name):
        decoded = codec.decode(value, limit=MAX_RAW)
        if decoded is not None:
            value = json.loads(decoded)
    return value


def _dependencies(cursor, documents):
    """Record every pre-existing nested reference so apply can lock its version."""
    pending = list(documents.values())
    visited = set(documents)
    result = {}
    for depth in range(9):
        wanted = set()
        for value in pending:
            if not has_references(value):
                continue
            info = reference_info(value)
            if info is not None:
                wanted.add(info[0])
            else:
                for field in value[FIELDS]['fields'].values():
                    for pointer in field if isinstance(field, list) else [field]:
                        wanted.add(reference_info(pointer)[0])
        wanted.difference_update(visited)
        if not wanted:
            return result
        if len(visited) + len(wanted) > 10000 or depth == 8:
            raise ValueError('Reference dependency budget exceeded')
        metadata = _metadata(cursor, sorted(wanted))
        if set(metadata) != wanted or any(row['bytes'] > MAX_RAW for row in metadata.values()):
            raise ValueError('Reference dependency is missing or oversized')
        result.update(metadata)
        pending = []
        for key in sorted(wanted):
            cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
            pending.append(_reference_wire_value(key, cursor.fetchone()[0]))
        visited.update(wanted)
    raise ValueError('Reference dependency nesting exceeded')


def _plan_run(storage, conn, cursor, name):
    cursor.execute("""SELECT payload, pg_column_size(payload) FROM app_kv_store
                      WHERE name=%s AND octet_length(payload)<=%s""", (name, MAX_RAW))
    row = cursor.fetchone()
    if not row:
        return None, 'MISSING_OR_OVERSIZED'
    raw, native = row
    value = json.loads(raw)
    if has_references(value):
        return None, 'ALREADY_REFERENCED'
    if not isinstance(value, dict) or _wire(value) != raw:
        return None, 'NONCANONICAL_WIRE_PRESERVED'
    run_id = value.get('strategy_run_id')
    if not isinstance(run_id, str) or StrategyRunRepository._item_key(run_id) != name:
        return None, 'INVALID_RUN_IDENTITY_PRESERVED'
    decisions = value.get('decisions')
    if not isinstance(decisions, list) or not decisions or not all(isinstance(item, dict) for item in decisions):
        return None, 'NO_DECISION_ARRAY'

    targets = {}
    decision_refs = []
    originals = {}
    duplicate_raw_bytes = 0
    for decision in decisions:
        target_key = version_key(decision)
        target_raw = _wire(decision)
        if target_key in targets and targets[target_key] != target_raw:
            # Canonical equality can hide field-order differences. This tool
            # promises exact byte restoration and therefore leaves them alone.
            return None, 'DIFFERENT_SERIALIZATION_PRESERVED'
        targets[target_key] = target_raw
        decision_refs.append(reference(target_key, decision))
        decision_id = decision.get('decision_id')
        if isinstance(decision_id, str) and decision_id:
            source_key = StrategyDecisionRepository._item_key(decision_id)
            if source_key in originals and (originals[source_key].get('ambiguous') or originals[source_key]['sha256'] != _digest(target_raw)):
                # A run may contain multiple historical versions of one ID;
                # retain both immutable versions, but do not replace that item.
                originals[source_key]['ambiguous'] = True
            else:
                originals[source_key] = {'sha256': _digest(target_raw), 'target': target_key, 'raw': target_raw}

    current = _metadata(cursor, sorted(originals))
    sources = {}
    for key, original in originals.items():
        actual = current.get(key)
        if actual and not original.get('ambiguous') and actual['sha256'] == original['sha256']:
            duplicate_raw_bytes += actual['bytes']
            sources[key] = {'sha256': actual['sha256'], 'native': actual['native'],
                            'target': original['target'], 'order': []}
    run_target = version_key(value)
    encoded_run = referenced_fields(value, {'decisions': decision_refs})
    targets[run_target] = _wire(encoded_run)
    existing = _metadata(cursor, sorted(targets))
    if not sources and not existing:
        return None, 'NO_EXACT_INDIVIDUAL_DUPLICATES'
    if run_target in existing:
        # An already published run supplies its own historical decision graph.
        # Do not create unused copies of its embedded decisions just to point a
        # second run item at that existing immutable version.
        required = {run_target, *(item['target'] for item in sources.values())}
        targets = {key: raw for key, raw in targets.items() if key in required}
        existing = {key: meta for key, meta in existing.items() if key in required}
    # Existing immutable records are reused only if their application value and
    # byte restoration agree. Their representation is never overwritten.
    existing_values = {}
    for key, metadata in existing.items():
        if metadata['bytes'] > MAX_RAW:
            return None, 'OVERSIZED_SHARED_VERSION_PRESERVED'
        cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
        target_raw = cursor.fetchone()[0]
        target_value = _load_json_document(key, target_raw, storage=storage, connection=conn)
        if key != run_target and _wire(target_value) != targets[key]:
            return None, 'DIFFERENT_SHARED_SERIALIZATION_PRESERVED'
        if key == run_target and _restore_wire(target_value, list(value)) != raw:
            return None, 'DIFFERENT_SHARED_RUN_PRESERVED'
        existing_values[key] = _reference_wire_value(key, target_raw)

    dependencies = _dependencies(cursor, existing_values)
    sources[name] = {'sha256': _digest(raw), 'native': native, 'target': run_target, 'order': list(value)}
    encoded = {key: json.loads(target) for key, target in targets.items()}
    encoded.update(existing_values)
    def load_planned(keys):
        found = {key: encoded[key] for key in keys if key in encoded}
        missing = [key for key in keys if key not in found]
        if missing:
            found.update(storage._load_reference_targets(missing, connection=conn))
        return found
    resolved = resolve_references(reference(run_target, value), load_planned)
    if _restore_wire(resolved, list(value)) != raw:
        raise ValueError('Proposed shared run cannot restore original bytes')
    target_sha = {key: _digest(targets[key]) for key in targets if key not in existing}
    manifest_data = {
        'run': name, 'sources': sources, 'new_targets': target_sha,
        'existing_targets': {key: item['sha256'] for key, item in existing.items()},
        'nested_dependencies': {key: item['sha256'] for key, item in dependencies.items()},
    }
    return {
        'manifest': _digest(json.dumps(manifest_data, sort_keys=True)),
        'sources': sources, 'targets': targets, 'existing': existing, 'dependencies': dependencies,
        'logical_sha256': content_hash(value),
        'duplicate_raw_bytes': duplicate_raw_bytes,
        'decision_count': len(decisions),
        'before_native_bytes': sum(item['native'] for item in sources.values()),
    }, 'CANDIDATE'


def _plan_decision(storage, conn, cursor, name):
    cursor.execute("""SELECT payload, pg_column_size(payload) FROM app_kv_store
                      WHERE name=%s AND octet_length(payload)<=%s""", (name, MAX_RAW))
    row = cursor.fetchone()
    if not row:
        return None, 'MISSING_OR_OVERSIZED'
    raw, native = row
    value = json.loads(raw)
    if has_references(value):
        return None, 'ALREADY_REFERENCED'
    if not isinstance(value, dict) or _wire(value) != raw:
        return None, 'NONCANONICAL_WIRE_PRESERVED'
    decision_id = value.get('decision_id')
    if not isinstance(decision_id, str) or StrategyDecisionRepository._item_key(decision_id) != name:
        return None, 'INVALID_DECISION_IDENTITY_PRESERVED'
    target = version_key(value)
    existing = _metadata(cursor, [target])
    if target not in existing:
        return None, 'NO_EXISTING_SHARED_VERSION'
    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s AND octet_length(payload)<=%s', (target, MAX_RAW))
    existing_row = cursor.fetchone()
    if not existing_row:
        return None, 'OVERSIZED_SHARED_VERSION_PRESERVED'
    resolved = _load_json_document(target, existing_row[0], storage=storage, connection=conn)
    if _wire(resolved) != raw:
        return None, 'DIFFERENT_SHARED_SERIALIZATION_PRESERVED'
    dependencies = _dependencies(cursor, {target: _reference_wire_value(target, existing_row[0])})
    sources = {name: {'sha256': _digest(raw), 'native': native, 'target': target, 'order': []}}
    manifest_data = {'decision': name, 'sources': sources, 'existing_sha256': existing[target]['sha256'],
                     'nested_dependencies': {key: item['sha256'] for key, item in dependencies.items()}}
    return {
        'manifest': _digest(json.dumps(manifest_data, sort_keys=True)),
        'sources': sources, 'targets': {target: existing_row[0]}, 'existing': existing, 'dependencies': dependencies,
        'logical_sha256': content_hash(value), 'duplicate_raw_bytes': len(raw.encode('utf-8')),
        'decision_count': 1, 'before_native_bytes': native,
    }, 'CANDIDATE'


def _summary(plan, name):
    return {
        'name': name, 'manifest': plan['manifest'], 'source_rows': len(plan['sources']),
        'new_version_rows': len(plan['targets']) - len(plan['existing']),
        'decisions': plan['decision_count'], 'exact_duplicate_wire_bytes': plan['duplicate_raw_bytes'],
        'before_native_value_bytes': plan['before_native_bytes'],
        'logical_sha256': plan['logical_sha256'],
    }


class NoNativeGain(ValueError):
    pass


def run(storage, *, name, mode='dry-run', approval=''):
    scope = next((prefix for prefix in (RUN_SCOPE, DECISION_SCOPE) if name.startswith(prefix)), None)
    if mode not in ('dry-run', 'apply') or scope is None or '/' in name[len(scope):]:
        raise ValueError('Expected one strategy run/decision item and dry-run/apply mode')
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Maintenance requires authoritative PostgreSQL')
    if mode == 'apply' and not approval:
        raise ValueError('An approved manifest is required')
    started = monotonic()
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cursor:
            _bound(cursor)
            cursor.execute("SET LOCAL idle_in_transaction_session_timeout='30s'")
            if not _lock(cursor):
                return {'status': 'DEFERRED_REPORT_OR_MAINTENANCE', 'name': name}
            planner = _plan_run if scope == RUN_SCOPE else _plan_decision
            plan, reason = planner(storage, conn, cursor, name)
        if plan is None:
            return {'status': reason, 'name': name}
        result = _summary(plan, name)
        if mode == 'dry-run':
            return {**result, 'status': 'DRY_RUN'}
        if approval != plan['manifest']:
            raise ValueError('Current sources differ from the approved manifest')
        conn.set_session(readonly=False, isolation_level='READ COMMITTED')
        try:
            with conn, conn.cursor() as cursor:
                _bound(cursor)
                cursor.execute("SET LOCAL idle_in_transaction_session_timeout='30s'")
                if not _lock(cursor):
                    return {**result, 'status': 'DEFERRED_REPORT_OR_MAINTENANCE'}
                keys = sorted(plan['sources'])
                cursor.execute("""SELECT name, encode(sha256(convert_to(payload, 'UTF8')), 'hex')
                    FROM app_kv_store WHERE name=ANY(%s) ORDER BY name FOR UPDATE SKIP LOCKED""", (keys,))
                locked = dict(cursor.fetchall())
                if len(locked) != len(keys) or any(locked[key] != item['sha256'] for key, item in plan['sources'].items()):
                    raise ValueError('Source changed or is currently locked')
                expected_targets = {**plan['existing'], **plan['dependencies']}
                locked_targets = _metadata(cursor, sorted(expected_targets), lock=True)
                if set(locked_targets) != set(expected_targets) or any(
                    locked_targets[key]['sha256'] != row['sha256'] for key, row in expected_targets.items()
                ):
                    raise ValueError('An immutable dependency changed after approval')
                inserted = []
                for key in sorted(plan['targets']):
                    if monotonic() - started >= TIME_BUDGET:
                        raise TimeoutError('Repository maintenance budget exceeded')
                    if key in plan['existing']:
                        continue
                    cursor.execute("""INSERT INTO app_kv_store(name, payload, updated_at)
                        VALUES(%s,%s,NOW()::text) ON CONFLICT(name) DO NOTHING RETURNING name""",
                        (key, plan['targets'][key]))
                    if cursor.fetchone():
                        inserted.append(key)
                    else:
                        # A concurrently published version must match the exact
                        # representation approved here, not merely its key.
                        current = _metadata(cursor, [key], lock=True)[key]
                        if current['sha256'] != _digest(plan['targets'][key]):
                            raise ValueError('Concurrent shared version differs')
                if not _lock(cursor):
                    raise RuntimeError('Report started before maintenance commit')
                source_receipts = {}
                for key, item in plan['sources'].items():
                    pointer = _wire({'__storage_reference_v1__': item['target'].rsplit('/', 1)[-1][:-5]})
                    cursor.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (pointer, key))
                    source_receipts[key] = {**item, 'pointer_sha256': _digest(pointer)}
                after_metadata = _metadata(cursor, sorted(set(keys) | set(inserted)))
                after_native = sum(item['native'] for item in after_metadata.values())
                # New TOAST/chunk and index overhead is not in pg_column_size.
                # Require an additional conservative per-row margin; production
                # pg_database_size remains a separately measured outcome.
                overhead_reserve = (len(inserted) + 1) * 512
                if after_native + overhead_reserve >= plan['before_native_bytes']:
                    raise NoNativeGain('Rewritten values do not save space after the new-row reserve')
                for key, item in plan['sources'].items():
                    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
                    value = _load_json_document(key, cursor.fetchone()[0], storage=storage, connection=conn)
                    if _digest(_restore_wire(value, item['order'])) != item['sha256']:
                        raise ValueError('Byte-exact recovery verification failed')
                if monotonic() - started >= TIME_BUDGET or not _lock(cursor):
                    raise TimeoutError('Maintenance budget or report lock changed before commit')
                receipt = {
                    **result, 'mode': 'apply', 'sources': source_receipts,
                    'created_versions': inserted, 'after_native_value_bytes': after_native,
                    'new_row_overhead_reserve_bytes': overhead_reserve,
                }
                receipt_key = STATE_PREFIX + _digest(name) + '/' + plan['manifest'] + '.json'
                cursor.execute("""INSERT INTO app_kv_store(name,payload,updated_at)
                    VALUES(%s,%s,NOW()::text) ON CONFLICT(name) DO NOTHING""", (receipt_key, _wire(receipt)))
                cursor.execute('SELECT pg_column_size(payload) FROM app_kv_store WHERE name=%s', (receipt_key,))
                receipt_native = cursor.fetchone()[0]
                if after_native + receipt_native + overhead_reserve >= plan['before_native_bytes']:
                    raise NoNativeGain('Receipt overhead would consume the verified savings')
                result.update(after_native_value_bytes=after_native + receipt_native,
                              receipt_native_value_bytes=receipt_native,
                              native_value_bytes_released=plan['before_native_bytes'] - after_native - receipt_native,
                              new_row_overhead_reserve_bytes=overhead_reserve,
                              receipt=receipt_key)
            return {**result, 'status': 'APPLIED'}
        except NoNativeGain:
            return {**result, 'status': 'NO_NATIVE_GAIN_ROLLED_BACK'}


def restore(storage, *, receipt_key, mode='dry-restore', approval=''):
    """Restore exact original wire bytes; retain immutable versions for dependents."""
    if not re.fullmatch(re.escape(STATE_PREFIX) + r'[0-9a-f]{64}/[0-9a-f]{64}\.json', receipt_key) or mode not in ('dry-restore', 'restore'):
        raise ValueError('Invalid repository recovery request')
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Recovery requires authoritative PostgreSQL')
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=mode == 'dry-restore')
        with conn, conn.cursor() as cursor:
            _bound(cursor)
            cursor.execute("SET LOCAL idle_in_transaction_session_timeout='30s'")
            if not _lock(cursor):
                return {'status': 'DEFERRED_REPORT_OR_MAINTENANCE'}
            cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (receipt_key,))
            row = cursor.fetchone()
            if not row:
                raise ValueError('Recovery receipt is missing')
            receipt = json.loads(row[0])
            if (not isinstance(receipt, dict) or receipt.get('mode') != 'apply'
                    or receipt.get('manifest') != receipt_key.rsplit('/', 1)[-1][:-5]
                    or not isinstance(receipt.get('sources'), dict) or not receipt['sources']
                    or len(receipt['sources']) > 10000):
                raise ValueError('Invalid recovery receipt structure')
            for key, item in receipt['sources'].items():
                if (not isinstance(key, str) or not re.fullmatch(
                        r'repositories/strategy_(?:runs|decisions)/items/[0-9a-f]{64}\.json', key)
                        or not isinstance(item, dict) or not re.fullmatch(r'storage_shared/v1/[0-9a-f]{64}\.json', str(item.get('target')))
                        or not re.fullmatch(r'[0-9a-f]{64}', str(item.get('sha256')))
                        or not re.fullmatch(r'[0-9a-f]{64}', str(item.get('pointer_sha256')))
                        or not isinstance(item.get('order'), list) or any(not isinstance(field, str) for field in item['order'])):
                    raise ValueError('Recovery receipt contains an out-of-scope source')
            manifest = _digest(row[0])
            if mode == 'restore' and approval != manifest:
                raise ValueError('The exact recovery receipt must be approved')
            originals = {}
            for key, item in sorted(receipt['sources'].items()):
                query = 'SELECT payload FROM app_kv_store WHERE name=%s'
                if mode == 'restore':
                    query += ' FOR UPDATE SKIP LOCKED'
                cursor.execute(query, (key,))
                current = cursor.fetchone()
                if not current or _digest(current[0]) != item['pointer_sha256']:
                    raise ValueError('Recovery source has changed; preserve newer production state')
                value = _load_json_document(key, current[0], storage=storage, connection=conn)
                raw = _restore_wire(value, item['order'])
                if _digest(raw) != item['sha256']:
                    raise ValueError('Original byte checksum cannot be recovered')
                originals[key] = raw
            if mode == 'restore':
                if not _lock(cursor):
                    raise RuntimeError('Report started before recovery commit')
                for key, raw in originals.items():
                    cursor.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (raw, key))
                recovery = {'mode': 'restored', 'receipt': receipt_key, 'manifest': manifest,
                            'source_sha256': {key: _digest(raw) for key, raw in originals.items()}}
                cursor.execute('INSERT INTO app_kv_store(name,payload,updated_at) VALUES(%s,%s,NOW()::text) ON CONFLICT(name) DO NOTHING',
                               (receipt_key[:-5] + '.restored.json', _wire(recovery)))
            return {'status': 'RESTORED' if mode == 'restore' else 'DRY_RESTORE',
                    'manifest': manifest, 'sources': len(originals),
                    'immutable_versions_retained_for_dependents': True}
