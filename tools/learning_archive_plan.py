"""Inventory or copy a bounded learning archive batch. Production access is read-only."""
import argparse
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.safe_database_maintenance import POLICY

KEY_FILTER = r'^controlled_learning/(history/|experiment_frames[.]json$|forward/|v2/)'
ARCHIVE_LIMIT = 64 * 1024**2


def inventory(service, *, after='', limit=20, archive=False):
    if not 1 <= limit <= 20:
        raise ValueError('Batch size must be between 1 and 20')
    conn = service._conn()
    try:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='15s'")
            cur.execute("""
                SELECT name, octet_length(payload), pg_column_size(payload),
                       encode(sha256(convert_to(payload,'UTF8')),'hex')
                FROM app_kv_store WHERE name > %s AND name ~ %s ORDER BY name LIMIT %s
            """, (after, KEY_FILTER, limit))
            rows = [{'name': name, 'logical_bytes': logical, 'stored_payload_bytes': physical, 'sha256': digest}
                    for name, logical, physical, digest in cur.fetchall()]
            if archive:
                if sum(row['logical_bytes'] for row in rows) > ARCHIVE_LIMIT:
                    raise ValueError('Reduce batch size to archive within 64 MiB')
                for row in rows:
                    cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (row['name'],))
                    row['payload'] = cur.fetchone()[0]
            return rows
    finally:
        conn.close()


def classify(name):
    if name.endswith('experiment_frames.json'):
        return 'ARKIVERBAR MED FALLBACK (staged_entry_history_audit)'
    if name.endswith('/index.json') or name.endswith('/active_inputs.json'):
        return 'KRITISK INDEKS (learning_runtime, learning_weekly_runtime, exporter)'
    if '/evidence/' in name or '/runs/' in name or '/delivery/' in name:
        return 'VERDIFULLT REVISJONSGRUNNLAG (Learning 2.0)'
    if re.fullmatch(r'controlled_learning/history/[a-f0-9]{64}[.]json', name):
        return 'ARKIVERBART INNDATAGRUNNLAG (index, replay, eksport og skygge)'
    return 'VERDIFULL FREMDRIFT (behold til forbruker og rekonstruksjon er validert)'


def verify_archive(path):
    with gzip.open(path, 'rb') as source:
        raw = source.read(ARCHIVE_LIMIT * 2 + 1)
    if len(raw) > ARCHIVE_LIMIT * 2:
        raise ValueError('Archive exceeds restore budget')
    batch = json.loads(raw)
    if len(batch['rows']) > 20 or batch['policy'] != POLICY:
        raise ValueError('Invalid archive manifest')
    names = set()
    for row in batch['rows']:
        payload = row['payload'].encode('utf-8')
        if (row['name'] in names or not re.search(KEY_FILTER, row['name'])
                or any(part in {'', '.', '..'} for part in row['name'].split('/'))
                or len(payload) != row['logical_bytes'] or sha256(payload).hexdigest() != row['sha256']):
            raise ValueError('Archive checksum or key mismatch')
        names.add(row['name'])
        json.loads(payload)
    return batch


def export_archive(path, records):
    bundle = {'policy': POLICY, 'rows': records}
    raw = json.dumps(bundle, ensure_ascii=False, separators=(',', ':')).encode()
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor, 'wb') as file:
        with gzip.GzipFile(fileobj=file, filename='', mode='wb', mtime=0) as zipped:
            zipped.write(raw)
    if verify_archive(path) != bundle:
        raise ValueError('Archive round trip failed')
    return sha256(path.read_bytes()).hexdigest()


def restore_files(path, destination):
    """Restore exact raw JSON bytes into a fresh directory using no database."""
    batch = verify_archive(path)
    destination.mkdir(mode=0o700)
    for row in batch['rows']:
        target = destination.joinpath(*row['name'].split('/'))
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('xb') as file:
            file.write(row['payload'].encode('utf-8'))
        if sha256(target.read_bytes()).hexdigest() != row['sha256']:
            raise ValueError('Restore verification failed')
    return len(batch['rows'])


def main():
    from services.storage_service import get_storage_service
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--after', default='')
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--archive', type=Path)
    parser.add_argument('--restore-files', nargs=2, type=Path, metavar=('ARCHIVE', 'NEW_DIRECTORY'))
    args = parser.parse_args()
    if args.restore_files:
        print(json.dumps({'restored_verified': restore_files(*args.restore_files)}))
        return
    service = get_storage_service()
    if not service.using_postgres():
        raise ValueError('Read-only PostgreSQL connection required')
    rows = inventory(service, after=args.after, limit=args.limit, archive=bool(args.archive))
    print(json.dumps({'policy': POLICY, 'action': 'ARCHIVE_COPY' if args.archive else 'DRY_RUN',
                      'count': len(rows), 'cursor': rows[-1]['name'] if rows else None,
                      'production_logical_bytes_reclaimed': 0, 'production_physical_bytes_reclaimed': 0,
                      'archive_sha256': export_archive(args.archive, rows) if args.archive else None,
                      'rows': [{**{k:v for k,v in row.items() if k != 'payload'},
                                'classification': classify(row['name'])} for row in rows]}, indent=2))


if __name__ == '__main__':
    main()
