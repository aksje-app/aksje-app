from hashlib import sha256
import json
import random

import pytest

from repositories.application import MarketSnapshotRepository, StrategyRunRepository, StrategyDecisionRepository
from services import compact_history_codec as codec
from services.history_storage_audit import audit_scope
from services.nok_preparation_maintenance import run as migrate_nok, restore as restore_nok
from services.storage_references import version_key, reference, referenced_fields
from test_revision_trade_postgres import pg


def _canonical(run_id, payload):
    return {'run_id': run_id, 'payload': payload,
            'content_hash': sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                             separators=(',', ':')).encode()).hexdigest()}


def test_history_audit_checks_every_page_and_preserves_different_fields(pg):
    documents = {}
    for index in range(67):
        run_id = f'AUDIT-{index}'
        payload = {'run_id': run_id, 'same': {'label': 'Å', 'rows': [1, 2]}, 'different': [index]}
        documents[codec.SCOPES[0] + run_id + '.json'] = _canonical(run_id, payload)
        if index != 66:
            documents['market_intelligence/runs/' + run_id + '.json'] = {
                **payload, 'different': [index + 1], 'notification': {'sent': True},
            }
    pg.write_json_documents(documents)
    receipts = []
    result = audit_scope(pg, codec.SCOPES[0], emit=receipts.append)
    assert result['status'] == 'AUDITED'
    assert result['rows'] == len(receipts) == 67
    assert len({item['name'] for item in receipts}) == 67
    assert all(item['canonical_hash_valid'] for item in receipts)
    assert result['comparisons']['same']['identical_rows'] == 66
    assert result['comparisons']['same']['missing_rows'] == 1
    assert result['comparisons']['different']['different_rows'] == 66
    assert result['comparisons']['different']['missing_rows'] == 1
    assert audit_scope(pg, codec.SCOPES[0])['coverage_sha256'] == result['coverage_sha256']


def test_history_audit_marks_oversized_dependency_and_bad_canonical_checksum(pg):
    run_id = 'oversized-target'
    payload = {'run_id': run_id, 'same': 1}
    pg.write_json(codec.SCOPES[0] + run_id + '.json', _canonical(run_id, payload))
    pg.write_json('market_intelligence/runs/' + run_id + '.json', {**payload, 'large': 'x' * 8000})
    result = audit_scope(pg, codec.SCOPES[0], max_document_bytes=4096)
    assert result['status'] == 'INCOMPLETE'
    assert result['rows'] == 1
    assert result['classifications'] == {'INCOMPLETE_OVERSIZED': 1}
    pg.write_json(codec.SCOPES[0] + run_id + '.json', {**_canonical(run_id, payload), 'content_hash': 'wrong'})
    result = audit_scope(pg, codec.SCOPES[0])
    assert result['status'] == 'INCOMPLETE'
    assert result['classifications'] == {'CANONICAL_CHECKSUM_MISMATCH': 1}


def test_history_audit_limits_combined_reference_materialization(pg):
    targets = [{'large': letter * 3000, 'small': index} for index, letter in enumerate(('x', 'y'))]
    fields = {str(index): reference(version_key(value), index, 'small') for index, value in enumerate(targets)}
    key = codec.SCOPES[1] + 'bounded-dependencies.json'
    pg.write_json_documents(
        {key: referenced_fields({'0': 0, '1': 1}, fields)},
        immutable={version_key(value): value for value in targets},
    )
    # The expanded view is tiny, but loading both full sources would exceed the
    # total budget. This must be recorded as incomplete, never as no duplication.
    result = audit_scope(pg, codec.SCOPES[1], max_document_bytes=4096)
    assert result['status'] == 'INCOMPLETE'
    assert result['classifications'] == {'INCOMPLETE_OVERSIZED': 1}


def _preparation(pg, name='one', *, mismatching_snapshot=False):
    random_bytes = random.Random(234).randbytes(70_000).hex()
    snapshot = {'snapshot_id': 'SNAP-' + name, 'candidates': [{'evidence': random_bytes}]}
    run = {'strategy_run_id': 'RUN-' + name, 'decisions': [{'decision_id': 'd1', 'evidence': random_bytes}]}
    prepared = {'source_sha256': 'immutable-input', 'settings': {}, 'candidates': [],
                'market_snapshot': snapshot, 'parallel_strategy_run': run,
                'portfolio_before': {'cash': 1234.50}}
    snapshot_key = MarketSnapshotRepository._item_key(snapshot['snapshot_id'])
    documents = {
        snapshot_key: {**snapshot, 'different': True} if mismatching_snapshot else snapshot,
        version_key(run): run,
        StrategyRunRepository._item_key(run['strategy_run_id']): run,
        codec.SCOPES[1] + name + '.json': prepared,
    }
    pg.write_json_documents(documents)
    return codec.SCOPES[1] + name + '.json', prepared, snapshot_key


def test_nok_migration_reuses_existing_sources_and_retains_exact_input(pg):
    key, prepared, snapshot_key = _preparation(pg)
    before = audit_scope(pg, codec.SCOPES[1])
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
        original_wire = cur.fetchone()[0]
    assert before['comparisons']['market_snapshot']['identical_rows'] == 1
    dry = migrate_nok(pg)
    assert dry['documents'][0]['fields'].keys() == {'market_snapshot', 'parallel_strategy_run'}
    with pytest.raises(ValueError, match='manifest'):
        migrate_nok(pg, mode='apply', approval='stale')
    applied = migrate_nok(pg, mode='apply', approval=dry['manifest'])
    assert applied['status'] == 'APPLIED'
    assert pg.read_json(key) == prepared
    assert pg.read_json(snapshot_key) == prepared['market_snapshot']
    assert pg.read_json(version_key(prepared['parallel_strategy_run'])) == prepared['parallel_strategy_run']
    assert applied['documents'][0]['after_native_value_bytes'] < dry['documents'][0]['native_value_bytes']
    assert migrate_nok(pg)['documents'] == []
    rollback = restore_nok(pg, receipt_key=applied['documents'][0]['receipt'])
    restored = restore_nok(pg, receipt_key=applied['documents'][0]['receipt'], mode='restore', approval=rollback['manifest'])
    assert restored['status'] == 'RESTORED'
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
        assert cur.fetchone()[0] == original_wire


def test_nok_migration_keeps_mismatching_field_and_rejects_changed_source(pg):
    key, prepared, _ = _preparation(pg, mismatching_snapshot=True)
    dry = migrate_nok(pg)
    assert dry['documents'][0]['fields'].keys() == {'parallel_strategy_run'}
    changed = {**prepared, 'portfolio_before': {'cash': 321}}
    pg.write_json(key, changed)
    with pytest.raises(ValueError, match='manifest'):
        migrate_nok(pg, mode='apply', approval=dry['manifest'])
    dry = migrate_nok(pg)
    applied = migrate_nok(pg, mode='apply', approval=dry['manifest'])
    assert applied['status'] == 'APPLIED'
    assert pg.read_json(key) == changed


def test_nok_migration_rolls_back_when_receipt_write_fails(pg):
    key, prepared, _ = _preparation(pg)
    dry = migrate_nok(pg)
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("""CREATE FUNCTION reject_nok_receipt() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NEW.name LIKE 'maintenance/nok_preparation_references_v1/%%' THEN
                RAISE EXCEPTION 'injected receipt failure';
              END IF;
              RETURN NEW;
            END $$;
            CREATE TRIGGER reject_nok_receipt BEFORE INSERT ON app_kv_store
            FOR EACH ROW EXECUTE FUNCTION reject_nok_receipt();""")
    with pytest.raises(Exception, match='injected receipt failure'):
        migrate_nok(pg, mode='apply', approval=dry['manifest'])
    assert pg.read_json(key) == prepared
    assert migrate_nok(pg)['manifest'] == dry['manifest']


def test_nok_reuses_migrated_strategy_run_and_restores_exact_nested_root_order(pg, monkeypatch):
    from services.repository_reference_maintenance import run as migrate_strategy

    monkeypatch.delenv('STORAGE_COMPACT_HISTORY_ENABLED', raising=False)
    key, prepared, _ = _preparation(pg, name='migrated-run')
    old_run = prepared['parallel_strategy_run']
    run = {**old_run, 'metadata': {'after_decisions': 'retained'}, 'schema_version': 1}
    prepared = {**prepared, 'parallel_strategy_run': run}
    pg.delete_json(version_key(old_run))
    run_key = StrategyRunRepository._item_key(run['strategy_run_id'])
    decision = run['decisions'][0]
    pg.write_json_documents({
        key: prepared, run_key: run,
        StrategyDecisionRepository._item_key(decision['decision_id']): decision,
    })
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
        original_wire = cur.fetchone()[0]

    strategy_plan = migrate_strategy(pg, name=run_key)
    assert strategy_plan['status'] == 'DRY_RUN'
    assert migrate_strategy(pg, name=run_key, mode='apply', approval=strategy_plan['manifest'])['status'] == 'APPLIED'
    immutable = pg.read_json(version_key(run))
    assert immutable == run
    assert list(immutable) != list(run)
    assert list(immutable)[-1] == 'decisions'

    dry = migrate_nok(pg)
    expected = dry['documents'][0]
    assert set(expected['fields']) == {'market_snapshot', 'parallel_strategy_run'}
    assert expected['referenced_field_orders'] == {'parallel_strategy_run': list(run)}
    applied = migrate_nok(pg, mode='apply', approval=dry['manifest'])
    assert applied['status'] == 'APPLIED'
    assert applied['native_value_bytes_released'] > 0
    assert pg.read_json(key) == prepared
    receipt = applied['documents'][0]['receipt']
    recovery = restore_nok(pg, receipt_key=receipt)
    assert restore_nok(pg, receipt_key=receipt, mode='restore', approval=recovery['manifest'])['status'] == 'RESTORED'
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
        assert cur.fetchone()[0] == original_wire


def test_nok_keeps_nested_order_difference_even_when_semantically_equal(pg):
    key, prepared, _ = _preparation(pg, name='nested-order')
    run = prepared['parallel_strategy_run']
    decision = run['decisions'][0]
    changed = {**run, 'decisions': [{field: decision[field] for field in reversed(list(decision))}]}
    assert changed == run
    assert json.dumps(changed) != json.dumps(run)
    pg.write_json(version_key(run), changed)
    dry = migrate_nok(pg)
    expected = dry['documents'][0]
    assert set(expected['fields']) == {'market_snapshot'}
    assert expected['referenced_field_orders'] == {}
    applied = migrate_nok(pg, mode='apply', approval=dry['manifest'])
    assert applied['status'] == 'APPLIED'
    assert pg.read_json(key) == prepared
