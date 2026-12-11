"""Fail-closed target, capacity, manifest and physical-result operator gates."""

from dataclasses import replace
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
import json
import os
import sys
import time
from urllib.parse import urlsplit

import pytest

from tools import repack_storage as repack
from test_revision_trade_postgres import pg


def _env():
    now = datetime.now(timezone.utc).isoformat()
    return {
        'DATABASE_URL': 'postgresql://operator:secret-env-only@dpg-restore-a.example.com/test_db',
        'REPACK_TARGET': 'isolated-restore', 'REPACK_RESOURCE_ID': 'dpg-restore-a',
        'REPACK_PRODUCTION_RESOURCE_ID': 'dpg-production-a',
        'REPACK_EXPECTED_HOST': 'dpg-restore-a.example.com', 'REPACK_EXPECTED_DATABASE': 'test_db',
        'REPACK_TABLE': 'app_kv_store',
        'REPACK_DISK_EVIDENCE': json.dumps({'resource_id': 'dpg-restore-a', 'observed_at': now,
                                           'free_bytes': 17 * repack.GIB, 'used_bytes': 3 * repack.GIB,
                                           'capacity_bytes': 20 * repack.GIB}),
        'REPACK_AUDIT_EVIDENCE': json.dumps({'resource_id': 'dpg-restore-a', 'database': 'test_db',
                                            'snapshot_at': now, 'status': 'AUDITED',
                                            'coverage_sha256': 'a' * 64}),
    }


def _config():
    return repack.Config.from_env(_env())


def _receipt():
    return {'manifest': 'b' * 64,
            'plan': {'invariants': {'app_kv_store': {'rows': 5, 'wire_bytes': 50, 'raw_rows_sha256': 'c' * 64},
                                    'app_jsonl_store': {'rows': 3, 'wire_bytes': 20, 'raw_rows_sha256': 'd' * 64}}},
            'before': {'database_bytes': 2 * repack.GIB, 'max_wal_size': repack.GIB,
                       'wal': {'bytes': '10000', 'stats_reset': 'same'},
                       'extension': {'installed': repack.CLIENT_VERSION},
                       'relations': {'app_kv_store': {'relfilenode': 100, 'total_bytes': repack.GIB}}}}


def _after():
    return {'database_bytes': repack.GIB, 'wal': {'bytes': '13000', 'stats_reset': 'same'},
            'relations': {'app_kv_store': {'relfilenode': 200, 'total_bytes': repack.GIB // 2}}}


def _execution():
    return {'returncode': 0, 'timed_out': False, 'warning_or_skip_detected': False}


@pytest.mark.parametrize('key,value', [
    ('REPACK_TARGET', 'production'), ('REPACK_TABLE', 'other_table'),
    ('REPACK_ACTION', 'vacuum-full'), ('REPACK_EXPECTED_DATABASE', 'production'),
    ('REPACK_EXPECTED_HOST', 'dpg-production-a.example.com'),
    ('REPACK_RESOURCE_ID', 'dpg-production-a'), ('REPACK_PRODUCTION_RESOURCE_ID', ''),
    ('DATABASE_URL', 'postgresql://operator:secret@dpg-restore-a.example.com:6432/test_db'),
    ('DATABASE_URL', 'postgresql://operator:secret@dpg-restore-a.example.com/test_db?host=other'),
    ('DATABASE_URL', 'postgresql://operator:secret@dpg-restore-a.example.com/test_db?sslmode=disable'),
])
def test_reject_wrong_target_connection_and_actions(key, value):
    env = _env()
    env[key] = value
    with pytest.raises(repack.SafetyError):
        repack.Config.from_env(env)


def test_credentials_stay_out_of_argv_and_ambient_pg_redirects(monkeypatch):
    config = _config()
    monkeypatch.setenv('PGHOSTADDR', 'evil.example')
    monkeypatch.setenv('PGSERVICE', 'wrong-service')
    monkeypatch.setenv('UNRELATED_SECRET', 'do-not-forward')
    command, child = repack.command(config), config.child_env()
    assert '--no-kill-backend' in command and '--jobs=1' in command
    assert '--wait-timeout=5' in command and '--no-order' in command
    assert not any('secret-env-only' in part or config.host in part for part in command)
    assert child['PGPASSWORD'] == 'secret-env-only'
    assert child['PGHOST'] == config.host and child['PGDATABASE'] == config.database
    assert 'PGHOSTADDR' not in child and 'PGSERVICE' not in child and 'UNRELATED_SECRET' not in child
    assert 'secret-env-only' not in repr(config)
    with pytest.raises(repack.SafetyError):
        repack.command(replace(config, table='outside_allowlist'))


def test_disk_gate_requires_strict_free_margin_fresh_identity_and_wal_reserve():
    config = _config()
    required = 3 * repack.GIB
    exact = replace(config, disk={**config.disk, 'free_bytes': required})
    with pytest.raises(repack.SafetyError, match='Insufficient'):
        repack.verify_disk(exact, repack.GIB, repack.GIB)
    enough = replace(config, disk={**config.disk, 'free_bytes': required + 1})
    assert repack.verify_disk(enough, repack.GIB, repack.GIB)['free_bytes'] == required + 1
    for changed in ({'resource_id': 'dpg-production-a'}, {'observed_at': '2000-01-01T00:00:00Z'},
                    {'free_bytes': True}, {'free_bytes': 100 * repack.GIB}):
        with pytest.raises(repack.SafetyError):
            repack.verify_disk(replace(config, disk={**config.disk, **changed}), repack.GIB, repack.GIB)
    future = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
    with pytest.raises(repack.SafetyError):
        repack.verify_disk(replace(config, disk={**config.disk, 'observed_at': future}), repack.GIB, repack.GIB)
    with pytest.raises(repack.SafetyError, match='max_wal_size'):
        repack.verify_disk(config, repack.GIB, 2 * repack.GIB)


def test_audit_gate_requires_full_matching_evidence():
    config = _config()
    assert repack.verify_audit(config) == 'a' * 64
    for changed in ({'status': 'INCOMPLETE'}, {'resource_id': 'dpg-production-a'},
                    {'database': 'production'}, {'coverage_sha256': 'missing'},
                    {'snapshot_at': '2000-01-01T00:00:00Z'}):
        with pytest.raises(repack.SafetyError):
            repack.verify_audit(replace(config, audit={**config.audit, **changed}))


def test_missing_or_stale_manifest_blocks_before_mutation(monkeypatch):
    monkeypatch.setattr(repack, 'maintenance_lease', lambda config: nullcontext(lambda: None))
    monkeypatch.setattr(repack, 'preflight', lambda config: _receipt())
    def forbidden(*_args, **_kwargs):
        pytest.fail('Mutation was reached without an approved manifest')
    monkeypatch.setattr(repack, '_setup_extension', forbidden)
    monkeypatch.setattr(repack, '_run_client', forbidden)
    for action in ('apply', 'setup-extension'):
        with pytest.raises(repack.SafetyError, match='manifest'):
            repack.run(replace(_config(), action=action, approval='stale'), lambda *_: None)
    assert repack.run(_config(), lambda *_: None)['status'] == 'PREFLIGHT_ONLY'


def test_extension_setup_is_explicit_separate_and_then_requires_new_preflight(monkeypatch):
    calls = []
    monkeypatch.setattr(repack, 'maintenance_lease', lambda config: nullcontext(lambda: None))
    monkeypatch.setattr(repack, 'preflight', lambda config: _receipt())
    monkeypatch.setattr(repack, '_setup_extension', lambda config: calls.append(config.target))
    config = replace(_config(), action='setup-extension', approval='b' * 64)
    result = repack.run(config, lambda *_: None)
    assert result['status'] == 'EXTENSION_READY'
    assert result['next_step'] == 'new preflight before apply'
    assert calls == ['isolated-restore']


@pytest.mark.parametrize('case,expected', [
    ('success', 'PHYSICAL_REDUCTION_VERIFIED'),
    ('same_filenode', 'REPACK_NOT_VERIFIED'),
    ('warning', 'REPACK_NOT_VERIFIED'),
    ('nonzero', 'REPACK_NOT_VERIFIED'),
    ('timed_out', 'REPACK_NOT_VERIFIED'),
    ('changed_payload', 'INVARIANT_MISMATCH'),
    ('no_table_savings', 'REWRITTEN_WITHOUT_MEASURED_REDUCTION'),
    ('no_database_savings', 'REWRITTEN_WITHOUT_MEASURED_REDUCTION'),
])
def test_exit_code_alone_cannot_claim_physical_success(case, expected):
    config, receipt, after, execution = _config(), _receipt(), _after(), _execution()
    invariants = json.loads(json.dumps(receipt['plan']['invariants']))
    if case == 'same_filenode':
        after['relations'][config.table]['relfilenode'] = 100
    elif case == 'warning':
        execution['warning_or_skip_detected'] = True
    elif case == 'nonzero':
        execution['returncode'] = 1
    elif case == 'timed_out':
        execution['timed_out'] = True
    elif case == 'changed_payload':
        invariants[config.table]['raw_rows_sha256'] = 'changed'
    elif case == 'no_table_savings':
        after['relations'][config.table]['total_bytes'] = repack.GIB
    elif case == 'no_database_savings':
        after['database_bytes'] = 2 * repack.GIB
    result = repack.evaluate_result(config, receipt, after, invariants, execution)
    assert result['status'] == expected
    assert result['cluster_wal_bytes_generated_during_observation'] == 3000


def test_full_raw_fingerprints_include_every_row_and_nonpayload_columns(pg, monkeypatch):
    config = replace(_config(), database=urlsplit(pg.database_url).path.lstrip('/'))
    def connect(_config):
        conn = pg._conn()
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        return conn
    monkeypatch.setattr(repack, '_read_connection', connect)
    with pg._conn() as conn, conn.cursor() as cur:
        cur.executemany('INSERT INTO app_kv_store(name,payload) VALUES (%s,%s)',
                        [(f'keys/{i:04}.json', '{"value":"å"}') for i in range(267)])
        cur.executemany('INSERT INTO app_jsonl_store(id,name,payload) VALUES (%s,%s,%s)',
                        [(1000-i, f'logs/{i % 7}.jsonl', '{}') for i in range(259)])
    before = repack.fingerprints(config)
    assert before['app_kv_store']['rows'] == 267
    assert before['app_jsonl_store']['rows'] == 259
    assert before['app_kv_store']['wire_bytes'] == 267 * len('{"value":"å"}'.encode())
    assert repack.fingerprints(config) == before
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE app_kv_store SET updated_at='changed-metadata' WHERE name='keys/0250.json'")
    after = repack.fingerprints(config)
    assert after['app_kv_store']['raw_rows_sha256'] != before['app_kv_store']['raw_rows_sha256']
    assert after['app_kv_store']['wire_bytes'] == before['app_kv_store']['wire_bytes']
    assert after['app_jsonl_store'] == before['app_jsonl_store']


def test_fingerprint_large_pages_match_128_with_bounded_metadata(pg, monkeypatch):
    config = replace(_config(), database=urlsplit(pg.database_url).path.lstrip('/'))
    stats = []
    class CountingCursor(repack.psycopg2.extensions.cursor):
        def fetchall(self):
            rows = super().fetchall()
            if rows and len(rows[0]) == 5:
                strings = sum(len(value.encode()) for row in rows for value in row if isinstance(value, str))
                python_bytes = sys.getsizeof(rows) + sum(sys.getsizeof(row) + sum(sys.getsizeof(value) for value in row) for row in rows)
                stats.append((len(rows), strings, python_bytes))
            return rows
    def connect(_config):
        conn = repack.psycopg2.connect(pg.database_url, cursor_factory=CountingCursor)
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        return conn
    monkeypatch.setattr(repack, '_read_connection', connect)
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO app_kv_store(name,payload,updated_at) SELECT "
                    "(ARRAY['å','é','é','猫','z','Å','🙂'])[1+(i%7)]||'/'||lpad(i::text,6,'0'), "
                    "CASE WHEN i=4096 THEN repeat('å', 2*1024*1024) ELSE '{\"ok\":true}' END, "
                    "'2026-12-11 20:00:00+00' FROM generate_series(1,8201) AS s(i)")
        cur.execute("INSERT INTO app_jsonl_store(id,name,payload,created_at) SELECT i*17, "
                    "(ARRAY['å','猫','é'])[1+(i%3)]||'/events', "
                    "CASE WHEN i=4096 THEN repeat('猫',1024*1024) ELSE '{}' END, "
                    "'2026-12-11 20:00:00+00' FROM generate_series(1,8203) AS s(i)")
    measurements = {}
    for page_size in (128, 4096):
        monkeypatch.setattr(repack, 'FINGERPRINT_PAGE_ROWS', page_size)
        stats.clear()
        started = time.monotonic()
        result = repack.fingerprints(config)
        measurements[page_size] = (result, time.monotonic()-started, list(stats))
        assert max(count for count, _, _ in stats) <= page_size
        assert max(strings for _, strings, _ in stats) <= page_size * (repack.FINGERPRINT_METADATA_BYTES + 64)
    old, new = measurements[128], measurements[4096]
    assert old[0] == new[0]
    assert new[0]['app_kv_store']['rows'] == 8201
    assert new[0]['app_jsonl_store']['rows'] == 8203
    assert len(old[2]) == 130
    assert len(new[2]) == 6
    assert max(count for count, _, _ in new[2]) == 4096
    assert max(memory for _, _, memory in new[2]) < 4*1024*1024
    print('fingerprint_page_benchmark', {size: {'seconds': round(value[1], 4),
          'nonempty_pages': len(value[2]), 'max_string_bytes': max(x[1] for x in value[2]),
          'max_python_bytes': max(x[2] for x in value[2])} for size, value in measurements.items()})


@pytest.mark.parametrize('table,column', [('app_kv_store','updated_at'), ('app_jsonl_store','created_at')])
def test_fingerprint_oversized_metadata_fails_closed_without_returning_it(pg, monkeypatch, table, column):
    config = replace(_config(), database=urlsplit(pg.database_url).path.lstrip('/'))
    def connect(_config):
        conn = pg._conn()
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        return conn
    monkeypatch.setattr(repack, '_read_connection', connect)
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute(f"INSERT INTO {table}(name,payload,{column}) VALUES ('small-key','{{}}',%s)",
                    ('sensitive-metadata' * 1000,))
    with pytest.raises(repack.SafetyError, match='bounded metadata budget'):
        repack.fingerprints(config)


def _fake_client(tmp_path, monkeypatch, source):
    binary = tmp_path / 'pg_repack'
    binary.write_text('#!' + sys.executable + '\n' + source)
    binary.chmod(0o700)
    monkeypatch.setenv('PATH', str(tmp_path) + os.pathsep + os.environ['PATH'])


def test_client_warning_is_flagged_without_logging_secret_output(tmp_path, monkeypatch, capsys):
    _fake_client(tmp_path, monkeypatch, 'import os\nprint("WARNING: " + os.environ["PGPASSWORD"])\n')
    evidence = repack._run_client(_config())
    assert evidence['returncode'] == 0
    assert evidence['warning_or_skip_detected'] is True
    assert evidence['log_bytes'] > 0
    assert 'secret-env-only' not in json.dumps(evidence)
    assert 'secret-env-only' not in capsys.readouterr().out


def test_client_timeout_cancels_only_the_operator_process(tmp_path, monkeypatch):
    _fake_client(tmp_path, monkeypatch, 'import time\ntime.sleep(10)\n')
    evidence = repack._run_client(replace(_config(), timeout_seconds=0.03), lambda *_: None)
    assert evidence['timed_out'] is True
    assert evidence['returncode'] != 0
    assert evidence['elapsed_seconds'] < 2


def test_real_session_lease_blocks_duplicate_operator_and_retention_without_long_transaction(pg, monkeypatch):
    config = replace(_config(), database=urlsplit(pg.database_url).path.lstrip('/'))
    connections = []
    def connect(_config):
        conn = pg._conn()
        connections.append(conn)
        return conn
    monkeypatch.setattr(repack, '_connect', connect)
    with repack.maintenance_lease(config) as checkpoint:
        assert connections[0].autocommit
        assert connections[0].get_transaction_status() == 0
        checkpoint()
        with pytest.raises(repack.SafetyError, match='shared lease'):
            with repack.maintenance_lease(config):
                pytest.fail('Second maintenance operator must not enter')
        with pg._conn() as conn, conn.cursor() as cur:
            cur.execute('SELECT pg_try_advisory_xact_lock(%s)', (repack.MAINTENANCE_LOCK_ID,))
            assert cur.fetchone()[0] is False
    assert connections[0].closed
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute('SELECT pg_try_advisory_xact_lock(%s)', (repack.MAINTENANCE_LOCK_ID,))
        assert cur.fetchone()[0] is True


def test_active_report_is_observed_and_never_cancelled(pg, monkeypatch):
    config = replace(_config(), database=urlsplit(pg.database_url).path.lstrip('/'))
    monkeypatch.setattr(repack, '_connect', lambda config: pg._conn())
    report = pg._conn()
    report.autocommit = True
    try:
        with report.cursor() as cur:
            cur.execute('SELECT pg_advisory_lock(%s)', (repack.REPORT_EXECUTION_LOCK_ID,))
        with pytest.raises(repack.SafetyError, match='active report'):
            with repack.maintenance_lease(config):
                pytest.fail('Maintenance must defer to report execution')
        with report.cursor() as cur:
            cur.execute('SELECT 1')
            assert cur.fetchone()[0] == 1
            cur.execute('SELECT pg_advisory_unlock(%s)', (repack.REPORT_EXECUTION_LOCK_ID,))
            assert cur.fetchone()[0] is True
    finally:
        report.close()


def _compatibility_fixture(pg, monkeypatch):
    from services.full_storage_audit import audit_all, audit_json_compatibility
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO app_kv_store(name,payload) VALUES ('super_portfolio/state.json','{\"v\":NaN}')")
        cur.execute("INSERT INTO app_kv_store(name,payload) VALUES ('other.json','{}')")
    events = []
    original = audit_all(pg, emit=events.append)
    exceptions = [event for event in events if event['kind'] == 'row' and event['status'] == 'INVALID_JSON']
    supplement = audit_json_compatibility(pg, original, exceptions)
    def connect(_config):
        conn = pg._conn()
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        return conn
    monkeypatch.setattr(repack, '_read_connection', connect)
    config = replace(_config(), database=original['database'],
                     audit={**original, 'resource_id': 'dpg-restore-a', 'exception_rows': exceptions},
                     compatibility={**supplement, 'resource_id': 'dpg-restore-a'},
                     accept_preexisting_nonstandard=True)
    return config, repack.fingerprints(config)


def test_nonstandard_repack_evidence_requires_ack_and_keeps_original_incomplete(pg, monkeypatch):
    config, invariants = _compatibility_fixture(pg, monkeypatch)
    assert repack.verify_audit(config, invariants=invariants) == config.audit['coverage_sha256']
    assert config.audit['status'] == 'INCOMPLETE'
    with pytest.raises(repack.SafetyError, match='acknowledgement'):
        repack.verify_audit(replace(config, accept_preexisting_nonstandard=False), invariants=invariants)
    with pytest.raises(repack.SafetyError):
        repack.verify_audit(replace(config, compatibility={}), invariants=invariants)
    with pytest.raises(repack.SafetyError, match='row counts'):
        repack.verify_audit(config)


@pytest.mark.parametrize('field,value', [
    ('status', 'AUDITED'), ('resource_id', 'dpg-other-a'), ('database', 'other_database'),
    ('original_coverage_sha256', 'f' * 64), ('original_status', 'AUDITED'),
    ('matched_raw_sha256_rows', 0), ('unvisited_exception_rows', 1),
    ('constant_tokens', {'NaN': 99}), ('automatic_repack_approval', True),
    ('exception_sources', []),
])
def test_nonstandard_certificate_tampering_cannot_open_gate(pg, monkeypatch, field, value):
    config, invariants = _compatibility_fixture(pg, monkeypatch)
    bad = replace(config, compatibility={**config.compatibility, field: value})
    with pytest.raises(repack.SafetyError):
        repack.verify_audit(bad, invariants=invariants)


@pytest.mark.parametrize('change', ['wrong_hash', 'wrong_key', 'duplicate', 'unparseable', 'missing_original'])
def test_nonstandard_certificate_exact_exception_set_is_required(pg, monkeypatch, change):
    config, invariants = _compatibility_fixture(pg, monkeypatch)
    certificate = json.loads(json.dumps(config.compatibility))
    audit_evidence = json.loads(json.dumps(config.audit))
    if change == 'wrong_hash':
        certificate['exception_sources'][0]['wire_sha256'] = '0' * 64
    elif change == 'wrong_key':
        certificate['exception_sources'][0]['name'] = 'other.json'
    elif change == 'duplicate':
        certificate['exception_sources'] *= 2
    elif change == 'unparseable':
        certificate['exception_sources'][0]['application_json_valid'] = False
    elif change == 'missing_original':
        audit_evidence['exception_rows'] = []
    with pytest.raises(repack.SafetyError):
        repack.verify_audit(replace(config, audit=audit_evidence, compatibility=certificate), invariants=invariants)


@pytest.mark.parametrize('change', ['unparseable', 'new_row', 'missing_row', 'new_nan_value'])
def test_nonstandard_sources_are_revalidated_in_current_postgres(pg, monkeypatch, change):
    config, _ = _compatibility_fixture(pg, monkeypatch)
    with pg._conn() as conn, conn.cursor() as cur:
        if change == 'unparseable':
            cur.execute("UPDATE app_kv_store SET payload='{broken' WHERE name='super_portfolio/state.json'")
        elif change == 'new_nan_value':
            cur.execute("UPDATE app_kv_store SET payload='{\"v\":Infinity}' WHERE name='super_portfolio/state.json'")
        elif change == 'new_row':
            cur.execute("INSERT INTO app_kv_store(name,payload) VALUES ('new.json','{\"v\":NaN}')")
        else:
            cur.execute("DELETE FROM app_kv_store WHERE name='super_portfolio/state.json'")
    with pytest.raises(repack.SafetyError):
        repack.verify_audit(config, invariants=repack.fingerprints(config))


def test_compatibility_certificate_is_bound_into_preflight_manifest(pg, monkeypatch):
    config, invariants = _compatibility_fixture(pg, monkeypatch)
    monkeypatch.setattr(repack, '_client_version', lambda config: repack.CLIENT_VERSION)
    monkeypatch.setattr(repack, 'inspect_database', lambda config: _receipt()['before'])
    first = repack.preflight(config)
    assert first['plan']['audit_original_status'] == 'INCOMPLETE'
    assert first['plan']['compatibility_certificate_sha256'] == repack._hash(config.compatibility)
    changed = replace(config, compatibility={**config.compatibility, 'supplement_coverage_sha256': '1' * 64})
    assert repack.preflight(changed)['manifest'] != first['manifest']
    with pg._conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT payload FROM app_kv_store WHERE name='super_portfolio/state.json'")
        assert cur.fetchone()[0] == '{"v":NaN}'
