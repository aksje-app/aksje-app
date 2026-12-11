"""Remove only the reviewed December legacy frame manifest in bounded transactions."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource
import sys
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.diagnostic_retention import _bound, _lock
from services.storage_service import StorageService

INDEX = 'controlled_learning/history/index.json'
RECEIPT = 'maintenance/learning_legacy_purge_20261211.json'
MANIFEST = Path(__file__).with_name('legacy-learning-snapshots-20261211.json')
IDENTITY = 'e6ab12213005c6588060424b239eef9115d5dd7d12a8041dd5cd78c6d2c7c0af'
FRAME = re.compile(r'controlled_learning/history/[a-f0-9]{64}[.]json')
HASH = re.compile(r'[a-f0-9]{64}')
BATCH = 12
WALL = 30


def manifest():
    raw = MANIFEST.read_bytes()
    if sha256(raw).hexdigest() != IDENTITY:
        raise ValueError('Unexpected legacy manifest checksum')
    rows = json.loads(raw)
    if (len(rows) != 291 or len({r['name'] for r in rows}) != 291
            or sum(r['bytes'] for r in rows) != 261057287
            or any(not FRAME.fullmatch(r['name']) or not HASH.fullmatch(r['sha256'])
                   or not HASH.fullmatch(r['frame_sha256']) or not 0 < r['bytes'] <= 12 * 1024**2
                   for r in rows)):
        raise ValueError('Unexpected legacy manifest scope')
    return rows


def read_document(cur, key, *, lock=False):
    cur.execute('SELECT payload FROM app_kv_store WHERE name=%s' + (' FOR UPDATE' if lock else ''), (key,))
    row = cur.fetchone()
    return json.loads(row[0]) if row else None


def select_verified(cur, expected, index, *, lock=False):
    by_key = {r['key']: r for r in index['records']}
    wanted = {r['name']: r for r in expected}
    if (len(by_key) != len(index['records']) or sum(r['bytes'] for r in by_key.values()) != index['bytes']
            or any(key not in by_key or (by_key[key]['status'], by_key[key]['sha256'], by_key[key]['bytes'])
                   != ('READY', row['frame_sha256'], row['bytes']) for key, row in wanted.items())):
        raise ValueError('Legacy manifest and index no longer match')
    cur.execute("""
        SELECT name, octet_length(payload), encode(sha256(convert_to(payload, 'UTF8')), 'hex')
        FROM app_kv_store WHERE name=ANY(%s) ORDER BY name
    """ + (' FOR UPDATE' if lock else ''), (sorted(wanted),))
    observed = {key: (size, digest) for key, size, digest in cur.fetchall()}
    if observed != {key: (row['bytes'], row['sha256']) for key, row in wanted.items()}:
        raise ValueError('Legacy frame is missing or no longer matches its checksum')
    return list(wanted)


def dry_run(conn, records):
    conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
    with conn, conn.cursor() as cur:
        _bound(cur, dry=True)
        index = read_document(cur, INDEX)
        for offset in range(0, len(records), BATCH):
            select_verified(cur, records[offset:offset + BATCH], index)
        cur.execute('SELECT pg_database_size(current_database())')
        return {'status': 'VERIFIED_DRY_RUN', 'verified': len(records),
                'logical_bytes': sum(r['bytes'] for r in records), 'physical_bytes': cur.fetchone()[0]}


def batch(conn, records, identity):
    with conn, conn.cursor() as cur:
        _bound(cur)
        if not _lock(cur):
            return {'status': 'DEFERRED_ACTIVE_REPORT_OR_MAINTENANCE'}
        state = read_document(cur, RECEIPT, lock=True) or {
            'manifest_sha256': identity, 'removed': 0, 'logical_bytes': 0}
        removed = state['removed']
        if (state['manifest_sha256'] != identity or not 0 <= removed <= len(records)
                or state['logical_bytes'] != sum(r['bytes'] for r in records[:removed])):
            raise ValueError('Legacy deletion receipt does not match manifest')
        if removed == len(records):
            return {**state, 'status': 'COMPLETE'}
        index = read_document(cur, INDEX, lock=True)
        targets = records[removed:removed + BATCH]
        keys = select_verified(cur, targets, index, lock=True)
        cur.execute('DELETE FROM app_kv_store WHERE name=ANY(%s) RETURNING name', (keys,))
        if {r[0] for r in cur.fetchall()} != set(keys):
            raise ValueError('Unexpected legacy deletion set')
        size = sum(r['bytes'] for r in targets)
        names = set(keys)
        index['records'] = [r for r in index['records'] if r['key'] not in names]
        index['bytes'] -= size
        index['status'] = 'COLLECTING' if index['records'] else 'EMPTY_AFTER_APPROVED_PURGE'
        if index.get('last_duplicate_key') in names:
            index.pop('last_duplicate_key')
        cur.execute('UPDATE app_kv_store SET payload=%s, updated_at=NOW()::text WHERE name=%s',
                    (json.dumps(index, separators=(',', ':')), INDEX))
        state.update(removed=removed + len(keys), logical_bytes=state['logical_bytes'] + size)
        state['status'] = 'COMPLETE' if state['removed'] == len(records) else 'CHECKPOINTED'
        cur.execute("""INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
                       ON CONFLICT(name) DO UPDATE SET payload=EXCLUDED.payload,updated_at=EXCLUDED.updated_at""",
                    (RECEIPT, json.dumps(state, separators=(',', ':'))))
        return state


def run(storage, records, *, apply, identity):
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Authoritative PostgreSQL required')
    with closing(storage._conn()) as conn:
        if not apply:
            return dry_run(conn, records)
        started = monotonic()
        result = batch(conn, records, identity)
        while result['status'] == 'CHECKPOINTED' and monotonic() - started < WALL:
            result = batch(conn, records, identity)
        return result


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (384 * 1024**2,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (35, 40))
    storage = StorageService(initialize_schema=False)
    with closing(storage._conn()) as conn, conn.cursor() as cur:
        cur.execute('SELECT current_database()')
        if cur.fetchone()[0] != 'aksje_paper_db':
            raise ValueError('Unexpected database')
    print(json.dumps(run(storage, manifest(), identity=IDENTITY,
                         apply=os.getenv('LEGACY_PURGE_MANIFEST_SHA256') == IDENTITY)))
