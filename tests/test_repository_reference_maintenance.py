"""Safety gates for full-coverage auditing and historical strategy deduplication."""
import json
import os
from pathlib import Path
import random
import struct
from uuid import uuid4

import pytest

from repositories.application import StrategyDecisionRepository, StrategyRunRepository
from services.repository_reference_maintenance import STATE_PREFIX, run, restore
from services.storage_references import content_hash, version_key
from services.storage_service import StorageService
from tools.audit_repository_duplicates import _copy_aggregate, audit


@pytest.fixture
def postgres(tmp_path, monkeypatch):
    url = os.getenv('TEST_POSTGRES_URL')
    if not url:
        pytest.skip('TEST_POSTGRES_URL is required')
    monkeypatch.delenv('STORAGE_STRATEGY_REFERENCES_ENABLED', raising=False)
    monkeypatch.delenv('STORAGE_SHARED_REFERENCES_ENABLED', raising=False)
    return StorageService(database_url=url, base_dir=tmp_path, allow_local_fallback=False)


def _raw(storage, name):
    with storage._conn() as conn, conn.cursor() as cursor:
        cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (name,))
        row = cursor.fetchone()
        return row[0] if row else None


def _fixture(storage, *, small=False):
    suffix = uuid4().hex
    rng = random.Random(234)
    decisions = [{'decision_id': suffix + f'-d-{index}', 'run_id': suffix,
                  'data': '' if small else rng.randbytes(4096).hex(), 'label': 'Ålesund'}
                 for index in range(2 if small else 24)]
    value = {'strategy_run_id': suffix, 'decisions': decisions, 'after_decisions': {'preserve': True}}
    key = StrategyRunRepository._item_key(suffix)
    sources = [key]
    for decision in decisions:
        item_key = StrategyDecisionRepository._item_key(decision['decision_id'])
        sources.append(item_key)
        storage.write_json(item_key, decision)
    storage.write_json(key, value)
    return key, value, sources


def _cleanup(storage, key, value, sources):
    keys = [*sources, version_key(value), *(version_key(item) for item in value['decisions'])]
    with storage._conn() as conn, conn.cursor() as cursor:
        from hashlib import sha256
        prefix = STATE_PREFIX + sha256(key.encode()).hexdigest() + '/'
        cursor.execute('DELETE FROM app_kv_store WHERE name=ANY(%s) OR starts_with(name,%s)', (keys, prefix))


def test_binary_aggregate_copy_is_utf8_exact_and_detects_truncation(tmp_path):
    raw = json.dumps([{'label': 'Ålesund 日本', 'id': 1}], ensure_ascii=False).encode('utf-8')
    envelope = b'PGCOPY\n\xff\r\n\x00' + struct.pack('!iihi', 0, 0, 1, len(raw)) + raw + b'\xff\xff'

    class Cursor:
        def mogrify(self, sql, args):
            assert args == ("safe'key",)
            return b'query supplied by psycopg2 parameter quoting'

        def copy_expert(self, sql, stream):
            for offset in range(0, len(envelope), 7):
                stream.write(envelope[offset:offset + 7])

    from hashlib import sha256
    path = tmp_path / 'aggregate.json'
    assert _copy_aggregate(Cursor(), "safe'key", path, len(raw)) == sha256(raw).hexdigest()
    assert path.read_bytes() == raw
    assert not path.with_suffix('.copy').exists()
    with pytest.raises(ValueError, match='byte count'):
        _copy_aggregate(Cursor(), "safe'key", path, len(raw) + 1)


def test_full_audit_validates_individuals_absent_from_aggregate(postgres, monkeypatch):
    suffix = uuid4().hex
    class ScopedRepository(StrategyDecisionRepository):
        ITEM_PREFIX = StrategyDecisionRepository.ITEM_PREFIX + '/' + suffix
    repository = ScopedRepository(postgres)
    repository._key = 'repositories/audit-' + suffix + '.json'
    repository.INDEX_KEY = 'repositories/audit-index-' + suffix + '.json'
    matching = {'decision_id': suffix, 'value': 'Ålesund'}
    unpaired_key = repository._item_key(suffix + '-extra')
    keys = [repository.key, repository.INDEX_KEY, repository._item_key(suffix), unpaired_key]
    try:
        postgres.write_json(repository.key, [matching, {'decision_id': suffix + '-old'}])
        postgres.write_json(repository._item_key(suffix), matching)
        # An invalid individual outside the aggregate must not escape coverage.
        postgres.write_json(unpaired_key, {'decision_id': 'different-key'})
        result = audit(postgres, repository)
        assert result['status'] == 'INCOMPLETE'
        assert result['aggregate_rows'] == 2
        assert result['individual_rows'] == 2
        assert result['individual_without_aggregate_id'] == 1
        assert result['individual_inventory']['invalid_item_identity'] == 1
        assert result['records'] == {'identical': 1, 'legacy_only': 1}
    finally:
        for key in keys:
            postgres.delete_json(key)


@pytest.mark.parametrize('invalid_identity', [False, True])
@pytest.mark.parametrize('seconds_per_element,expected_keepalives', [(31.0, 3), (1.0, 1)])
def test_full_audit_keeps_same_readonly_snapshot_during_few_large_elements(
        postgres, monkeypatch, invalid_identity, seconds_per_element, expected_keepalives):
    import psycopg2
    from tools import audit_repository_duplicates as auditor

    suffix = uuid4().hex
    class ScopedRepository(StrategyDecisionRepository):
        ITEM_PREFIX = StrategyDecisionRepository.ITEM_PREFIX + '/' + suffix
    repository = ScopedRepository(postgres)
    repository._key = 'repositories/audit-heartbeat-' + suffix + '.json'
    repository.INDEX_KEY = 'repositories/audit-heartbeat-index-' + suffix + '.json'
    entries = [{'decision_id': suffix + str(index), 'large': 'Å' * 131072, 'ordinal': index}
               for index in range(3)]
    if invalid_identity:
        for entry in entries:
            entry.pop('decision_id')
    individual = {'decision_id': suffix + '0', 'large': 'Å' * 131072, 'ordinal': 0}
    keys = [repository.key, repository._item_key(individual['decision_id'])]
    observed = []
    clock = {'now': 0.0}
    original_connect = psycopg2.connect
    original_iterator = StorageService._iter_local_json_array

    class RecordingCursor(psycopg2.extensions.cursor):
        def execute(self, query, parameters=None):
            result = super().execute(query, parameters)
            if query == 'SELECT 1':
                super().execute("""SELECT current_setting('transaction_read_only'),
                    current_setting('transaction_isolation'),
                    current_setting('idle_in_transaction_session_timeout'),
                    txid_current_snapshot()::text""")
                observed.append((clock['now'], self.connection.get_backend_pid(), *self.fetchone()))
            return result

    def slow_elements(path, *, strict=False):
        for entry in original_iterator(path, strict=strict):
            clock['now'] += seconds_per_element
            yield entry

    try:
        postgres.write_json(repository.key, entries)
        postgres.write_json(keys[1], individual)
        originals = {key: _raw(postgres, key) for key in keys}
        expected = auditor.audit(postgres, repository)
        with monkeypatch.context() as patch:
            patch.setattr(auditor, 'monotonic', lambda: clock['now'])
            patch.setattr(StorageService, '_iter_local_json_array', staticmethod(slow_elements))
            patch.setattr(psycopg2, 'connect', lambda *args, **kwargs: original_connect(
                *args, cursor_factory=RecordingCursor, **kwargs))
            result = auditor.audit(postgres, repository)
        assert result == expected
        assert result['aggregate_rows'] == 3
        assert result['individual_rows'] == 1
        if invalid_identity:
            assert result['records'] == {'invalid_identity': 3}
        else:
            assert result['records'] == {'identical': 1, 'legacy_only': 2}
        assert len(observed) == expected_keepalives
        if seconds_per_element > 5:
            assert clock['now'] - observed[0][0] > 60
        assert len({row[1] for row in observed}) == 1
        assert len({row[5] for row in observed}) == 1
        assert all(row[2:5] == ('on', 'repeatable read', '1min') for row in observed)
        assert {key: _raw(postgres, key) for key in keys} == originals
    finally:
        for key in keys:
            postgres.delete_json(key)


def test_shared_migration_preserves_values_order_newer_decisions_and_exact_rollback(postgres):
    key, value, sources = _fixture(postgres)
    # The latest authoritative item is different from this run's embedded past
    # decision. It must survive while that historical embedded version remains.
    changed = {**value['decisions'][0], 'newer': 'authoritative'}
    postgres.write_json(sources[1], changed)
    originals = {name: _raw(postgres, name) for name in sources}
    protected_key = 'controlled_learning/v2/test-' + uuid4().hex + '.json'
    postgres.write_json(protected_key, {'never_modify': True})
    protected_raw = _raw(postgres, protected_key)
    try:
        dry = run(postgres, name=key)
        assert dry['status'] == 'DRY_RUN'
        assert dry['source_rows'] == len(sources) - 1
        with pytest.raises(ValueError, match='manifest'):
            run(postgres, name=key, mode='apply', approval='stale')
        result = run(postgres, name=key, mode='apply', approval=dry['manifest'])
        assert result['status'] == 'APPLIED'
        assert result['native_value_bytes_released'] > result['new_row_overhead_reserve_bytes']
        assert postgres.read_json(key) == value
        assert postgres.read_json(sources[1]) == changed
        assert _raw(postgres, protected_key) == protected_raw
        assert run(postgres, name=key)['status'] == 'ALREADY_REFERENCED'
        recovery = restore(postgres, receipt_key=result['receipt'])
        restored = restore(postgres, receipt_key=result['receipt'], mode='restore', approval=recovery['manifest'])
        assert restored['status'] == 'RESTORED'
        assert {name: _raw(postgres, name) for name in sources} == originals
        assert _raw(postgres, result['receipt']) is not None
        assert _raw(postgres, result['receipt'][:-5] + '.restored.json') is not None
    finally:
        _cleanup(postgres, key, value, sources)
        postgres.delete_json(protected_key)


def test_tiny_values_cannot_create_storage_increase(postgres):
    key, value, sources = _fixture(postgres, small=True)
    originals = {name: _raw(postgres, name) for name in sources}
    try:
        dry = run(postgres, name=key)
        result = run(postgres, name=key, mode='apply', approval=dry['manifest'])
        assert result['status'] == 'NO_NATIVE_GAIN_ROLLED_BACK'
        assert {name: _raw(postgres, name) for name in sources} == originals
        assert _raw(postgres, version_key(value)) is None
    finally:
        _cleanup(postgres, key, value, sources)


def test_changed_manifest_and_locked_source_fail_without_writing(postgres):
    key, value, sources = _fixture(postgres)
    try:
        dry = run(postgres, name=key)
        changed = {**value['decisions'][0], 'changed_after_review': True}
        postgres.write_json(sources[1], changed)
        with pytest.raises(ValueError, match='manifest'):
            run(postgres, name=key, mode='apply', approval=dry['manifest'])
        dry = run(postgres, name=key)
        with postgres._conn() as lock_conn, lock_conn.cursor() as lock:
            lock.execute('SELECT name FROM app_kv_store WHERE name=%s FOR UPDATE', (key,))
            with pytest.raises(ValueError, match='locked'):
                run(postgres, name=key, mode='apply', approval=dry['manifest'])
        assert _raw(postgres, version_key(value)) is None
    finally:
        _cleanup(postgres, key, value, sources)


def test_recovery_preserves_newer_production_write(postgres):
    key, value, sources = _fixture(postgres)
    try:
        dry = run(postgres, name=key)
        result = run(postgres, name=key, mode='apply', approval=dry['manifest'])
        assert result['status'] == 'APPLIED'
        newer = {**value['decisions'][0], 'newer_after_migration': True}
        postgres.write_json(sources[1], newer)
        with pytest.raises(ValueError, match='preserve newer'):
            restore(postgres, receipt_key=result['receipt'])
        assert postgres.read_json(sources[1]) == newer
    finally:
        _cleanup(postgres, key, value, sources)


def test_existing_shared_target_lock_defers_apply_and_decision_scope_reuses_it(postgres):
    key, value, sources = _fixture(postgres)
    target = version_key(value['decisions'][0])
    postgres.write_json(target, value['decisions'][0])
    originals = {name: _raw(postgres, name) for name in sources}
    try:
        dry = run(postgres, name=key)
        import psycopg2
        with postgres._conn() as lock_conn, lock_conn.cursor() as cursor:
            cursor.execute('SELECT name FROM app_kv_store WHERE name=%s FOR UPDATE', (target,))
            with pytest.raises(psycopg2.errors.LockNotAvailable):
                run(postgres, name=key, mode='apply', approval=dry['manifest'])
        assert {name: _raw(postgres, name) for name in sources} == originals
        standalone = run(postgres, name=sources[1])
        assert standalone['new_version_rows'] == 0
        result = run(postgres, name=sources[1], mode='apply', approval=standalone['manifest'])
        assert result['status'] == 'APPLIED'
        assert postgres.read_json(sources[1]) == value['decisions'][0]
        recovery = restore(postgres, receipt_key=result['receipt'])
        restore(postgres, receipt_key=result['receipt'], mode='restore', approval=recovery['manifest'])
        assert _raw(postgres, sources[1]) == originals[sources[1]]
        # This receipt is keyed by the decision rather than the run.
        with postgres._conn() as conn, conn.cursor() as cursor:
            from hashlib import sha256
            prefix = STATE_PREFIX + sha256(sources[1].encode()).hexdigest() + '/'
            cursor.execute('DELETE FROM app_kv_store WHERE starts_with(name,%s)', (prefix,))
    finally:
        _cleanup(postgres, key, value, sources)


def test_recovery_receipt_cannot_expand_mutation_scope(postgres):
    key, value, sources = _fixture(postgres)
    try:
        dry = run(postgres, name=key)
        result = run(postgres, name=key, mode='apply', approval=dry['manifest'])
        receipt = json.loads(_raw(postgres, result['receipt']))
        receipt['sources'] = {'controlled_learning/v2/prospective.json': next(iter(receipt['sources'].values()))}
        postgres.write_json(result['receipt'], receipt)
        with pytest.raises(ValueError, match='out-of-scope'):
            restore(postgres, receipt_key=result['receipt'])
    finally:
        _cleanup(postgres, key, value, sources)


def test_reuses_compacted_shared_run_without_new_full_copies(postgres):
    from services import compact_history_codec as codec
    key, value, sources = _fixture(postgres)
    value['repeated_report_text'] = 'Historical report content. ' * 20000
    postgres.write_json(key, value)
    target = version_key(value)
    compressed = codec.encode(json.dumps(value, ensure_ascii=False, default=str))
    assert codec.MARKER in compressed
    with postgres._conn() as conn, conn.cursor() as cur:
        cur.execute('INSERT INTO app_kv_store(name,payload,updated_at) VALUES(%s,%s,NOW()::text)', (target, compressed))
    original = _raw(postgres, key)
    try:
        dry = run(postgres, name=key)
        assert dry['status'] == 'DRY_RUN'
        result = run(postgres, name=key, mode='apply', approval=dry['manifest'])
        assert result['status'] == 'APPLIED'
        assert _raw(postgres, target) == compressed
        assert postgres.read_json(key) == value
        recovery = restore(postgres, receipt_key=result['receipt'])
        restore(postgres, receipt_key=result['receipt'], mode='restore', approval=recovery['manifest'])
        assert _raw(postgres, key) == original
    finally:
        _cleanup(postgres, key, value, sources)
