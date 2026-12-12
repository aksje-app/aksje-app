"""Reviewable bounded batches of historical strategy reference migrations.

The global approval hashes the exact sorted item plans. Apply never substitutes
freshly calculated approvals: each transaction receives the original item's
manifest. A source affected by an earlier transaction causes a stop and a new
reviewed plan from the returned cursor, rather than silently widening approval.
"""
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import re
from time import monotonic

from services.repository_reference_maintenance import RUN_SCOPE, DECISION_SCOPE, run

SCOPES = (RUN_SCOPE, DECISION_SCOPE)
MAX_ITEMS = 25
PLAN_VERSION = 1
BUDGET_SECONDS = 300


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


def _authority(storage):
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Batch maintenance requires authoritative PostgreSQL')


def _validate_scope(scope, after, limit):
    if scope not in SCOPES or type(limit) is not int or not 1 <= limit <= MAX_ITEMS:
        raise ValueError('Invalid repository batch scope or limit')
    if not isinstance(after, str) or (after and (not after.startswith(scope) or len(after) > 512)):
        raise ValueError('Invalid repository batch cursor')


def _target(storage):
    """Bind approval to the connected server/database/schema, without secrets."""
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cursor:
            cursor.execute('SELECT current_database(), current_schema()')
            database, schema = cursor.fetchone()
            return {'host': conn.info.host, 'port': conn.info.port, 'database': database, 'schema': schema}


def _keys(storage, scope, after, limit):
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout='5s'")
            cursor.execute("""SELECT name FROM app_kv_store
                WHERE starts_with(name,%s) AND name>%s ORDER BY name LIMIT %s""",
                (scope, after or scope, limit))
            return [row[0] for row in cursor.fetchall()]


def _source_marker(storage, name):
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout='5s'")
            cursor.execute("SELECT encode(sha256(convert_to(payload,'UTF8')),'hex') FROM app_kv_store WHERE name=%s", (name,))
            row = cursor.fetchone()
            return row[0] if row else None


def plan_batch(storage, *, scope=RUN_SCOPE, after='', limit=10, emit=None, time_budget_seconds=BUDGET_SECONDS):
    """Scan every selected item; emit only sizes/hashes and return a closed plan."""
    _authority(storage)
    _validate_scope(scope, after, limit)
    if type(time_budget_seconds) is not int or not 1 <= time_budget_seconds <= BUDGET_SECONDS:
        raise ValueError('Invalid batch time budget')
    names = _keys(storage, scope, after, limit)
    plan = {'version': PLAN_VERSION, 'target': _target(storage), 'scope': scope, 'after': after, 'next': after,
            'limit': limit, 'complete': False, 'items': [], 'status': 'PLAN_READY'}
    start = monotonic()
    for name in names:
        if monotonic() - start >= time_budget_seconds:
            plan['status'] = 'INCOMPLETE_TIME_BUDGET'
            break
        before = _source_marker(storage, name)
        item = run(storage, name=name)
        after_marker = _source_marker(storage, name)
        item = {**item, 'batch_source_sha256': before}
        plan['items'].append(item)
        if before is None or before != after_marker:
            plan['status'] = 'DEFERRED_SOURCE_CHANGED'
            break
        if emit is not None:
            emit({'phase': 'plan', **item})
        if item['status'].startswith('DEFERRED'):
            plan['status'] = 'DEFERRED_REPORT_OR_MAINTENANCE'
            break
        plan['next'] = name
    plan['complete'] = len(plan['items']) == len(names) and len(names) < limit and plan['status'] == 'PLAN_READY'
    plan['classifications'] = dict(Counter(item['status'] for item in plan['items']))
    plan['manifest'] = _hash(plan)
    return plan


def _reviewed_plan(plan, approval):
    if not isinstance(plan, dict):
        raise ValueError('A complete reviewed batch plan is required')
    expected_keys = {'version', 'target', 'scope', 'after', 'next', 'limit', 'complete', 'items', 'status', 'classifications', 'manifest'}
    if set(plan) != expected_keys or plan['version'] != PLAN_VERSION or plan['status'] != 'PLAN_READY':
        raise ValueError('Only a complete, ready batch plan may be approved')
    _validate_scope(plan['scope'], plan['after'], plan['limit'])
    body = {key: value for key, value in plan.items() if key != 'manifest'}
    if not isinstance(approval, str) or not approval or approval != plan['manifest'] or _hash(body) != approval:
        raise ValueError('The exact global reviewed manifest is required')
    items = plan['items']
    if not isinstance(items, list) or len(items) > plan['limit']:
        raise ValueError('Invalid reviewed item count')
    previous = plan['after'] or plan['scope']
    for item in items:
        name = item.get('name') if isinstance(item, dict) else None
        if (not isinstance(name, str) or not name.startswith(plan['scope'])
                or len(name) > 512 or '/' in name[len(plan['scope']):] or name <= previous
                or not isinstance(item.get('status'), str) or item['status'].startswith('DEFERRED')):
            raise ValueError('Reviewed items must be distinct, sorted and within the exact scope')
        if not re.fullmatch(r'[0-9a-f]{64}', str(item.get('batch_source_sha256'))):
            raise ValueError('Every reviewed source requires an exact wire checksum')
        if item['status'] == 'DRY_RUN' and not isinstance(item.get('manifest'), str):
            raise ValueError('Candidate is missing its reviewed item manifest')
        previous = name
    if plan['next'] != (items[-1]['name'] if items else plan['after']):
        raise ValueError('Reviewed resume cursor differs from the selected items')
    if plan['classifications'] != dict(Counter(item['status'] for item in items)):
        raise ValueError('Reviewed classification count differs')
    return items


def apply_batch(storage, *, plan, approval, emit=None, time_budget_seconds=BUDGET_SECONDS):
    """Apply only reviewed source manifests and stop at the first changed item.

    Each item is a separately verified transaction. A stop can therefore follow
    committed successes; ``next`` identifies the last fully processed item and
    ``results`` is the exact receipt list. No later item is attempted after a
    changed source, active report, lock timeout, or failed safety check.
    """
    _authority(storage)
    items = _reviewed_plan(plan, approval)
    if _target(storage) != plan['target']:
        raise ValueError('Reviewed plan belongs to a different database target')
    if type(time_budget_seconds) is not int or not 1 <= time_budget_seconds <= BUDGET_SECONDS:
        raise ValueError('Invalid batch time budget')
    start = monotonic()
    result = {'scope': plan['scope'], 'manifest': approval, 'after': plan['after'],
              'next': plan['after'], 'processed': 0, 'applied': 0, 'results': [],
              'complete': False, 'status': 'APPLIED_BATCH', 'native_value_bytes_released': 0}
    for expected in items:
        name = expected['name']
        if monotonic() - start >= time_budget_seconds:
            result.update(status='PARTIAL_TIME_BUDGET', stopped_at=name)
            break
        try:
            if _source_marker(storage, name) != expected['batch_source_sha256']:
                result.update(status='DEFERRED_SOURCE_CHANGED', stopped_at=name)
                break
            if expected['status'] == 'DRY_RUN':
                # Crucially, use the reviewed manifest, never a new dry run's
                # token. Earlier shared-decision updates are allowed to make
                # this fail closed, but are not grounds for automatic approval.
                actual = run(storage, name=name, mode='apply', approval=expected['manifest'])
                if actual['status'] not in ('APPLIED', 'NO_NATIVE_GAIN_ROLLED_BACK'):
                    result.update(status='DEFERRED_ITEM_CHANGED_OR_BUSY', stopped_at=name,
                                  observed_status=actual['status'])
                    break
            else:
                actual = run(storage, name=name)
                if actual != {key: value for key, value in expected.items() if key != 'batch_source_sha256'}:
                    result.update(status='DEFERRED_ITEM_CHANGED_OR_BUSY', stopped_at=name,
                                  observed_status=actual.get('status'))
                    break
        except Exception as exc:
            # The individual operation owns its transaction. An ambiguous
            # connection failure must be reconciled against its durable receipt.
            # Do not log arbitrary exception text or continue with later items.
            result.update(status='DEFERRED_ITEM_SAFETY_CHECK', stopped_at=name,
                          error_type=type(exc).__name__)
            break
        result['results'].append(actual)
        result['processed'] += 1
        result['next'] = name
        if actual['status'] == 'APPLIED':
            result['applied'] += 1
            result['native_value_bytes_released'] += actual['native_value_bytes_released']
        if emit is not None:
            emit({'phase': 'apply', **actual})
    else:
        result['complete'] = plan['complete']
    result['batch_finished'] = result['processed'] == len(items)
    return result


def plan_scope(storage, *, scope=RUN_SCOPE, after='', max_items=5000,
               time_budget_seconds=3000, emit=None):
    """Build one read-only approval document for an entire closed source set.

    The document contains bounded child plans, each carrying its original item
    approvals. It can be persisted by the operator and passed to apply_scope in
    one later job. No production approval is generated during application.
    """
    _authority(storage)
    _validate_scope(scope, after, MAX_ITEMS)
    if type(max_items) is not int or not 1 <= max_items <= 250000:
        raise ValueError('Invalid full-scope item limit')
    if type(time_budget_seconds) is not int or not 1 <= time_budget_seconds <= 3300:
        raise ValueError('Invalid full-scope time budget')
    plan = {'version': PLAN_VERSION, 'kind': 'scope', 'target': _target(storage), 'scope': scope, 'after': after,
            'next': after, 'complete': False, 'batches': [], 'item_count': 0,
            'status': 'PLAN_READY', 'coverage': 'reviewed_source_set'}
    started = monotonic()
    while True:
        remaining_seconds = int(time_budget_seconds - (monotonic() - started))
        if remaining_seconds < 1:
            plan['status'] = 'INCOMPLETE_TIME_BUDGET'
            break
        remaining = max_items - plan['item_count']
        if not remaining:
            # Reaching a configured ceiling is not proof of full coverage.
            if _keys(storage, scope, plan['next'], 1):
                plan['status'] = 'INCOMPLETE_ITEM_LIMIT'
                break
            plan['complete'] = True
            break
        batch = plan_batch(storage, scope=scope, after=plan['next'], limit=min(MAX_ITEMS, remaining), emit=emit,
                           time_budget_seconds=min(BUDGET_SECONDS, remaining_seconds))
        plan['batches'].append(batch)
        plan['item_count'] += len(batch['items'])
        if batch['status'] != 'PLAN_READY':
            plan['status'] = batch['status']
            break
        plan['next'] = batch['next']
        if batch['complete']:
            plan['complete'] = True
            break
    plan['manifest'] = _hash(plan)
    return plan


def _reviewed_scope(plan, approval):
    keys = {'version', 'kind', 'target', 'scope', 'after', 'next', 'complete', 'batches',
            'item_count', 'status', 'coverage', 'manifest'}
    if (not isinstance(plan, dict) or set(plan) != keys or plan['version'] != PLAN_VERSION
            or plan['kind'] != 'scope' or plan['status'] != 'PLAN_READY'
            or plan['complete'] is not True or plan['coverage'] != 'reviewed_source_set'):
        raise ValueError('A complete, reviewed scope plan is required')
    body = {key: value for key, value in plan.items() if key != 'manifest'}
    if not isinstance(approval, str) or not approval or approval != plan['manifest'] or _hash(body) != approval:
        raise ValueError('The exact global scope manifest is required')
    _validate_scope(plan['scope'], plan['after'], MAX_ITEMS)
    if not isinstance(plan['batches'], list) or len(plan['batches']) > 250001:
        raise ValueError('Invalid scope batch count')
    after, count = plan['after'], 0
    for batch in plan['batches']:
        _reviewed_plan(batch, batch.get('manifest'))
        if batch['target'] != plan['target'] or batch['scope'] != plan['scope'] or batch['after'] != after:
            raise ValueError('Scope batches must form one ordered, contiguous reviewed set')
        after = batch['next']
        count += len(batch['items'])
    if after != plan['next'] or count != plan['item_count']:
        raise ValueError('Scope coverage count or cursor differs')
    return plan['batches']


def apply_scope(storage, *, plan, approval, time_budget_seconds=3000, emit=None):
    """Apply a reviewed full scope in one job, with a transaction per item.

    Every child plan and every original per-item manifest is bound by the
    operator-supplied global hash. Source drift stops this job; a new plan and
    approval are required for the remaining keys. ``complete`` covers the
    reviewed source set, never keys inserted after planning.
    """
    _authority(storage)
    batches = _reviewed_scope(plan, approval)
    if _target(storage) != plan['target']:
        raise ValueError('Reviewed scope belongs to a different database target')
    if type(time_budget_seconds) is not int or not 1 <= time_budget_seconds <= 3300:
        raise ValueError('Invalid full-scope time budget')
    result = {'scope': plan['scope'], 'manifest': approval, 'after': plan['after'],
              'next': plan['after'], 'processed': 0, 'applied': 0, 'batches': [],
              'complete': False, 'status': 'APPLIED_SCOPE', 'coverage': 'reviewed_source_set',
              'native_value_bytes_released': 0}
    started = monotonic()
    for batch in batches:
        remaining_seconds = int(time_budget_seconds - (monotonic() - started))
        if remaining_seconds < 1:
            result['status'] = 'PARTIAL_TIME_BUDGET'
            break
        actual = apply_batch(storage, plan=batch, approval=batch['manifest'], emit=emit,
                             time_budget_seconds=min(BUDGET_SECONDS, remaining_seconds))
        result['batches'].append(actual)
        result['next'] = actual['next']
        result['processed'] += actual['processed']
        result['applied'] += actual['applied']
        result['native_value_bytes_released'] += actual['native_value_bytes_released']
        if not actual['batch_finished']:
            result['status'] = actual['status']
            result['stopped_at'] = actual.get('stopped_at')
            break
    else:
        result['complete'] = result['processed'] == plan['item_count']
    return result
