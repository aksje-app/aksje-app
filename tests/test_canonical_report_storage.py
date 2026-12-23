import json
import random

import pytest

from services import canonical_report_storage as canonical
from services import compact_history_codec as codec
from services.canonical_report_maintenance import run, restore
from services.storage_references import FIELDS, reference_info, version_key
from test_revision_trade_postgres import pg


def _record(run_id='MI-EXACT'):
    rng = random.Random(234)
    payload = {
        'run_id': run_id, 'stable': {'evidence': rng.randbytes(32_000).hex()},
        'candidates': [{'ticker': 'EXACT', 'diagnostics': rng.randbytes(12_000).hex()}],
        'after_candidates': {'label': 'Ålesund'},
    }
    record = {'result_id': 'RESULT-' + run_id, 'run_id': run_id,
              'content_hash': canonical.canonical_hash(payload), 'stored_at': 'original', 'payload': payload,
              'consumers': ['PDF', 'TOP_PICKS']}
    delivery = {**payload, 'candidates': [{'ticker': 'DIFFERENT', 'diagnostics': 'x' * 5000}],
                'notification': {'sent': True}, 'canonical_result': {'result_id': record['result_id']}}
    return canonical.PREFIX + record['result_id'] + '.json', record, canonical.DELIVERY_PREFIX + run_id + '.json', delivery


def _raw(storage, key):
    with storage._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
        row = cur.fetchone()
        return row[0] if row else None


def test_writer_shares_exact_fields_and_retains_mutable_delivery_after_flag_rollback(pg, monkeypatch):
    monkeypatch.setenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', 'true')
    key, record, delivery_key, delivery = _record()
    assert pg.write_json_immutable(key, record) == record
    stored = json.loads(_raw(pg, key))
    assert reference_info(stored[FIELDS]['fields']['payload'])[0] == version_key(record['payload'])
    assert pg.read_json(version_key(record['payload'])) == record['payload']
    pg.write_json_aliases(delivery_key, delivery, aliases={'market_intelligence/latest_run.json': None})
    encoded_delivery = json.loads(_raw(pg, delivery_key))
    assert encoded_delivery[FIELDS]['fields'].keys() == {'stable'}
    assert encoded_delivery[FIELDS]['document']['candidates'] == delivery['candidates']
    assert pg.read_json(delivery_key) == pg.read_json('market_intelligence/latest_run.json') == delivery

    monkeypatch.delenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED')
    updated = {**delivery, 'notification': {'sent': False, 'retry': True}}
    pg.write_json(delivery_key, updated)
    assert pg.read_json(delivery_key) == updated
    assert pg.read_json('market_intelligence/latest_run.json') == delivery
    assert pg.read_json(key) == record
    assert pg.write_json_immutable(key, {**record, 'stored_at': 'retry'}) == record


def test_conflicting_immutable_retry_creates_no_shared_orphan(pg, monkeypatch):
    monkeypatch.setenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', 'true')
    key, record, _, _ = _record()
    pg.write_json_immutable(key, record)
    different = {**record['payload'], 'different': True}
    retry = {**record, 'payload': different, 'content_hash': canonical.canonical_hash(different)}
    assert pg.write_json_immutable(key, retry) == record
    assert pg.read_json(version_key(different)) is None


def test_compact_shared_payload_is_readable_by_every_reader_and_immutable_publisher(pg, monkeypatch):
    from services.history_storage_audit import audit_scope
    from tools.nok_operator.operator_common import ReadOnlyStorage
    monkeypatch.setenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', 'true')
    monkeypatch.setenv('STORAGE_COMPACT_HISTORY_ENABLED', 'true')
    monkeypatch.setenv('DATABASE_URL', pg.database_url)
    key, record, delivery_key, delivery = _record()
    payload = {**record['payload'], 'stable': {'evidence': record['payload']['stable']['evidence'][:2000] * 100}}
    record = {**record, 'payload': payload, 'content_hash': canonical.canonical_hash(payload)}
    delivery = {**delivery, 'stable': payload['stable']}
    pg.write_json_immutable(key, record)
    target = version_key(payload)
    assert codec.MARKER in json.loads(_raw(pg, target))
    pg.write_json_aliases(delivery_key, delivery, aliases={'market_intelligence/latest_run.json': None})
    assert pg.read_json(key) == record
    assert ReadOnlyStorage().read_json(key) == record
    assert ReadOnlyStorage().read_json('market_intelligence/latest_run.json') == delivery
    assert audit_scope(pg, codec.SCOPES[0])['status'] == 'AUDITED'
    # A later normal immutable publisher may reuse the same compact target.
    pg.write_json_documents({}, immutable={target: payload})
    assert pg.read_json(target) == payload


def test_failed_immutable_publication_rolls_back_shared_source(pg, monkeypatch):
    monkeypatch.setenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', 'true')
    key, record, _, _ = _record()
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("""CREATE FUNCTION reject_canonical_source() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NEW.name LIKE 'autonomi_core/learning_reporting/results/%%' THEN
                RAISE EXCEPTION 'injected canonical publication failure';
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER reject_canonical_source BEFORE INSERT ON app_kv_store
            FOR EACH ROW EXECUTE FUNCTION reject_canonical_source();""")
    with pytest.raises(Exception):
        pg.write_json_immutable(key, record, attempts=1)
    assert pg.read_json(key) is None
    assert pg.read_json(version_key(record['payload'])) is None


def test_historical_pair_migration_and_byte_exact_restore(pg, monkeypatch):
    monkeypatch.delenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', raising=False)
    key, record, delivery_key, delivery = _record()
    pg.write_json_immutable(key, record)
    pg.write_json(delivery_key, delivery)
    originals = {name: _raw(pg, name) for name in (key, delivery_key)}
    dry = run(pg, name=key)
    assert dry['fields'] == ['stable']
    with pytest.raises(ValueError, match='manifest'):
        run(pg, name=key, mode='apply', approval='wrong')
    applied = run(pg, name=key, mode='apply', approval=dry['manifest'])
    assert applied['status'] == 'APPLIED'
    assert applied['native_value_bytes_released'] > applied['overhead_reserve_bytes']
    assert applied['native_value_bytes_released'] == applied['before_native_value_bytes'] - applied['after_native_value_bytes']
    assert applied['after_native_value_bytes'] == applied['after_document_native_value_bytes'] + applied['receipt_native_value_bytes']
    assert pg.read_json(key) == record
    assert pg.read_json(delivery_key) == delivery
    rollback = restore(pg, receipt_key=applied['receipt'])
    result = restore(pg, receipt_key=applied['receipt'], mode='restore', approval=rollback['manifest'])
    assert result['status'] == 'RESTORED'
    assert {name: _raw(pg, name) for name in originals} == originals
    assert pg.read_json(version_key(record['payload'])) == record['payload']


def test_canonical_restore_rejects_receipt_outside_exact_pair_identity(pg, monkeypatch):
    from services.canonical_report_maintenance import RECEIPTS
    monkeypatch.delenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', raising=False)
    key, record, delivery_key, delivery = _record()
    pg.write_json_immutable(key, record)
    pg.write_json(delivery_key, delivery)
    dry = run(pg, name=key)
    applied = run(pg, name=key, mode='apply', approval=dry['manifest'])
    receipt = pg.read_json(applied['receipt'])
    wrong_path = RECEIPTS + '0' * 64 + '/' + dry['manifest'] + '.json'
    pg.write_json(wrong_path, receipt)
    with pytest.raises(ValueError, match='scope'):
        restore(pg, receipt_key=wrong_path)
    source = receipt['sources'].pop(delivery_key)
    receipt['sources']['market_intelligence/runs/subdirectory/unsafe.json'] = source
    pg.write_json(applied['receipt'], receipt)
    with pytest.raises(ValueError, match='scope'):
        restore(pg, receipt_key=applied['receipt'])


def test_canonical_scan_preserves_non_object_source(pg):
    key = canonical.PREFIX + 'invalid.json'
    pg.write_json(key, 17)
    assert run(pg, name=key)['status'] == 'REFERENCED_OR_NONCANONICAL_WIRE_PRESERVED'


def test_report_recovery_preserves_newer_delivery_and_migration_failure_is_atomic(pg, monkeypatch):
    monkeypatch.delenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', raising=False)
    key, record, delivery_key, delivery = _record()
    pg.write_json_immutable(key, record)
    pg.write_json(delivery_key, delivery)
    dry = run(pg, name=key)
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("""CREATE FUNCTION reject_delivery_rewrite() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NEW.name LIKE 'market_intelligence/runs/%%' THEN
                RAISE EXCEPTION 'injected delivery rewrite failure';
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER reject_delivery_rewrite BEFORE UPDATE ON app_kv_store
            FOR EACH ROW EXECUTE FUNCTION reject_delivery_rewrite();""")
    with pytest.raises(Exception, match='injected delivery rewrite failure'):
        run(pg, name=key, mode='apply', approval=dry['manifest'])
    assert pg.read_json(key) == record
    assert pg.read_json(delivery_key) == delivery
    assert pg.read_json(version_key(record['payload'])) is None
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('DROP TRIGGER reject_delivery_rewrite ON app_kv_store')
    applied = run(pg, name=key, mode='apply', approval=dry['manifest'])
    pg.write_json(delivery_key, {**delivery, 'notification': {'sent': False, 'newer': True}})
    with pytest.raises(ValueError, match='preserve newer'):
        restore(pg, receipt_key=applied['receipt'])


@pytest.mark.parametrize('safe_mode', ['false', 'true'])
def test_canonical_and_learning2_retention_protection_is_permanent(monkeypatch, safe_mode):
    import storage_retention as retention
    import public_report_store
    from services import safe_database_maintenance

    monkeypatch.setenv('STORAGE_SAFE_MAINTENANCE_APPLY', safe_mode)
    monkeypatch.delenv('DATABASE_URL', raising=False)
    protected = {
        canonical.PREFIX + 'RESULT-A.json', 'autonomi_core/learning_reporting/result_index.json',
        'controlled_learning/v2/intake.json', 'controlled_learning/v2/prospective_days/2026-12-11.json',
    }
    ordinary = {'market_intelligence/runs/old.json', 'market_intelligence/runs/new.json',
                'operations/run_traces/old.json', 'operations/run_traces/new.json'}

    class Store:
        names = protected | ordinary
        def backend(self): return 'test'
        def storage_usage_report(self): return {}
        def list_json_names(self): return sorted(self.names)
        def list_jsonl_names(self): return []
        def delete_json(self, name): self.names.remove(name)

    storage = Store()
    monkeypatch.setattr(retention, 'get_storage_service', lambda: storage)
    monkeypatch.setattr(retention, 'load_storage_retention_state', lambda: {})
    monkeypatch.setattr(retention, '_save_state', lambda state: state)
    # Even an old broad parent prefix cannot override the permanent guard.
    monkeypatch.setattr(retention, 'KV_LIMITS', {
        'autonomi_core/learning_reporting/': 0, 'controlled_learning/': 0,
        'market_intelligence/runs/': 1, 'operations/run_traces/': 1,
    })
    monkeypatch.setattr(safe_database_maintenance, 'run', lambda **_: {'state': 'COMPLETED'})
    monkeypatch.setattr(public_report_store, 'prune_expired_public_files', lambda: {})
    monkeypatch.setattr(public_report_store, 'prune_expired_public_reports', lambda: {})
    retention.run_storage_retention(apply=True)
    assert protected <= storage.names
    assert all(retention._is_protected_key(name) for name in protected)
    if safe_mode == 'false':
        assert len(storage.names - protected) == 2


def test_delivery_and_diagnostic_retention_limits_are_unchanged():
    from storage_retention import KV_LIMITS
    assert KV_LIMITS['market_intelligence/runs/'] == 15
    assert KV_LIMITS['market_intelligence/summaries/'] == 30
    assert KV_LIMITS['operations/run_traces/'] == 180
    assert 'autonomi_core/learning_reporting/' not in KV_LIMITS


def test_shared_delivery_retention_preserves_missing_gate_and_newest_complete_reports(pg, monkeypatch):
    from datetime import datetime, timezone
    from services.report_run_retention import prune
    monkeypatch.setenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', 'true')
    monkeypatch.setenv('REPORT_RUN_RETENTION_ENABLED', 'true')
    archive = []
    keys = []
    for index in range(7):
        key, record, delivery_key, delivery = _record('MI-' + str(index))
        payload = {**record['payload'], 'created_at': '2026-12-01T10:00:00Z' if index < 2 else '2026-12-03T10:00:00Z',
                   'report_document': {'content': 'report' * 1000}, 'persistence': {'ok': True}}
        if index < 5:
            payload['final_release_gate'] = {'ok': True}
        record = {**record, 'payload': payload, 'content_hash': canonical.canonical_hash(payload)}
        pg.write_json_immutable(key, record)
        delivery = {**payload, 'canonical_result': {'result_id': record['result_id']}}
        pg.write_json(delivery_key, delivery)
        assert 'report_document' in json.loads(_raw(pg, delivery_key))[FIELDS]['fields']
        archive.append({'run_id': payload['run_id'], 'created_at': payload['created_at'], 'report_state': 'FINAL'})
        keys.append((key, delivery_key))
    pg.write_json('repositories/reports.json', archive)
    result = prune(storage=pg, now=datetime(2026, 12, 3, 20, tzinfo=timezone.utc))
    assert result['removed'] == {'market_intelligence': 2}
    assert all(pg.read_json(key) is not None for key, _ in keys)
    assert all(pg.read_json(keys[index][1]) is None for index in (0, 1))
    assert all(pg.read_json(keys[index][1]) is not None for index in (2, 3, 4, 5, 6))
