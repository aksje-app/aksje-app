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
    stale = {'at': old['at'], 'status': 'APPLIED', 'mode': 'apply', 'scanned': 6,
             'candidates': 2, 'compressed': 2, 'passes': 0, 'native_bytes': 500_000}
    monkeypatch.setattr(view, 'dashboard_data', lambda *args, **kwargs: {
        'current': current, 'samples': [old], 'diagnostics': {},
        'compaction': {'latest': stale, 'success': stale}, 'safe_maintenance': {},
    })
    monkeypatch.setattr(view, 'StorageService', lambda **kwargs: type('Storage', (), {
        'database_url': f'postgresql://user:secret@{view.PRODUCTION_RESOURCE}/database',
    })())

    calls = []

    class Dashboard:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def columns(self, count):
            return [self] * count

        def tabs(self, labels):
            calls.append(('tabs', labels))
            return [self] * len(labels)

        def __getattr__(self, name):
            return lambda *args, **kwargs: calls.append((name, args, kwargs))

    view.render_database_maintenance(Dashboard())
    assert ('metric', ('Fysisk databasestørrelse', '2,500 GB'), {}) in calls
    assert ('metric', ('Endring i perioden', '+100,000 MB'), {}) in calls
    assert ('metric', ('Målt reduksjon ved flytting', '1,385 GB'), {}) in calls
    assert ('warning', ('Ingen vellykket kjøring innen forventet tid',), {}) in calls
    assert ('tabs', ['Oversikt', 'Jobber', 'Tabeller']) in calls
    assert any(call[0] == 'line_chart' for call in calls)
    assert 'secret' not in str(calls)


def test_run_history_is_bounded_and_keeps_errors():
    at = datetime(2026, 12, 13, tzinfo=timezone.utc)
    previous = {'at': at.isoformat(), 'status': 'COMPLETE', 'records': 2}
    state = {'latest': previous, 'success': previous}
    assert maintenance.recent_receipts(state) == [previous]
    for number in range(maintenance.RECEIPT_LIMIT + 2):
        maintenance._receipt(state, at + timedelta(minutes=number + 1), 'FAILED', 'apply',
                             successful=False, error='TimeoutError')
    assert len(maintenance.recent_receipts(state)) == maintenance.RECEIPT_LIMIT
    assert state['latest']['error'] == 'TimeoutError'
    assert state['success'] == previous


def test_dashboard_renders_in_streamlit(monkeypatch):
    pytest.importorskip('streamlit')
    from streamlit.testing.v1 import AppTest
    import database_maintenance_ui as view

    now = datetime.now(timezone.utc)
    row = {'at': now.isoformat(), 'database_bytes': 2_500_000_000,
           'tables': {'public.app_kv_store': 2_300_000_000}}
    receipt = {'at': row['at'], 'status': 'COMPLETE', 'mode': 'apply',
               'records': 20, 'archived': 20, 'logical_bytes': 100000}
    monkeypatch.setattr(view, 'dashboard_data', lambda *args, **kwargs: {
        'current': row, 'samples': [row], 'diagnostics': {'latest': receipt, 'success': receipt},
        'compaction': {}, 'safe_maintenance': {},
    })
    app = AppTest.from_string(
        'import streamlit as st\n'
        'from database_maintenance_ui import render_database_maintenance\n'
        'render_database_maintenance(st)\n'
    ).run()
    assert not app.exception
    assert [tab.label for tab in app.tabs] == ['Oversikt', 'Jobber', 'Tabeller']
    assert app.metric[0].value == '2,500 GB'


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
