import copy
import json
import os
import random

import pytest

from services import compact_history_codec as codec
from services import phase2_execution_plan as plans
from services.storage_service import StorageService


@pytest.fixture
def storage(monkeypatch, tmp_path):
    url = os.getenv('STORAGE_ANALYSIS_TEST_DATABASE_URL') or os.getenv('TEST_POSTGRES_URL')
    if not url:
        pytest.skip('Isolated PostgreSQL required')
    monkeypatch.setenv('DATABASE_URL', url)
    instance = StorageService(database_url=url, base_dir=tmp_path, mode='postgres', allow_local_fallback=False)
    instance.init_db()
    with instance._conn() as conn, conn.cursor() as cur:
        cur.execute('TRUNCATE app_kv_store, app_jsonl_store')
    return instance


IDENTITY = {'host': 'test', 'database': 'test_copy', 'target': 'isolated-restore'}


def payload(label):
    repeated = random.Random(233).randbytes(4300).hex()
    return json.dumps({'label': label, 'rows': [{'id': i, 'diagnosis': repeated} for i in range(120)]})


def insert(storage, name, raw):
    with storage._conn() as conn, conn.cursor() as cur:
        cur.execute('INSERT INTO app_kv_store(name,payload,updated_at) VALUES(%s,%s,%s)',
                    (name, raw, 'original-time'))


def test_complete_plan_replays_reviewed_token_and_preserves_bytes(storage):
    name = codec.SCOPES[2] + 'receipt.json'
    # Many repeated values compress much better with the codec than PGLZ.
    raw = payload('learning outcome retained exactly')
    insert(storage, name, raw)
    plan = plans.create_plan(storage, stage='compact', scope=codec.SCOPES[2],
                             identity=IDENTITY, commit='commit-one')
    assert plan['complete']
    assert plans.summary(plan)['scanned'] == 1
    plans.save_plan(storage, plan)
    result = plans.execute_plan(storage, approval=plan['manifest'], identity=IDENTITY, commit='commit-one')
    assert result['status'] == 'COMPLETE'
    assert result['applied'] == 1
    assert storage.read_json(name) == json.loads(raw)
    with storage._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT updated_at FROM app_kv_store WHERE name=%s', (name,))
        assert cur.fetchone()[0] == 'original-time'
    again = plans.execute_plan(storage, approval=plan['manifest'], identity=IDENTITY, commit='commit-one')
    assert again == result


def test_review_binds_scope_commit_identity_and_entire_plan(storage):
    plan = plans.create_plan(storage, stage='compact', scope=codec.SCOPES[0],
                             identity=IDENTITY, commit='commit-one')
    plans.save_plan(storage, plan)
    for identity, commit in [({**IDENTITY, 'database': 'other'}, 'commit-one'), (IDENTITY, 'changed-commit')]:
        with pytest.raises(ValueError, match='target or deployed commit'):
            plans.execute_plan(storage, approval=plan['manifest'], identity=identity, commit=commit)
    changed = copy.deepcopy(plan)
    changed['scope'] = 'learning_2/'
    with pytest.raises(ValueError, match='SHA-256'):
        plans._validate(changed, plan['manifest'], IDENTITY, 'commit-one')
    with pytest.raises(ValueError, match='unapproved'):
        plans.create_plan(storage, stage='compact', scope='learning_2/', identity=IDENTITY, commit='commit-one')


def test_changed_source_stops_and_does_not_replace_reviewed_approval(storage):
    name = codec.SCOPES[2] + 'receipt.json'
    raw = payload('retained independent receipt')
    insert(storage, name, raw)
    plan = plans.create_plan(storage, stage='compact', scope=codec.SCOPES[2],
                             identity=IDENTITY, commit='commit-one')
    assert plans.summary(plan)['candidates'] == 1
    plans.save_plan(storage, plan)
    newer = payload('newer receipt, must survive')
    with storage._conn() as conn, conn.cursor() as cur:
        cur.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s', (newer, name))
    with pytest.raises(ValueError, match='approved manifest'):
        plans.execute_plan(storage, approval=plan['manifest'], identity=IDENTITY, commit='commit-one')
    assert storage.read_json(name) == json.loads(newer)
    with pytest.raises(RuntimeError, match='new reviewed plan'):
        plans.execute_plan(storage, approval=plan['manifest'], identity=IDENTITY, commit='commit-one')


def test_ambiguous_checkpoint_requires_receipt_reconciliation(storage):
    plan = plans.create_plan(storage, stage='compact', scope=codec.SCOPES[0],
                             identity=IDENTITY, commit='commit-one')
    plans.save_plan(storage, plan)
    plans._checkpoint(storage, plan['manifest'], {'manifest': plan['manifest'], 'next_entry': 0,
                       'in_flight': 0, 'status': 'RUNNING', 'applied': 0,
                       'native_value_bytes_released': 0, 'results': []})
    with pytest.raises(RuntimeError, match='ambiguous outcome'):
        plans.execute_plan(storage, approval=plan['manifest'], identity=IDENTITY, commit='commit-one')


def test_session_guard_prevents_concurrent_plan_execution(storage):
    plan = plans.create_plan(storage, stage='compact', scope=codec.SCOPES[0],
                             identity=IDENTITY, commit='commit-one')
    plans.save_plan(storage, plan)
    with storage._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(%s)', (plans.EXECUTION_LOCK,))
        with pytest.raises(RuntimeError, match='Another reviewed-plan'):
            plans.execute_plan(storage, approval=plan['manifest'], identity=IDENTITY, commit='commit-one')
