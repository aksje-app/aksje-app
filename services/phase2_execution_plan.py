"""Persist exact, reviewable maintenance plans separately from their execution.

The operator supplies a complete plan's SHA-256 for apply. Original child
manifests are replayed, never replaced by fresh approvals. Each child owns a
bounded transaction. Durable in-flight markers make ambiguous interruption
fail closed instead of silently repeating a possibly committed operation.
"""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from time import monotonic

from services import compact_history_codec as codec

PREFIX = 'maintenance/phase2_plans_v1/'
PROGRESS = 'maintenance/phase2_progress_v1/'
MAX_PLAN_BYTES = 16 * 1024**2
EXECUTION_LOCK = 1245524312


def _wire(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)


def _hash(value):
    return sha256(_wire(value).encode()).hexdigest()


def _authority(storage):
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Plans require authoritative PostgreSQL without fallback')


def _allowed(stage, scope):
    if stage == 'compact' and scope in codec.SCOPES:
        return
    if stage == 'nok' and scope == codec.SCOPES[1]:
        return
    if stage == 'canonical' and scope == codec.SCOPES[0]:
        return
    if stage == 'strategy' and scope == 'repositories/strategy_runs/items/':
        return
    raise ValueError('Unknown or unapproved maintenance stage and scope')


def _names(storage, scope):
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='30s'")
            cur.execute('SELECT name FROM app_kv_store WHERE starts_with(name,%s) ORDER BY name', (scope,))
            return [row[0] for row in cur.fetchall()]


def _hashes(storage, names):
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='30s'")
            cur.execute("SELECT name,encode(sha256(convert_to(payload,'UTF8')),'hex') "
                        'FROM app_kv_store WHERE name=ANY(%s) ORDER BY name', (names,))
            return dict(cur.fetchall())


def create_plan(storage, *, stage, scope, identity, commit, emit=None, time_budget=3000):
    _authority(storage)
    _allowed(stage, scope)
    emit = emit or (lambda *_args: None)
    started = monotonic()
    plan = {'version': 1, 'stage': stage, 'scope': scope, 'identity': identity,
            'commit': commit, 'created_at': datetime.now(timezone.utc).isoformat(),
            'entries': [], 'complete': False}
    if stage == 'strategy':
        from services.repository_reference_batch import plan_scope
        full = plan_scope(storage, scope=scope, time_budget_seconds=time_budget,
                          emit=lambda value: emit('plan_item', value))
        if full['status'] != 'PLAN_READY' or not full['complete']:
            raise ValueError('Strategy plan did not cover the complete selected scope')
        plan['entries'] = [{'plan': batch} for batch in full['batches']]
    elif stage == 'canonical':
        from services.canonical_report_maintenance import run
        for name in _names(storage, scope):
            if monotonic() - started >= time_budget:
                raise TimeoutError('Plan time budget reached; no complete plan published')
            before = _hashes(storage, [name])
            result = run(storage, name=name)
            if before != _hashes(storage, [name]) or name not in before:
                raise ValueError('Canonical source changed while planning')
            if result['status'].startswith('DEFERRED'):
                raise RuntimeError('Canonical plan deferred; no complete plan published')
            entry = {'args': {'name': name}, 'result': result, 'source_sha256': before}
            plan['entries'].append(entry)
            emit('plan_item', result)
    else:
        if stage == 'compact':
            from services.compact_history_maintenance import run, BATCH_SIZE
            fixed, limit = {'scope': scope}, BATCH_SIZE
        else:
            from services.nok_preparation_maintenance import run, MAX_BATCH
            fixed, limit = {}, MAX_BATCH
        after = ''
        names = _names(storage, scope)
        while True:
            if monotonic() - started >= time_budget:
                raise TimeoutError('Plan time budget reached; no complete plan published')
            args = {**fixed, 'after': after, 'limit': limit}
            selected = [name for name in names if name > (after or scope)][:limit]
            before = _hashes(storage, selected)
            result = run(storage, **args)
            if result['status'] != 'DRY_RUN':
                raise RuntimeError('Maintenance plan deferred; no complete plan published')
            visited = [item['name'] for item in result['observations']]
            expected = {name: before[name] for name in visited if name in before}
            if len(expected) != len(visited) or expected != _hashes(storage, visited):
                raise ValueError('Batch source set changed while planning')
            plan['entries'].append({'args': args, 'result': result, 'source_sha256': expected})
            emit('plan_batch', {'stage': stage, 'index': len(plan['entries']) - 1,
                                'manifest': result['manifest'], 'scanned': result['scanned'],
                                'candidates': len(result['documents']),
                                'classifications': result['classifications']})
            if result['complete']:
                break
            if result['next'] <= after:
                raise RuntimeError('Maintenance plan made no keyset progress')
            after = result['next']
    plan['complete'] = True
    plan['manifest'] = _hash(plan)
    if len(_wire(plan).encode()) > MAX_PLAN_BYTES:
        raise ValueError('Plan exceeds bounded storage size')
    return plan


def summary(plan):
    counts = Counter()
    scanned = candidates = native = 0
    for entry in plan['entries']:
        if plan['stage'] == 'strategy':
            items = entry['plan']['items']
            scanned += len(items)
            counts.update(item['status'] for item in items)
            candidates += sum(item['status'] == 'DRY_RUN' for item in items)
        else:
            item = entry['result']
            scanned += item.get('scanned', 1)
            counts.update(item.get('classifications', {item['status']: 1}))
            candidates += len(item['documents']) if 'documents' in item else int(item['status'] == 'DRY_RUN')
            native += item.get('before_native_value_bytes', 0)
    return {key: plan[key] for key in ('manifest', 'stage', 'scope', 'identity', 'commit', 'complete')} | {
        'batches': len(plan['entries']), 'scanned': scanned, 'candidates': candidates,
        'classifications': dict(counts), 'pair_native_bytes_before': native,
        'plan_bytes': len(_wire(plan).encode())}


def _validate(plan, approval, identity, commit):
    if not re.fullmatch('[0-9a-f]{64}', approval or ''):
        raise ValueError('An exact reviewed plan SHA-256 is required')
    body = {key: value for key, value in plan.items() if key != 'manifest'}
    if plan.get('manifest') != approval or _hash(body) != approval:
        raise ValueError('Plan content differs from the reviewed SHA-256')
    if plan.get('version') != 1 or plan.get('complete') is not True:
        raise ValueError('Only complete supported plans may execute')
    if plan['identity'] != identity or plan['commit'] != commit:
        raise ValueError('Plan target or deployed commit differs from the reviewed plan')
    _allowed(plan['stage'], plan['scope'])
    previous = ''
    for entry in plan['entries']:
        stage, scope = plan['stage'], plan['scope']
        if stage == 'strategy':
            from services.repository_reference_batch import _reviewed_plan
            batch = entry['plan']
            _reviewed_plan(batch, batch.get('manifest'))
            if batch['scope'] != scope or batch['after'] != previous:
                raise ValueError('Strategy child scope or order differs')
            previous = batch['next']
            continue
        args, result, markers = entry['args'], entry['result'], entry['source_sha256']
        if not isinstance(markers, dict) or any(not name.startswith(scope) or
                not re.fullmatch('[0-9a-f]{64}', checksum) for name, checksum in markers.items()):
            raise ValueError('Invalid reviewed source hashes')
        if stage == 'canonical':
            from services.canonical_report_storage import is_result_name
            if set(args) != {'name'} or not is_result_name(args['name']) or args['name'] <= previous:
                raise ValueError('Canonical child scope or order differs')
            if set(markers) != {args['name']}:
                raise ValueError('Canonical source marker differs')
            previous = args['name']
        else:
            keys = {'after', 'limit', 'scope'} if stage == 'compact' else {'after', 'limit'}
            maximum = 6 if stage == 'compact' else 3
            if (set(args) != keys or args['after'] != previous or
                    type(args['limit']) is not int or not 1 <= args['limit'] <= maximum or
                    result['after'] != previous or result['scope'] != scope or
                    (stage == 'compact' and args['scope'] != scope)):
                raise ValueError('Batch child scope or cursor differs')
            if set(markers) != {item['name'] for item in result['observations']}:
                raise ValueError('Batch source markers differ')
            previous = result['next']


def save_plan(storage, plan):
    _authority(storage)
    _validate(plan, plan['manifest'], plan['identity'], plan['commit'])
    raw = _wire(plan)
    if len(raw.encode()) > MAX_PLAN_BYTES:
        raise ValueError('Plan exceeds bounded storage size')
    with closing(storage._conn()) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='5s'")
        key = PREFIX + plan['manifest'] + '.json'
        cur.execute('INSERT INTO app_kv_store(name,payload,updated_at) VALUES(%s,%s,NOW()::text) '
                    'ON CONFLICT(name) DO NOTHING', (key, raw))
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
        if cur.fetchone()[0] != raw:
            raise ValueError('Immutable plan storage differs')


def _load(storage, prefix, approval):
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='5s'")
            cur.execute('SELECT payload FROM app_kv_store WHERE name=%s AND octet_length(payload)<=%s',
                        (prefix + approval + '.json', MAX_PLAN_BYTES))
            row = cur.fetchone()
            return json.loads(row[0]) if row else None


def _checkpoint(storage, approval, state):
    with closing(storage._conn()) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute('INSERT INTO app_kv_store(name,payload,updated_at) VALUES(%s,%s,NOW()::text) '
                    'ON CONFLICT(name) DO UPDATE SET payload=EXCLUDED.payload,updated_at=EXCLUDED.updated_at',
                    (PROGRESS + approval + '.json', _wire(state)))


def execute_plan(storage, *, approval, identity, commit, emit=None, time_budget=3000):
    _authority(storage)
    with closing(storage._conn()) as guard:
        guard.autocommit = True
        with guard.cursor() as cur:
            cur.execute('SELECT pg_try_advisory_lock(%s)', (EXECUTION_LOCK,))
            if not cur.fetchone()[0]:
                raise RuntimeError('Another reviewed-plan execution is active')
        try:
            return _execute_plan(storage, approval=approval, identity=identity,
                                 commit=commit, emit=emit, time_budget=time_budget)
        finally:
            with guard.cursor() as cur:
                cur.execute('SELECT pg_advisory_unlock(%s)', (EXECUTION_LOCK,))


def _execute_plan(storage, *, approval, identity, commit, emit=None, time_budget=3000):
    _authority(storage)
    emit = emit or (lambda *_args: None)
    plan = _load(storage, PREFIX, approval)
    if plan is None:
        raise ValueError('Reviewed stored plan not found')
    _validate(plan, approval, identity, commit)
    state = _load(storage, PROGRESS, approval) or {
        'manifest': approval, 'next_entry': 0, 'in_flight': None, 'status': 'READY',
        'applied': 0, 'native_value_bytes_released': 0, 'results': []}
    if state['in_flight'] is not None:
        raise RuntimeError('Previous operation has an ambiguous outcome; reconcile durable receipts before resuming')
    if state['status'] == 'STOPPED_REVIEW_REQUIRED':
        raise RuntimeError('Stopped plan requires a new reviewed plan for remaining sources')
    started = monotonic()
    for index in range(state['next_entry'], len(plan['entries'])):
        if monotonic() - started > time_budget:
            state['status'] = 'PARTIAL_TIME_BUDGET'
            break
        entry = plan['entries'][index]
        if plan['stage'] != 'strategy':
            if _hashes(storage, list(entry['source_sha256'])) != entry['source_sha256']:
                state['status'] = 'STOPPED_REVIEW_REQUIRED'
                _checkpoint(storage, approval, state)
                raise ValueError('Current source differs from the approved manifest')
        state.update(in_flight=index, status='RUNNING')
        _checkpoint(storage, approval, state)
        try:
            stage = plan['stage']
            if stage == 'strategy':
                from services.repository_reference_batch import apply_batch
                batch = entry['plan']
                actual = apply_batch(storage, plan=batch, approval=batch['manifest'],
                                     time_budget_seconds=max(1, min(300, int(time_budget - (monotonic() - started)))),
                                     emit=lambda item: emit('applied_item', item))
                successful = actual['batch_finished']
                applied = actual['applied']
            else:
                reviewed = entry['result']
                candidates = len(reviewed.get('documents', [])) if 'documents' in reviewed else int(reviewed['status'] == 'DRY_RUN')
                if not candidates:
                    actual = {'status': 'PRESERVED_AS_REVIEWED', 'applied': 0}
                else:
                    if stage == 'compact':
                        from services.compact_history_maintenance import run
                    elif stage == 'nok':
                        from services.nok_preparation_maintenance import run
                    else:
                        from services.canonical_report_maintenance import run
                    actual = run(storage, **entry['args'], mode='apply', approval=reviewed['manifest'])
                successful = actual['status'] in ('APPLIED', 'NO_NATIVE_GAIN_ROLLED_BACK', 'PRESERVED_AS_REVIEWED')
                applied = candidates if actual['status'] == 'APPLIED' else 0
                if (actual['status'] == 'APPLIED' and 'documents' in actual
                        and 'native_value_bytes_released' not in actual):
                    actual['native_value_bytes_released'] = sum(
                        item.get('before_toast_bytes', item.get('native_value_bytes', 0))
                        - item.get('after_toast_bytes', item.get('after_native_value_bytes', 0))
                        - item.get('receipt_native_value_bytes', 0)
                        for item in actual['documents'])
            emit('applied_batch', {'stage': stage, 'index': index, 'result': actual})
            checkpoint_result = {'index': index, 'status': actual['status'], 'applied': applied,
                                 'native_value_bytes_released': actual.get('native_value_bytes_released', 0)}
            if stage == 'strategy':
                checkpoint_result.update(next=actual['next'], stopped_at=actual.get('stopped_at'),
                                         processed=actual['processed'], receipts=[
                                             item['receipt'] for item in actual['results'] if item.get('receipt')])
            else:
                checkpoint_result['receipts'] = ([actual['receipt']] if actual.get('receipt') else
                    [item['receipt'] for item in actual.get('documents', []) if item.get('receipt')])
            state['results'].append(checkpoint_result)
            state['applied'] += applied
            state['native_value_bytes_released'] += actual.get('native_value_bytes_released', 0)
            state['in_flight'] = None
            if not successful:
                state['status'] = 'STOPPED_REVIEW_REQUIRED'
                _checkpoint(storage, approval, state)
                return state
            state['next_entry'] = index + 1
            _checkpoint(storage, approval, state)
        except Exception as exc:
            # Retain the in-flight marker: a disconnect could follow COMMIT.
            emit('application_stopped', {'index': index, 'error_type': type(exc).__name__})
            raise
    else:
        state['status'] = 'COMPLETE'
    _checkpoint(storage, approval, state)
    return state
