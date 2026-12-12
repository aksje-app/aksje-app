"""Production approval boundaries for multiple independent storage transactions."""
from contextlib import closing
import copy
import os
import random
from uuid import uuid4

import pytest

from repositories.application import StrategyDecisionRepository, StrategyRunRepository
from services.repository_reference_batch import plan_batch, apply_batch
from services.repository_reference_maintenance import RUN_SCOPE
from services.storage_service import StorageService


@pytest.fixture
def postgres(tmp_path, monkeypatch):
    url = os.getenv('TEST_POSTGRES_URL')
    if not url:
        pytest.skip('TEST_POSTGRES_URL is required')
    import psycopg2
    from psycopg2 import sql
    from psycopg2.extensions import make_dsn
    schema = 'test_repository_batch_' + uuid4().hex
    with closing(psycopg2.connect(url)) as conn, conn, conn.cursor() as cur:
        cur.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    for name in ('STORAGE_STRATEGY_REFERENCES_ENABLED', 'STORAGE_SHARED_REFERENCES_ENABLED'):
        monkeypatch.delenv(name, raising=False)
    try:
        dsn = make_dsn(url, options=f'-c search_path={schema}')
        yield StorageService(database_url=dsn, base_dir=tmp_path, mode='postgres', allow_local_fallback=False)
    finally:
        with closing(psycopg2.connect(url)) as conn, conn, conn.cursor() as cur:
            cur.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))


def _runs(storage, count=3, *, shared_decisions=False):
    rng = random.Random(234)
    groups = []
    for index in range(count):
        run_id = uuid4().hex
        if shared_decisions and groups:
            decisions = groups[0][1]['decisions']
        else:
            decisions = [{'decision_id': run_id + f'-d-{n}', 'data': rng.randbytes(4096).hex()}
                         for n in range(12)]
        value = {'strategy_run_id': run_id, 'decisions': decisions, 'label': 'ordered exact history'}
        name = StrategyRunRepository._item_key(run_id)
        storage.write_json(name, value)
        for item in decisions:
            storage.write_json(StrategyDecisionRepository._item_key(item['decision_id']), item)
        groups.append((name, value))
    return sorted(groups)


def test_exact_reviewed_batch_applies_multiple_items_and_reports_pagination(postgres):
    original = _runs(postgres)
    plan = plan_batch(postgres, limit=2)
    assert plan['status'] == 'PLAN_READY'
    assert plan['next'] == original[1][0]
    assert not plan['complete']
    assert [item['name'] for item in plan['items']] == [key for key, _ in original[:2]]
    with pytest.raises(ValueError, match='exact global'):
        apply_batch(postgres, plan=plan, approval='unreviewed')
    altered = copy.deepcopy(plan)
    altered['items'][0]['manifest'] = '0' * 64
    with pytest.raises(ValueError, match='exact global'):
        apply_batch(postgres, plan=altered, approval=plan['manifest'])
    result = apply_batch(postgres, plan=plan, approval=plan['manifest'])
    assert result['status'] == 'APPLIED_BATCH'
    assert result['applied'] == 2
    assert result['batch_finished'] and not result['complete']
    assert result['native_value_bytes_released'] > 0
    followup = plan_batch(postgres, after=result['next'], limit=2)
    assert followup['complete']
    assert [item['name'] for item in followup['items']] == [original[2][0]]
    assert apply_batch(postgres, plan=followup, approval=followup['manifest'])['complete']
    for name, value in original:
        assert postgres.read_json(name) == value


def test_changed_source_stops_before_any_unreviewed_item(postgres):
    original = _runs(postgres)
    plan = plan_batch(postgres, limit=3)
    first, value = original[0]
    postgres.write_json(first, {**value, 'changed_after_review': True})
    result = apply_batch(postgres, plan=plan, approval=plan['manifest'])
    assert result['status'] == 'DEFERRED_SOURCE_CHANGED'
    assert result['applied'] == result['processed'] == 0
    assert result['next'] == ''
    assert result['stopped_at'] == first
    for name, _ in original[1:]:
        assert plan_batch(postgres, after=first, limit=2)['items'][0]['status'] == 'DRY_RUN'


def test_shared_decision_changes_require_a_new_reviewed_plan(postgres):
    original = _runs(postgres, count=2, shared_decisions=True)
    plan = plan_batch(postgres, limit=10)
    assert [item['status'] for item in plan['items']] == ['DRY_RUN', 'DRY_RUN']
    result = apply_batch(postgres, plan=plan, approval=plan['manifest'])
    assert result['status'] == 'DEFERRED_ITEM_SAFETY_CHECK'
    assert result['applied'] == result['processed'] == 1
    assert not result['batch_finished']
    assert result['next'] == original[0][0]
    assert result['stopped_at'] == original[1][0]
    # Re-planning is explicit. The previously shared decision versions can now
    # satisfy the second historical run without producing full copies again.
    second_plan = plan_batch(postgres, after=result['next'], limit=10)
    assert second_plan['items'][0]['status'] == 'DRY_RUN'
    second = apply_batch(postgres, plan=second_plan, approval=second_plan['manifest'])
    assert second['applied'] == 1
    assert second['complete']
    for name, value in original:
        assert postgres.read_json(name) == value


def test_inserted_postreview_item_is_never_implicitly_added_to_batch(postgres):
    original = _runs(postgres, count=1)
    plan = plan_batch(postgres, limit=10)
    newcomer = _runs(postgres, count=1)[0]
    result = apply_batch(postgres, plan=plan, approval=plan['manifest'])
    assert result['processed'] == 1
    assert [item['name'] for item in result['results']] == [original[0][0]]
    with postgres._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (newcomer[0],))
        assert '__storage_reference_v1__' not in cur.fetchone()[0]


def test_full_scope_global_approval_binds_child_manifests_and_reuses_one_job(postgres):
    from services.repository_reference_batch import plan_scope, apply_scope
    original = _runs(postgres, count=26)
    plan = plan_scope(postgres, max_items=100)
    assert plan['complete'] and plan['item_count'] == 26
    assert [len(batch['items']) for batch in plan['batches']] == [25, 1]
    altered = copy.deepcopy(plan)
    altered['batches'][1]['items'][0]['manifest'] = '0' * 64
    with pytest.raises(ValueError, match='global scope'):
        apply_scope(postgres, plan=altered, approval=plan['manifest'])
    result = apply_scope(postgres, plan=plan, approval=plan['manifest'])
    assert result['status'] == 'APPLIED_SCOPE'
    assert result['complete'] and result['applied'] == result['processed'] == 26
    assert result['next'] == original[-1][0]
    for name, value in original:
        assert postgres.read_json(name) == value


def test_full_scope_ceiling_is_explicitly_incomplete_and_cannot_be_applied(postgres):
    from services.repository_reference_batch import plan_scope, apply_scope
    _runs(postgres, count=2)
    plan = plan_scope(postgres, max_items=1)
    assert plan['status'] == 'INCOMPLETE_ITEM_LIMIT'
    assert not plan['complete']
    with pytest.raises(ValueError, match='complete, reviewed scope'):
        apply_scope(postgres, plan=plan, approval=plan['manifest'])


def test_scope_plan_is_bound_to_database_target_and_schema(postgres, tmp_path):
    from psycopg2.extensions import make_dsn
    from services.repository_reference_batch import plan_scope, apply_scope
    _runs(postgres, count=1)
    plan = plan_scope(postgres)
    other = StorageService(database_url=make_dsn(postgres.database_url, options='-c search_path=pg_catalog'),
                           base_dir=tmp_path, mode='postgres', allow_local_fallback=False, initialize_schema=False)
    with pytest.raises(ValueError, match='different database target'):
        apply_scope(other, plan=plan, approval=plan['manifest'])
