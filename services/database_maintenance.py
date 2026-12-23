"""Bounded maintenance receipts, physical size samples and scheduled compaction."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from time import monotonic

from services import compact_history_codec as codec
from services import compact_history_maintenance as compact
from services.diagnostic_retention import STATE as DIAGNOSTIC_TOTALS
from services.diagnostic_retention import _bound


DIAGNOSTICS = 'maintenance/database_v3/diagnostics.json'
COMPACTION = 'maintenance/database_v3/compaction.json'
HISTORY_LIMIT = 56
RECEIPT_LIMIT = 32
SAMPLE_INTERVAL = timedelta(hours=6)
SCHEDULED_SCOPE = codec.SCOPES[0]
COMPACTION_LOCK = 1245524312
MAX_CANDIDATE_BYTES = 32 * 1024**2


def _get(cursor, key):
    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
    row = cursor.fetchone()
    return json.loads(row[0]) if row else {}


def _put(cursor, key, value):
    cursor.execute("""
        INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,now()::text)
        ON CONFLICT(name) DO UPDATE SET payload=EXCLUDED.payload,updated_at=EXCLUDED.updated_at
    """, (key, json.dumps(value, separators=(',', ':'))))


def _measure(cursor, timestamp):
    cursor.execute('SELECT pg_database_size(current_database())')
    size = cursor.fetchone()[0]
    cursor.execute("""
        SELECT n.nspname || '.' || c.relname, pg_total_relation_size(c.oid),
               pg_indexes_size(c.oid),
               CASE WHEN c.reltoastrelid <> 0 THEN pg_total_relation_size(c.reltoastrelid) ELSE 0 END
        FROM pg_class AS c JOIN pg_namespace AS n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','m')
        ORDER BY 2 DESC, 1 LIMIT 30
    """)
    rows = cursor.fetchall()
    return {'at': timestamp.isoformat(), 'database_bytes': size,
            'tables': {name: total for name, total, _, _ in rows},
            'table_details': {name: {'indexes': indexes, 'toast': toast} for name, _, indexes, toast in rows}}


def recent_receipts(state):
    history = state.get('runs')
    if history is not None:
        return history
    # Preserve the last known receipts from the first 3.0 rollout.
    return list({receipt['at']: receipt for receipt in (state.get('success'), state.get('latest'))
                 if receipt and 'at' in receipt}.values())


def _receipt(state, now, status, mode, *, successful, **counts):
    receipt = {'at': now.isoformat(), 'status': status, 'mode': mode, **counts}
    state['runs'] = [*recent_receipts(state), receipt][-RECEIPT_LIMIT:]
    state['latest'] = receipt
    if successful:
        state['success'] = receipt


def record_diagnostics(storage, result, *, applied, now):
    with closing(storage._conn()) as connection, connection, connection.cursor() as cursor:
        _bound(cursor)
        state = _get(cursor, DIAGNOSTICS)
        status = result['status']
        streams = result.get('streams', {}).values()
        _receipt(state, now, status, 'apply' if applied else 'observe',
                 successful=status in {'COMPLETE', 'CHECKPOINTED', 'DRY_RUN'},
                 records=sum(row.get('rows', 0) for row in streams),
                 archived=sum(row.get('archived_rows', 0) for row in streams),
                 logical_bytes=sum(row.get('logical_bytes', 0) for row in streams),
                 duration=result.get('seconds'), error=result.get('error_type'))
        samples = state.get('samples', [])
        if not samples or now - datetime.fromisoformat(samples[-1]['at']) >= SAMPLE_INTERVAL:
            samples = [*samples, _measure(cursor, now)]
        state['samples'] = samples[-HISTORY_LIMIT:]
        _put(cursor, DIAGNOSTICS, state)


def run_scheduled_compaction(storage, *, scope, apply, limit=compact.BATCH_SIZE, now=None):
    if scope != SCHEDULED_SCOPE:
        raise ValueError('Scheduled compaction requires the reviewed Learning Reporting scope')
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Scheduled compaction requires authoritative PostgreSQL')
    now = now or datetime.now(timezone.utc)
    started = monotonic()
    mode = 'apply' if apply else 'observe'
    with closing(storage._conn()) as connection:
        with connection, connection.cursor() as cursor:
            _bound(cursor)
            cursor.execute('SELECT pg_try_advisory_lock(%s)', (COMPACTION_LOCK,))
            if not cursor.fetchone()[0]:
                return {'status': 'DEFERRED_BUSY', 'mode': mode}
            state = _get(cursor, COMPACTION)
        # Preserve the audit cursor and write cursor independently. A dry run
        # must not skip candidates when apply is enabled later.
        progress = state.get(mode, {'after': '', 'passes': 0})
        options = {'scope': scope, 'after': progress['after'], 'limit': limit,
                   'max_candidate_bytes': MAX_CANDIDATE_BYTES}
        try:
            checked = compact.run(storage, **options)
            result = checked
            if apply and checked.get('status') == 'DRY_RUN' and checked['documents']:
                result = compact.run(storage, **options, mode='apply', approval=checked['manifest'])
        except Exception as error:
            with connection, connection.cursor() as cursor:
                _bound(cursor)
                _receipt(state, now, 'FAILED', mode, successful=False,
                         duration=round(monotonic() - started, 2), error=type(error).__name__)
                _put(cursor, COMPACTION, state)
            raise

        status = result['status']
        successful = status in {'DRY_RUN', 'APPLIED'}
        if successful:
            state[mode] = {'after': '' if result['complete'] else result['next'],
                           'passes': progress['passes'] + int(result['complete'])}
        _receipt(state, now, status, mode, successful=successful,
                 scanned=result.get('scanned', 0), candidates=len(checked.get('documents', [])),
                 compressed=len(result.get('documents', [])) if status == 'APPLIED' else 0,
                 native_bytes=result.get('native_value_bytes_released', 0),
                 passes=state.get(mode, progress)['passes'], duration=round(monotonic() - started, 2))
        with connection, connection.cursor() as cursor:
            _bound(cursor)
            _put(cursor, COMPACTION, state)
        return state['latest']


def dashboard_data(storage, *, now=None):
    if not storage.using_postgres():
        return None
    from storage_retention import STATE_KEY
    from services.report_run_retention import RECEIPT_KEY

    now = now or datetime.now(timezone.utc)
    with closing(storage._conn()) as connection:
        connection.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with connection, connection.cursor() as cursor:
            _bound(cursor)
            diagnostics = _get(cursor, DIAGNOSTICS)
            compaction = _get(cursor, COMPACTION)
            return {'current': _measure(cursor, now), 'samples': diagnostics.get('samples', []),
                    'diagnostics': diagnostics, 'compaction': compaction,
                    'diagnostic_totals': _get(cursor, DIAGNOSTIC_TOTALS),
                    'report_retention': _get(cursor, RECEIPT_KEY),
                    'safe_maintenance': _get(cursor, STATE_KEY)}
