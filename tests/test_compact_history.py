import json
import os
import random
from uuid import uuid4

import pytest

from services import compact_history_codec as codec
from services.compact_history_maintenance import run
from services.storage_service import StorageService


def _payload():
    rng = random.Random(233)
    repeated = rng.randbytes(4300).hex()
    return {'source_sha256': 'exact', 'rows': [
        {'id': i, 'diagnosis': repeated, 'label': 'Ålesund'}
        for i in range(120)
    ]}


def test_byte_exact_codec_and_corruption():
    raw = json.dumps(_payload(), ensure_ascii=False, indent=1)
    encoded = json.loads(codec.encode(raw))
    assert codec.decode(encoded) == raw
    encoded[codec.MARKER]['sha256'] = '0' * 64
    with pytest.raises(codec.CompactHistoryError):
        codec.decode(encoded)
    assert codec.encode('{}') == '{}'
    assert not codec.eligible('controlled_learning/v2/prospective.json')
    assert not codec.eligible('simulation_restarts/live/bundle.json')
    assert not codec.eligible('autonomous_portfolio/nok_preparation/subdir/document.json')


def test_storage_dry_apply_restore(monkeypatch, tmp_path):
    url = os.getenv('TEST_POSTGRES_URL')
    if not url:
        pytest.skip('TEST_POSTGRES_URL is required')
    monkeypatch.delenv('STORAGE_COMPACT_HISTORY_ENABLED', raising=False)
    storage = StorageService(database_url=url, base_dir=tmp_path, allow_local_fallback=False)
    scope = codec.SCOPES[0]
    stem = 'compact-test-' + uuid4().hex
    key = scope + stem + 'a.json'
    start = scope + stem
    storage.write_json_immutable(key, _payload())
    try:
        dry = run(storage, scope=scope, after=start, limit=1)
        assert len(dry['documents']) == 1
        with pytest.raises(ValueError, match='manifest'):
            run(storage, scope=scope, after=start, limit=1, mode='apply', approval='stale')
        applied = run(storage, scope=scope, after=start, limit=1, mode='apply', approval=dry['manifest'])
        assert applied['status'] == 'APPLIED'
        assert storage.read_json(key) == _payload()
        assert storage.write_json_immutable(key, {'other': True}) == _payload()
        restore = run(storage, scope=scope, after=start, limit=1, mode='dry-restore')
        assert len(restore['documents']) == 1
        assert run(storage, scope=scope, after=start, limit=1, mode='restore', approval=restore['manifest'])['status'] == 'RESTORED'
        assert run(storage, scope=scope, after=start, limit=1)['manifest'] == dry['manifest']
        assert storage.read_json(key) == _payload()
    finally:
        storage.delete_json(key)


def test_production_writer_flag_and_legacy_aggregate_audit(monkeypatch, tmp_path):
    from repositories.application import StrategyDecisionRepository
    from tools.audit_repository_duplicates import audit

    url = os.getenv('TEST_POSTGRES_URL')
    if not url:
        pytest.skip('TEST_POSTGRES_URL is required')
    monkeypatch.setenv('STORAGE_COMPACT_HISTORY_ENABLED', 'true')
    monkeypatch.setenv('STORAGE_STRATEGY_REFERENCES_ENABLED', 'true')
    storage = StorageService(database_url=url, base_dir=tmp_path, allow_local_fallback=False)
    suffix = uuid4().hex
    repository = StrategyDecisionRepository(storage)
    monkeypatch.setattr(repository, '_key', f'repositories/test-audit-{suffix}.json')
    repository.INDEX_KEY = f'repositories/test-index-{suffix}.json'
    key = codec.SCOPES[1] + suffix + '.json'
    row = {'decision_id': suffix, 'label': 'Selskap Å'}
    repository.upsert(row)
    try:
        storage.write_json(repository.key, [
            row, {**row, 'label': 'changed'}, {'decision_id': 'legacy-' + suffix},
        ])
        assert audit(storage, repository)['records'] == {
            'identical': 1, 'different': 1, 'repeated_identity': 1, 'legacy_only': 1,
        }
        storage.mutate_json(key, lambda _: _payload())
        assert storage.read_json(key) == _payload()
        with storage._conn() as conn, conn.cursor() as cur:
            cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
            assert codec.MARKER in json.loads(cur.fetchone()[0])
    finally:
        for name in (key, repository.key, repository.INDEX_KEY, repository._item_key(suffix)):
            storage.delete_json(name)
