"""Regression tests for the scheduled cursor and read-only dashboard."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from uuid import uuid4

import pytest

from database_maintenance_ui import _next_run
from services import compact_history_codec as codec
from services import database_maintenance as maintenance
from services.storage_service import StorageService
from tests.test_compact_history import _payload


def test_next_run_uses_utc_schedule_and_rolls_over():
    morning = datetime(2026, 12, 13, 4, 16, tzinfo=timezone.utc)
    assert _next_run(morning, (4,), (17,)) == morning + timedelta(minutes=1)
    assert _next_run(morning + timedelta(minutes=1), (4,), (17,)) == morning + timedelta(days=1, minutes=1)
    assert _next_run(morning, range(24), (11, 21, 41, 51)) == morning + timedelta(minutes=5)


def test_job_plans_match_the_dashboard_schedule():
    from pathlib import Path

    import yaml

    compact = yaml.safe_load(Path('render-compact-history.yaml').read_text())['services'][0]
    diagnostic = yaml.safe_load(Path('render-diagnostic-retention.yaml').read_text())['services'][0]
    assert compact['schedule'] == '17 4 * * *'
    assert diagnostic['schedule'] == '11,21,41,51 * * * *'
    assert {e['key']: e.get('value') for e in compact['envVars']}['COMPACT_HISTORY_MODE'] == 'scheduled'


def test_dashboard_shows_measured_sizes_and_stale_job_status(monkeypatch):
    import database_maintenance_ui as view

    now = datetime.now(timezone.utc)
    current = {'at': now.isoformat(), 'database_bytes': 2_500_000_000,
               'tables': {'public.app_kv_store': 1_900_000_000}}
    old = {'at': (now - timedelta(days=2)).isoformat(), 'database_bytes': 2_400_000_000,
           'tables': {'public.app_kv_store': 1_800_000_000}}
    stale = {'at': old['at'], 'status': 'APPLIED'}
    monkeypatch.setattr(view, 'dashboard_data', lambda *args, **kwargs: {
        'current': current, 'samples': [old], 'diagnostics': {},
        'compaction': {'latest': stale, 'success': stale}, 'safe_maintenance': {},
    })
    monkeypatch.setattr(view, 'StorageService', lambda **kwargs: type('Storage', (), {
        'database_url': 'postgresql://user:secret@dpg-example-a/database',
    })())

    calls = []

    class Dashboard:
        def columns(self, count):
            return [self] * count

        def __getattr__(self, name):
            return lambda *args, **kwargs: calls.append((name, args, kwargs))

    view.render_database_maintenance(Dashboard())
    assert ('metric', ('Fysisk databasestørrelse', '2,500 GB'), {}) in calls
    assert ('metric', ('Endring i perioden', '+100,000 MB'), {}) in calls
    assert ('warning', ('Ingen vellykket kjøring innen forventet tid',), {}) in calls
    assert any(name == 'line_chart' for name, _, _ in calls)
    assert 'secret' not in str(calls)


def test_scheduled_compaction_resumes_and_is_reversible(tmp_path, monkeypatch):
    url = os.getenv('TEST_POSTGRES_URL')
    if not url:
        pytest.skip('TEST_POSTGRES_URL is required')
    import psycopg2
    from psycopg2 import sql

    monkeypatch.delenv('STORAGE_COMPACT_HISTORY_ENABLED', raising=False)
    schema = 'maintenance_v3_' + uuid4().hex
    with closing(psycopg2.connect(url)) as admin:
        with admin, admin.cursor() as cursor:
            cursor.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
        try:
            db = StorageService(base_dir=tmp_path,
                                database_url=psycopg2.extensions.make_dsn(url, options=f'-c search_path={schema}'),
                                allow_local_fallback=False)
            keys = [maintenance.SCHEDULED_SCOPE + f'{index}.json' for index in range(2)]
            protected = 'autonomous_portfolio/nok_preparation/active.json'
            data = _payload()
            for key in [*keys, protected]:
                db.write_json_immutable(key, data)

            over_budget = maintenance.compact.run(db, scope=maintenance.SCHEDULED_SCOPE,
                                                  limit=1, max_candidate_bytes=1)
            assert not over_budget['documents'] and over_budget['next'] == ''
            assert not over_budget['complete']

            first = maintenance.run_scheduled_compaction(db, scope=maintenance.SCHEDULED_SCOPE, apply=False, limit=1)
            second = maintenance.run_scheduled_compaction(db, scope=maintenance.SCHEDULED_SCOPE, apply=False, limit=1)
            assert first['status'] == second['status'] == 'DRY_RUN'
            assert first['candidates'] == second['candidates'] == 1
            assert not first['compressed'] and not second['compressed']

            for key in keys:
                applied = maintenance.run_scheduled_compaction(db, scope=maintenance.SCHEDULED_SCOPE, apply=True, limit=1)
                assert applied['status'] == 'APPLIED'
                assert applied['compressed'] == 1 and applied['native_bytes'] > 0
                assert db.read_json(key) == data
                with closing(db._conn()) as connection, connection, connection.cursor() as cursor:
                    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (key,))
                    assert json.loads(cursor.fetchone()[0])[codec.MARKER]
            assert db.read_json(protected) == data
            complete = maintenance.run_scheduled_compaction(db, scope=maintenance.SCHEDULED_SCOPE, apply=True, limit=1)
            assert complete['passes'] == 1 and complete['compressed'] == 0

            now = datetime(2026, 12, 13, tzinfo=timezone.utc)
            result = {'status': 'COMPLETE', 'streams': {'one': {'rows': 2, 'logical_bytes': 100}}}
            for hours in (0, 1, 6):
                maintenance.record_diagnostics(db, result, applied=True, now=now + timedelta(hours=hours))
            dashboard = maintenance.dashboard_data(db, now=now + timedelta(hours=6))
            assert len(dashboard['samples']) == 2
            assert dashboard['current']['database_bytes'] > 0
            assert dashboard['diagnostics']['success']['records'] == 2
            assert dashboard['compaction']['success']['passes'] == 1
        finally:
            with admin, admin.cursor() as cursor:
                cursor.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(schema)))
