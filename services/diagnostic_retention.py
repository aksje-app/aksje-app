"""Retention for explicitly classified diagnostic streams, outside report execution."""

import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import sha256
import io
import json
from time import monotonic

FX_EVENTS = 'alerts/currency_alert_events_v18678a.jsonl'
STREAMS = {
    FX_EVENTS: timedelta(hours=24),
    'runtime/oom_breadcrumb_events.jsonl': timedelta(days=14),
    'operations/events.jsonl': timedelta(days=30),
    'operations/errors.jsonl': timedelta(days=30),
    'operations/source_health.jsonl': timedelta(days=30),
    'operations/run_traces.jsonl': timedelta(days=30),
}
DUPLICATES = {
    'auto_test_lab/latest.json': 'auto_test_lab/history.jsonl',
    'auto_test_lab/fund_latest.json': 'auto_test_lab/fund_history.jsonl',
}
STATE = 'maintenance/diagnostic_retention_v1/state.json'
ARCHIVE = 'maintenance/diagnostic_retention_v1/archive/'
LOCK_ID = 1245524311
BATCH = 2000
MAX_ROW_BYTES = 8192
MAX_RAW = 8 * 1024**2
BUDGET_SECONDS = 25
MAX_BATCHES = 18
ARCHIVE_TTL = timedelta(days=14)


def _bound(cur, *, dry=False):
    cur.execute("SET LOCAL lock_timeout='250ms'")
    cur.execute("SELECT set_config('statement_timeout', %s, true)", ('12s' if dry else '3s',))
    cur.execute("SET LOCAL idle_in_transaction_session_timeout='5s'")


def _cutoff(now, age):
    return (now - age).astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f+00')


def dry_run(storage, now):
    totals = {}
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        for key, age in STREAMS.items():
            totals[key] = _inventory_stream(conn, key, now, age)
        with conn.cursor() as cur:
            cur.execute('SELECT pg_database_size(current_database())')
            size = cur.fetchone()[0]
        duplicates = _deduplicate(conn, apply=False)
    return {'status': 'DRY_RUN', 'streams': totals, 'database_bytes': size, 'duplicates': duplicates}


def _inventory_stream(conn, key, now, age):
    cutoff = _cutoff(now, age)
    totals = dict(rows=0, logical_bytes=0, first_id=None, last_id=None, cutoff=cutoff,
                  oversized_preserved=0, invalid_preserved=0)
    after = 0
    with conn, conn.cursor() as cur:
        _bound(cur, dry=True)
        while True:
            # Reuse (name,id) for each small page. The live table is too large
            # for an unbounded count with a timestamp cast over the full scan.
            cur.execute("""
                SELECT id,created_at,octet_length(payload) FROM app_jsonl_store
                WHERE name=%s AND id>%s AND created_at COLLATE "C" < %s
                ORDER BY id LIMIT 5000
            """, (key, after, cutoff))
            page = cur.fetchall()
            if not page:
                return totals
            after = page[-1][0]
            for row_id, created_at, size in page:
                if not _valid_expiry(created_at, now, age):
                    totals['invalid_preserved'] += 1
                    continue
                if size > MAX_ROW_BYTES:
                    totals['oversized_preserved'] += 1
                    continue
                totals['first_id'] = totals['first_id'] or row_id
                totals['last_id'] = row_id
                totals['rows'] += 1
                totals['logical_bytes'] += size


def _encode(rows):
    raw = json.dumps(rows, ensure_ascii=False, separators=(',', ':')).encode()
    if len(raw) > MAX_RAW:
        raise ValueError('Archive batch exceeds decoded budget')
    return {'sha256': sha256(raw).hexdigest(),
            'data': base64.b64encode(gzip.compress(raw, compresslevel=3, mtime=0)).decode()}


def decode_archive(document):
    compressed = base64.b64decode(document['data'], validate=True)
    if len(compressed) > MAX_RAW:
        raise ValueError('Oversized archive payload')
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        raw = stream.read(MAX_RAW + 1)
    if len(raw) > MAX_RAW or sha256(raw).hexdigest() != document['sha256']:
        raise ValueError('Archive checksum or size mismatch')
    rows = json.loads(raw)
    if len(rows) > BATCH or any(len(row) != 4 or row[1] not in STREAMS for row in rows):
        raise ValueError('Invalid archive scope')
    return rows


def _archive_rows(cur, rows):
    document = _encode(rows)
    name = ARCHIVE + document['sha256'] + '.json'
    cur.execute("""
        INSERT INTO app_kv_store (name,payload,updated_at) VALUES (%s,%s,NOW()::text)
        ON CONFLICT (name) DO NOTHING
    """, (name, json.dumps(document, separators=(',', ':'))))
    cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (name,))
    restored = decode_archive(json.loads(cur.fetchone()[0]))
    if restored != rows:
        raise ValueError('Archived rows failed exact read-back verification')


def _record(cur, state):
    cur.execute("""
        INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
        ON CONFLICT(name) DO UPDATE SET payload=EXCLUDED.payload,updated_at=EXCLUDED.updated_at
    """, (STATE, json.dumps(state, separators=(',', ':'))))


def _lock(cur):
    from execution_coordination import _REPORT_EXECUTION_LOCK_ID
    cur.execute('SELECT pg_try_advisory_xact_lock(%s)', (LOCK_ID,))
    if not cur.fetchone()[0]:
        return False
    # Observe the report lock without acquiring it. A report starting after
    # this observation never waits for a maintenance-owned report lock.
    cur.execute("""
        SELECT NOT EXISTS (
            SELECT FROM pg_locks
            WHERE locktype='advisory' AND classid=0 AND objid=%s
              AND objsubid=1 AND granted
              AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
        )
    """, (_REPORT_EXECUTION_LOCK_ID,))
    return cur.fetchone()[0]

def _load_state(cur, now):
    cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (STATE,))
    result = cur.fetchone()
    return json.loads(result[0]) if result else {'baseline': now.isoformat(), 'streams': {}}


def _deduplicate(conn, *, apply, now=None):
    result = {}
    for key, source in DUPLICATES.items():
        with conn, conn.cursor() as cur:
            _bound(cur, dry=not apply)
            if apply and not _lock(cur):
                return result
            # The complete identical history row remains the recoverable source.
            # Lock both rows on apply so concurrent saves cannot change the proof.
            locking = ' FOR UPDATE OF k SKIP LOCKED' if apply else ''
            history_lock = ' FOR SHARE OF j SKIP LOCKED' if apply else ''
            cur.execute("""
                SELECT octet_length(k.payload), history.id FROM app_kv_store k
                CROSS JOIN LATERAL (
                    SELECT j.id FROM app_jsonl_store j WHERE j.name=%s AND j.payload=k.payload
                    ORDER BY j.id DESC LIMIT 1
            """ + history_lock + ') history WHERE k.name=%s' + locking, (source, key))
            row = cur.fetchone()
            if not row:
                continue
            result[key] = {'logical_bytes': row[0], 'history_key': source, 'history_id': row[1]}
            if apply:
                cur.execute('DELETE FROM app_kv_store WHERE name=%s', (key,))
                if cur.rowcount != 1:
                    raise ValueError('Duplicate changed before deletion')
                state = _load_state(cur, now)
                state.setdefault('duplicates', {})[key] = result[key]
                _record(cur, state)
    return result


def _valid_expiry(raw, now, age):
    try:
        # Match the UTC representation emitted by NOW()::TEXT in this store.
        if ' ' not in raw or not raw.endswith('+00'):
            return False
        created = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return False
    return created.tzinfo is not None and created <= now - age


def _batch(conn, key, now, *, expire_archives=False):
    age = STREAMS[key]
    cutoff = _cutoff(now, age)
    with conn, conn.cursor() as cur:
        _bound(cur)
        if not _lock(cur):
            return {'status': 'DEFERRED_BUSY'}
        state = _load_state(cur, now)
        baseline = datetime.fromisoformat(state['baseline'])
        cur.execute("""
            SELECT id,name,payload,created_at FROM app_jsonl_store
            WHERE name=%s AND created_at COLLATE "C" < %s
              AND octet_length(payload) <= %s
            ORDER BY id LIMIT %s FOR UPDATE SKIP LOCKED
        """, (key, cutoff, MAX_ROW_BYTES, BATCH))
        candidates = cur.fetchall()
        rows = []
        byte_budget = MAX_RAW // 2
        for row in candidates:
            if not _valid_expiry(row[3], now, age):
                continue
            byte_budget -= len(row[2].encode()) + 256
            if byte_budget < 0:
                break
            rows.append(list(row))
        more = len(candidates) == BATCH or byte_budget < 0
        # Initial backlog has a durable copy. Ongoing expiry is covered by
        # PostgreSQL backups and does not create an unbounded second stream.
        original = [row for row in rows if datetime.fromisoformat(row[3]) <= baseline]
        if original:
            _archive_rows(cur, original)
        if rows:
            cur.execute("""
                DELETE FROM app_jsonl_store WHERE name=%s AND id=ANY(%s)
                RETURNING id
            """, (key, [row[0] for row in rows]))
            if {row[0] for row in cur.fetchall()} != {row[0] for row in rows}:
                raise ValueError('Locked rows changed before retention')
        deleted_bytes = sum(len(row[2].encode()) for row in rows)
        expired = 0
        if expire_archives:
            cur.execute("""
                DELETE FROM app_kv_store WHERE name IN (
                    SELECT name FROM app_kv_store WHERE name>= %s AND name< %s
                      AND updated_at COLLATE "C" < %s ORDER BY name LIMIT 12
                ) AND name ~ %s
            """, (ARCHIVE, ARCHIVE[:-1] + '0', _cutoff(now, ARCHIVE_TTL),
                  '^' + ARCHIVE + '[a-f0-9]{64}[.]json$'))
            expired = cur.rowcount
            if expired:
                state['expired_archive_batches'] = state.get('expired_archive_batches', 0) + expired
        if rows or expired:
            summary = state['streams'].setdefault(key, {'rows': 0, 'logical_bytes': 0, 'archived_rows': 0})
            summary['rows'] += len(rows)
            summary['logical_bytes'] += deleted_bytes
            summary['archived_rows'] += len(original)
            state['updated_at'] = now.isoformat()
            _record(cur, state)
    return {'status': 'OK', 'rows': len(rows), 'logical_bytes': deleted_bytes, 'archived_rows': len(original), 'more': more}


def apply(storage, now):
    started = monotonic()
    totals = {}
    with closing(storage._conn()) as conn:
        # Round-robin allows the strict FX window and other TTLs to progress
        # together, even while clearing a large old diagnostics backlog.
        remaining = list(STREAMS)
        for step in range(MAX_BATCHES):
            if not remaining or monotonic() - started >= BUDGET_SECONDS:
                break
            key = remaining.pop(0)
            result = _batch(conn, key, now, expire_archives=step == 0 and now.minute < 15)
            if result['status'] == 'DEFERRED_BUSY':
                return {'status': result['status'], 'streams': totals}
            total = totals.setdefault(key, {'rows': 0, 'logical_bytes': 0, 'archived_rows': 0})
            for field in total:
                total[field] += result[field]
            if result['more']:
                remaining.append(key)
        duplicates = _deduplicate(conn, apply=True, now=now) if monotonic() - started < BUDGET_SECONDS else {}
    return {'status': 'CHECKPOINTED' if remaining else 'COMPLETE', 'streams': totals,
            'duplicates': duplicates, 'seconds': round(monotonic() - started, 3)}


def run(storage, *, enabled=False, now=None):
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Diagnostic retention requires authoritative PostgreSQL')
    now = now or datetime.now(timezone.utc)
    return apply(storage, now) if enabled else dry_run(storage, now)
