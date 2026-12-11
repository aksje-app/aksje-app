"""Real empty-database transfer, preservation and fail-closed operator gates."""

from dataclasses import replace
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
import shutil
import sys
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import psycopg2
from psycopg2 import sql
import pytest

from tools import logical_storage_transfer as transfer


def _env():
    return {
        'TRANSFER_SOURCE_DATABASE_URL': 'postgresql://source:secret-source@dpg-source-a.example/source_db',
        'TRANSFER_DESTINATION_DATABASE_URL': 'postgresql://destination:secret-destination@dpg-target-a.example/destination_db',
        'TRANSFER_SOURCE_RESOURCE_ID': 'dpg-source-a', 'TRANSFER_SOURCE_HOST': 'dpg-source-a.example',
        'TRANSFER_SOURCE_DATABASE': 'source_db', 'TRANSFER_DESTINATION_RESOURCE_ID': 'dpg-target-a',
        'TRANSFER_DESTINATION_HOST': 'dpg-target-a.example', 'TRANSFER_DESTINATION_DATABASE': 'destination_db',
        'TRANSFER_DISK_EVIDENCE': json.dumps({'resource_id': 'dpg-target-a',
            'observed_at': datetime.now(timezone.utc).isoformat(),
            'capacity_bytes': transfer.FIVE_GB, 'used_bytes': 100_000_000, 'free_bytes': 4_900_000_000})}


@pytest.mark.parametrize('change', [
    {'TRANSFER_ACTION': 'clean'},
    {'TRANSFER_DESTINATION_RESOURCE_ID': transfer.PRODUCTION_RESOURCE_ID},
    {'TRANSFER_DESTINATION_DATABASE': transfer.PRODUCTION_DATABASE},
    {'TRANSFER_DESTINATION_HOST': 'dpg-source-a.example'},
    {'TRANSFER_DESTINATION_DATABASE': 'source_db'},
    {'TRANSFER_SOURCE_DATABASE_URL': 'postgresql://x:secret@dpg-source-a.example/source_db?sslmode=disable'},
    {'TRANSFER_DESTINATION_DATABASE_URL': 'postgresql://x:secret@dpg-target-a.example/destination_db?host=elsewhere'},
    {'TRANSFER_DESTINATION_DATABASE_URL': 'postgresql://x:secret@dpg-target-a.example:6432/destination_db'},
    {'TRANSFER_SOURCE_DATABASE_URL': 'postgresql://x:secret@dpg-other-a.example/source_db'},
    {'TRANSFER_DESTINATION_DATABASE': 'host=elsewhere',
     'TRANSFER_DESTINATION_DATABASE_URL': 'postgresql://x:secret@dpg-target-a.example/host=elsewhere'},
])
def test_wrong_identity_production_or_redirect_is_rejected(change):
    with pytest.raises(transfer.SafetyError):
        transfer.Config.from_env({**_env(), **change})


@pytest.mark.parametrize('resource,host,database', [
    (transfer.PRODUCTION_RESOURCE_ID,transfer.PRODUCTION_RESOURCE_ID+'.example',transfer.PRODUCTION_DATABASE),
    ('dpg-source-a','dpg-source-a.example','other_db'),
    ('dpg-target-a','dpg-target-a.example','source_db'),
])
def test_fully_matching_urls_still_cannot_target_production_or_source(resource, host, database):
    env = {**_env(), 'TRANSFER_DESTINATION_RESOURCE_ID': resource,
           'TRANSFER_DESTINATION_HOST': host, 'TRANSFER_DESTINATION_DATABASE': database,
           'TRANSFER_DESTINATION_DATABASE_URL': f'postgresql://target:secret@{host}/{database}'}
    with pytest.raises(transfer.SafetyError, match='isolated'):
        transfer.Config.from_env(env)


def test_parser_pg18_and_minimal_credential_environment(monkeypatch):
    config = transfer.Config.from_env(_env())
    monkeypatch.setenv('PGHOSTADDR', 'wrong')
    monkeypatch.setenv('PGSERVICE', 'wrong')
    monkeypatch.setenv('UNRELATED_SECRET', 'unrelated')
    source = config.source.child_env(readonly=True)
    target = config.destination.child_env(readonly=False)
    assert config.source.pg_major == config.destination.pg_major == 18
    assert 'default_transaction_read_only=on' in source['PGOPTIONS']
    assert 'default_transaction_read_only=off' not in target['PGOPTIONS']
    assert source['PGPASSWORD'] == 'secret-source' and target['PGPASSWORD'] == 'secret-destination'
    assert not {'PGHOSTADDR', 'PGSERVICE', 'UNRELATED_SECRET', 'PGPASSFILE'} & set(source)
    assert 'secret-source' not in repr(config) and 'secret-destination' not in repr(config)
    commands = transfer.dump_command() + transfer.restore_command(config)
    assert all('secret-' not in item and 'postgresql://' not in item for item in commands)
    assert '--single-transaction' in commands and '--exit-on-error' in commands
    assert not any(item.startswith(('--schema=', '--table=', '--clean', '--create', '--disable-triggers')) for item in commands)
    assert {item for item in commands if item.startswith('--exclude-')} == {
        '--exclude-extension=' + name for name in transfer.EXCLUDED_EXTENSIONS}


def test_fresh_five_gb_disk_gate_accounts_for_target_wal_and_extra_margin():
    config = transfer.Config.from_env(_env())
    source_bytes = 2_469_877_439
    result = transfer.verify_disk(config, source_bytes, 640 * transfer.MIB)
    assert result['required_free_bytes_exclusive'] == source_bytes + 640 * transfer.MIB + 1024 * transfer.MIB
    for changed in ({'capacity_bytes': 15_000_000_000}, {'resource_id': 'dpg-other-a'},
                    {'free_bytes': result['required_free_bytes_exclusive']},
                    {'free_bytes': True},
                    {'observed_at': (datetime.now(timezone.utc)-timedelta(minutes=6)).isoformat()}):
        with pytest.raises(transfer.SafetyError):
            transfer.verify_disk(replace(config, disk={**config.disk, **changed}), source_bytes, 640 * transfer.MIB)


@pytest.fixture
def databases(monkeypatch):
    """Actual separate public schemas. No app schema initialization or export."""
    url = os.environ.get('TEST_POSTGRES_URL')
    if not url:
        pytest.skip('TEST_POSTGRES_URL is required for the dedicated PostgreSQL gate')
    assert shutil.which('pg_dump') and shutil.which('pg_restore'), 'PostgreSQL clients are required for the real transfer gate'
    parsed = urlsplit(url)
    assert parsed.hostname in ('127.0.0.1','localhost','::1'), 'Transfer integration tests require loopback PostgreSQL'
    assert 'test' in parsed.path.lower() and parsed.path.lstrip('/') != transfer.PRODUCTION_DATABASE, 'Explicit test database required'
    assert not parsed.query and not parsed.fragment, 'Test URL must not contain libpq redirects or options'
    master = _test_connection({'host':parsed.hostname,'port':parsed.port or 5432,
        'dbname':unquote(parsed.path.lstrip('/')),'user':unquote(parsed.username or ''),
        'password':unquote(parsed.password or ''),'sslmode':'disable','connect_timeout':10})
    master.autocommit = True
    names = ['transfer_source_' + uuid4().hex[:12], 'transfer_target_' + uuid4().hex[:12]]
    try:
        with master.cursor() as cur:
            cur.execute("SELECT current_setting('server_version_num')::int,current_user")
            version, user = cur.fetchone()
            for name in names:
                cur.execute(sql.SQL('CREATE DATABASE {} TEMPLATE template0').format(sql.Identifier(name)))
        endpoints = []
        for side, name in zip(('source', 'target'), names):
            connection = {'host': parsed.hostname or '127.0.0.1', 'port': parsed.port or 5432,
                          'dbname': name, 'user': user, 'password': parsed.password or '',
                          'sslmode': 'disable', 'connect_timeout': 10,
                          'application_name': 'phase2-logical-transfer',
                          'options': '-c search_path=public,pg_catalog -c lock_timeout=5s'}
            endpoints.append(transfer.Endpoint('dpg-' + side + '-a', 'dpg-' + side + '-a.example',
                                               name, version // 10000, 180, connection))
            # Render public is owned by its application role, not the default
            # pg_database_owner pseudo-role. Exercise this real dump edge.
            with closing(_test_connection(connection)) as conn, conn, conn.cursor() as cur:
                cur.execute('ALTER SCHEMA public OWNER TO CURRENT_USER')
        source, target = endpoints
        with closing(_test_connection(source.connection)) as conn, conn, conn.cursor() as cur:
            cur.execute('CREATE TABLE app_kv_store(name text PRIMARY KEY,payload text NOT NULL,updated_at text NOT NULL)')
            cur.execute('CREATE TABLE app_jsonl_store(id SERIAL PRIMARY KEY,name text NOT NULL,payload text NOT NULL,created_at text NOT NULL)')
            cur.execute('CREATE INDEX idx_app_jsonl_store_name_id ON app_jsonl_store(name,id)')
            cur.execute("COMMENT ON COLUMN app_kv_store.payload IS 'Preserve this complete application comment'")
            cur.execute("ALTER TABLE app_kv_store SET(autovacuum_vacuum_scale_factor=.02,autovacuum_vacuum_threshold=200)")
            for table in transfer.SMALL_TABLES:
                cur.execute(sql.SQL('CREATE TABLE {}(id integer PRIMARY KEY,value text,amount real,active boolean)').format(sql.Identifier(table)))
                cur.execute(sql.SQL('INSERT INTO {} VALUES (7,%s,1.25,true),(23,NULL,NULL,false)').format(sql.Identifier(table)), ('historikk æøå',))
            cur.execute('INSERT INTO app_kv_store VALUES (%s,%s,%s)',
                        ('state.json','{"value":NaN,"historikk":"æøå"}','original-offset-text+03:00'))
            cur.execute('INSERT INTO app_jsonl_store VALUES (19,%s,%s,%s),(5,%s,%s,%s)',
                        ('events.jsonl','{"event":1}','unmodified-created-at',
                         'events.jsonl','{"event":2}','another-offset-text-04:00'))
            cur.execute("SELECT setval('app_jsonl_store_id_seq',962674,true)")
        config = replace(transfer.Config.from_env(_env()), source=source, destination=target, timeout_seconds=180)
        yield config
    finally:
        # The test-created databases are disposable. The operator itself has no
        # DROP/TRUNCATE/cleanup functionality, even after a rejected restore.
        with master.cursor() as cur:
            for name in names:
                cur.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
        master.close()


def _query(endpoint, query, args=()):
    with closing(_test_connection(endpoint.connection)) as conn, conn, conn.cursor() as cur:
        cur.execute(query, args)
        return cur.fetchall() if cur.description else None


def _test_connection(connection):
    with transfer._libpq_environment():
        return psycopg2.connect(**connection)


def _approved(config):
    before = transfer.run(config, lambda *_: None)
    assert before['status'] == 'PREFLIGHT_ONLY' and before['restore_ready']
    return replace(config, action='restore', approval=before['manifest']), before


@pytest.mark.parametrize('is_called', [True, False])
def test_real_stream_roundtrip_preserves_nan_ids_timestamps_schema_and_sequence(databases, is_called):
    _query(databases.source,"SELECT setval('app_jsonl_store_id_seq',962674,%s)",(is_called,))
    config, before = _approved(databases)
    # A new observation time must not change the reviewed content manifest.
    config = replace(config, disk={**config.disk, 'observed_at': datetime.now(timezone.utc).isoformat()})
    after = transfer.run(config, lambda *_: None)
    assert after['status'] == 'LOGICAL_RESTORE_VERIFIED'
    assert after['execution']['exit_codes'] == [0, 0]
    assert all(after['comparisons'].values())
    assert after['fingerprints'] == before['plan']['fingerprints']
    assert after['fingerprints']['sequence_value'] == {'last_value': 962674, 'is_called': is_called}
    assert _query(config.destination, 'SELECT payload,updated_at FROM app_kv_store') == [
        ('{"value":NaN,"historikk":"æøå"}', 'original-offset-text+03:00')]
    assert _query(config.destination, 'SELECT id,created_at FROM app_jsonl_store ORDER BY id') == [
        (5,'another-offset-text-04:00'), (19,'unmodified-created-at')]
    assert transfer.catalog(config.source)['schema_catalog_sha256'] == transfer.catalog(config.destination)['schema_catalog_sha256']
    assert _query(config.source,'SELECT last_value,is_called FROM app_jsonl_store_id_seq') == [(962674,is_called)]


def test_missing_or_changed_reviewed_approval_never_reaches_restore(databases, monkeypatch):
    config, _ = _approved(databases)
    monkeypatch.setattr(transfer, '_stream', lambda *_: pytest.fail('Restore reached without exact review'))
    with pytest.raises(transfer.SafetyError, match='reviewed preflight manifest'):
        transfer.run(replace(config, approval='0' * 64), lambda *_: None)
    _query(config.source,"UPDATE app_kv_store SET updated_at='changed'")
    with pytest.raises(transfer.SafetyError, match='reviewed preflight manifest'):
        transfer.run(config, lambda *_: None)
    assert transfer.catalog(config.destination, empty=True)['counts']['tables'] == 0


@pytest.mark.parametrize('location', ['source', 'destination'])
def test_unknown_source_object_or_nonempty_target_fails_before_copy(databases, location):
    endpoint = getattr(databases, location)
    _query(endpoint, 'CREATE TABLE unexpected(value text)')
    with pytest.raises(transfer.SafetyError):
        transfer.preflight(databases)


def test_mismatched_actual_database_and_target_settings_are_not_assumed(databases):
    wrong = replace(databases.source, database='different_database')
    with pytest.raises(transfer.SafetyError, match='Connected database'):
        transfer.catalog(wrong)
    _query(databases.destination, sql.SQL("ALTER DATABASE {} SET timezone='Europe/Oslo'").format(sql.Identifier(databases.destination.database)))
    result = transfer.preflight(databases)
    assert result['status'] == 'PREFLIGHT_BLOCKED'
    assert not result['compatibility']['mapped_security_equal']
    assert any('TimeZone=Europe/Oslo' in row[1] for row in result['plan']['destination_empty']['security']['database_role_settings'])
    with pytest.raises(transfer.SafetyError, match='reviewed preflight manifest'):
        transfer.run(replace(databases, action='restore', approval=result['manifest']), lambda *_: None)


def test_catalog_is_readonly_and_ambient_libpq_cannot_redirect_it(databases,monkeypatch):
    monkeypatch.setenv('PGHOSTADDR','192.0.2.123')
    monkeypatch.setenv('PGSERVICE','nonexistent-service')
    monkeypatch.setenv('PGTZ','Europe/Oslo')
    assert transfer.catalog(databases.source)['counts']['tables'] == 12
    assert os.environ['PGHOSTADDR'] == '192.0.2.123'
    with closing(transfer._read(databases.source)) as conn, conn.cursor() as cur:
        with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
            cur.execute("INSERT INTO app_kv_store VALUES ('forbidden','{}','now')")


def test_incomplete_copy_or_postcopy_source_drift_rejects_target(databases, monkeypatch):
    config, _ = _approved(databases)
    real = transfer._stream
    def corrupt_after_copy(current, deadline, checkpoint):
        result = real(current, deadline, checkpoint)
        _query(current.destination, 'DELETE FROM app_jsonl_store WHERE id=19')
        _query(current.source,"UPDATE paper_trades SET value='source changed' WHERE id=7")
        return result
    monkeypatch.setattr(transfer, '_stream', corrupt_after_copy)
    result = transfer.run(config, lambda *_: None)
    assert result['status'] == 'TARGET_REJECTED' and not result['complete']
    assert not result['comparisons']['source_raw_unchanged']
    assert not result['comparisons']['destination_all_rows_and_sequence_equal']


def test_transactional_failure_rolls_back_and_never_logs_sql_or_payload(databases, monkeypatch, capsys):
    config, _ = _approved(databases)
    real_command = transfer.restore_command
    def command(current):
        # The real pg_restore cannot make a second connection as a missing role;
        # no partial target is accepted and diagnostics remain withheld.
        return real_command(current) + ['--role=missing_transfer_test_role']
    monkeypatch.setattr(transfer, 'restore_command', command)
    result = transfer.run(config)
    assert result['status'] == 'TARGET_REJECTED'
    assert not result['execution']['clean']
    assert transfer.catalog(config.destination, empty=True)['counts']['tables'] == 0
    output = capsys.readouterr().out
    assert 'missing_transfer_test_role' not in output
    assert 'historikk æøå' not in output
    assert 'secret-source' not in output


def test_truncated_real_copy_stream_rolls_back_schema_rows_and_sequence(databases, monkeypatch):
    config, _ = _approved(databases)
    original = transfer.dump_command
    truncator = """import subprocess,sys
p=subprocess.Popen(sys.argv[1:],stdout=subprocess.PIPE)
tail=b''
while True:
 chunk=p.stdout.read(65536)
 if not chunk: break
 part=tail+chunk
 if len(part)>256: sys.stdout.buffer.write(part[:-256]);tail=part[-256:]
 else: tail=part
sys.stdout.buffer.flush()
sys.exit(p.wait())
"""
    def command(*,schema=False):
        actual = original(schema=schema)
        return actual if schema else [sys.executable,'-c',truncator,*actual]
    monkeypatch.setattr(transfer,'dump_command',command)
    result = transfer.run(config,lambda *_: None)
    assert result['status'] == 'TARGET_REJECTED'
    assert result['execution']['exit_codes'][1] != 0
    assert transfer.catalog(config.destination,empty=True)['counts'] == {
        'tables':0,'columns':0,'indexes':0,'constraints':0,'sequences':0}
    assert _query(config.source,'SELECT last_value,is_called FROM app_jsonl_store_id_seq') == [(962674,True)]


def test_child_warning_and_timeout_cannot_be_success(monkeypatch):
    endpoint = transfer.Config.from_env(_env()).source
    monkeypatch.setattr(transfer.Endpoint,'child_env',lambda self,readonly: {'PATH':os.environ['PATH']})
    with pytest.raises(transfer.SafetyError, match='diagnostics'):
        transfer._capture([sys.executable,'-c',"import sys;sys.stderr.write('private COPY payload');print('ok')"],endpoint,__import__('time').monotonic()+5)
    with pytest.raises(transfer.SafetyError):
        transfer._capture([sys.executable,'-c','import time;time.sleep(10)'],endpoint,__import__('time').monotonic()+.1)
