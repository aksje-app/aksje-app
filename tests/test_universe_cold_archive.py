from hashlib import sha256
import json

import pytest

from test_revision_trade_postgres import pg
from learning_runtime import INDEX, PREFIX
from services.universe_cold_archive import RECEIPT, apply_archive


def seed(storage):
    rows = []
    for number in range(3):
        key = PREFIX + f'{number:064x}.json'
        doc = {'sha256': f'{number + 3:064x}', 'gzip_base64': 'YQ=='}
        storage.write_json(key, doc)
        raw = json.dumps(doc)
        rows.append({'key': key, 'sha256': doc['sha256'], 'bytes': len(raw),
                     'raw_sha256': sha256(raw.encode()).hexdigest(),
                     'at': '2026-11-10T00:00:00+00:00'})
    saved = [{**r, 'status': 'READY', 'engine': 'AUTONOMY_UNIVERSE'} for r in rows]
    saved[-1]['engine'] = 'AUTONOMY'
    storage.write_json(INDEX, {'records': saved, 'bytes': sum(r['bytes'] for r in rows), 'gaps': 105})
    return rows


def test_cold_archive_is_atomic_idempotent_and_updates_budget(pg):
    rows = seed(pg)
    expected_db = "entry_exit_test"
    result = apply_archive(pg, rows[:2], expected_db=expected_db)
    assert result['removed'] == 2
    assert result['released_bytes'] == sum(r['bytes'] for r in rows[:2])
    assert pg.read_json(INDEX)['gaps'] == 105
    assert pg.read_json(INDEX)['bytes'] == rows[-1]['bytes']
    assert [r['key'] for r in pg.read_json(INDEX)['records']] == [rows[-1]['key']]
    assert pg.read_json(rows[0]['key']) is None
    assert pg.read_json(rows[-1]['key'])
    assert pg.read_json(RECEIPT) == result
    assert apply_archive(pg, rows[:2], expected_db=expected_db) == result


def test_changed_source_or_wrong_stream_preserves_everything(pg):
    rows = seed(pg)
    expected_db = "entry_exit_test"
    original = pg.read_json(INDEX)
    pg.write_json(rows[1]['key'], {'changed': True})
    for requested in (rows[:2], rows[-1:]):
        with pytest.raises(ValueError):
            apply_archive(pg, requested, expected_db=expected_db)
    assert pg.read_json(INDEX) == original
    assert pg.read_json(RECEIPT) is None
    assert pg.read_json(rows[0]['key'])
