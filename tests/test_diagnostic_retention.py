from datetime import datetime, timedelta, timezone
import json

import pytest

from services import diagnostic_retention as retention
from test_revision_trade_postgres import pg

NOW = datetime(2026, 12, 11, 16, tzinfo=timezone.utc)


def add(pg, key, payload, timestamp):
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('INSERT INTO app_jsonl_store(name,payload,created_at) VALUES (%s,%s,%s) RETURNING id',
                    (key, payload, timestamp))
        return cur.fetchone()[0]


def at(days):
    return retention._cutoff(NOW, timedelta(days=days))


def test_postgres_retention_uses_exact_keys_and_archives_restorable_rows(pg, monkeypatch, tmp_path):
    old = add(pg, retention.FX_EVENTS, '{"text":"Ørn"}', at(2))
    current = add(pg, retention.FX_EVENTS, '{}', at(.99))
    invalid = add(pg, retention.FX_EVENTS, '{}', '2025-99-99 00:00:00+00')
    protect = ['alerts/currency_alert_events_future.jsonl', 'controlled_learning/v2/outcomes.jsonl',
               'controlled_learning/audit.jsonl', 'notifications/pushover_audit.jsonl']
    other = {key: add(pg, key, '{}', at(60)) for key in protect}
    oom = add(pg, 'runtime/oom_breadcrumb_events.jsonl', '{}', at(15))
    oom_recent = add(pg, 'runtime/oom_breadcrumb_events.jsonl', '{}', at(13))
    log = add(pg, 'operations/run_traces.jsonl', json.dumps({'s':'x'*4520}), at(31))
    pg.write_json('runtime/oom_breadcrumb_latest.json', {'keep': True})
    pg.write_json('simulation_restarts/safe/bundle_stub.json', {'keep': True})

    key = 'auto_test_lab/latest.json'
    pg.write_json(key, {'result': 91})
    keeper = add(pg, retention.DUPLICATES[key], '{"result": 91}', at(90))
    pg.write_json('auto_test_lab/fund_latest.json', {'result': 99})
    add(pg, 'auto_test_lab/fund_history.jsonl', '{"result": 1}', at(90))

    dry = retention.run(pg, now=NOW)
    assert dry['status'] == 'DRY_RUN'
    assert dry['streams'][retention.FX_EVENTS]['rows'] == 1
    assert dry['duplicates'][key]['history_id'] == keeper
    assert pg.read_json(key) == {'result': 91}
    result = retention.run(pg, enabled=True, now=NOW)
    assert result['streams'][retention.FX_EVENTS]['rows'] == 1
    assert result['duplicates'][key]['history_id'] == keeper
    assert pg.read_json(key) is None
    assert pg.read_json('auto_test_lab/fund_latest.json') == {'result': 99}
    assert pg.read_json('runtime/oom_breadcrumb_latest.json') == {'keep': True}

    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT id FROM app_jsonl_store')
        visible = {row[0] for row in cur.fetchall()}
        assert {current, invalid, oom_recent, keeper, *other.values()} <= visible
        assert {old, oom, log}.isdisjoint(visible)
        cur.execute('SELECT payload FROM app_kv_store WHERE name LIKE %s', (retention.ARCHIVE + '%',))
        archived = [row for payload, in cur.fetchall() for row in retention.decode_archive(json.loads(payload))]
        assert {row[0] for row in archived} == {old, oom, log}
        cur.execute('CREATE TEMP TABLE restore_probe (id bigint, name text, payload text, created_at text)')
        cur.executemany('INSERT INTO restore_probe VALUES (%s,%s,%s,%s)', archived)
        cur.execute('SELECT id,name,payload,created_at FROM restore_probe ORDER BY id')
        assert [list(row) for row in cur.fetchall()] == sorted(archived)
    assert retention.run(pg, enabled=True, now=NOW)['streams'][retention.FX_EVENTS]['rows'] == 0


def test_busy_reports_and_broken_backup_leave_rows_untouched(pg, monkeypatch):
    from execution_coordination import _REPORT_EXECUTION_LOCK_ID

    add(pg, retention.FX_EVENTS, '{}', at(2))
    with pg._conn() as guard, guard.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(%s)', (_REPORT_EXECUTION_LOCK_ID,))
        assert retention.run(pg, enabled=True, now=NOW)['status'] == 'DEFERRED_BUSY'

    def broken(_):
        raise ValueError('corrupt backup')

    with monkeypatch.context() as isolated:
        isolated.setattr(retention, 'decode_archive', broken)
        with pytest.raises(ValueError, match='corrupt backup'):
            retention.run(pg, enabled=True, now=NOW)
    assert retention.run(pg, now=NOW)['streams'][retention.FX_EVENTS]['rows'] == 1
    assert pg.read_json(retention.STATE) is None


def test_expired_postgres_diagnostic_is_not_reimported_from_local_mirror(pg, tmp_path, monkeypatch):
    import durable_runtime
    from repositories.application import RepositoryRegistry

    key = 'operations/errors.jsonl'
    path = tmp_path / 'errors.jsonl'
    path.write_text('{"event":"old"}\n')
    monkeypatch.setattr(durable_runtime, '_repositories', lambda: RepositoryRegistry(pg))
    assert durable_runtime.read_events(key, path) == []
    assert pg.read_jsonl(key) == []


def test_currency_alert_view_is_limited_to_rolling_24_hours(monkeypatch):
    import currency_alert_service as service

    class Store:
        def read_jsonl(self, name, limit):
            assert name == retention.FX_EVENTS
            return [
                {'timestamp': (NOW - timedelta(hours=24, seconds=1)).isoformat()},
                {'timestamp': (NOW - timedelta(hours=24)).isoformat(), 'event': 'edge'},
                {'timestamp': NOW.isoformat(), 'event': 'new'},
                {'timestamp': 'invalid'},
                {'timestamp': (NOW + timedelta(seconds=1)).isoformat()},
            ]

    monkeypatch.setattr(service, '_storage', Store)
    monkeypatch.setattr(service, '_now', lambda: NOW)
    assert [row['event'] for row in service.get_currency_alert_events()] == ['edge', 'new']
