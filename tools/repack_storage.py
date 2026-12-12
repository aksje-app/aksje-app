"""Explicit, guarded pg_repack operator for the two application storage tables.

Runs separately from the app. No VACUUM FULL, arbitrary SQL, backend killing,
data deletion, database switching, or credential-bearing subprocess arguments.
The default action only prepares read-only evidence. See docs/storage_repack.md.
"""

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
import resource
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, unquote, urlsplit

import psycopg2


TABLES = ('app_kv_store', 'app_jsonl_store')
CLIENT_VERSION = '1.5.3'
GIB = 1024 ** 3
# Only identity, SHA-256 and timestamps cross the wire. Bound both row count
# and variable metadata; an unexpected oversized identity fails closed.
FINGERPRINT_PAGE_ROWS = 4096
FINGERPRINT_METADATA_BYTES = 2048
# Shared with diagnostic_retention and its maintenance callers. Observe the
# report lock from execution_coordination; never acquire or cancel that lock.
MAINTENANCE_LOCK_ID = 1245524311
REPORT_EXECUTION_LOCK_ID = 1871502
COMPATIBILITY_STATUS = 'WHOLE_DATASET_AUDITED_WITH_PREEXISTING_NONSTANDARD_JSON'


class SafetyError(ValueError):
    """Only fixed, payload-free messages are safe to report from this exception."""


def emit(kind, evidence):
    print(json.dumps({'repack': kind, 'evidence': evidence}, sort_keys=True,
                     separators=(',', ':'), default=str), flush=True)


def _hash(value):
    return sha256(json.dumps(value, ensure_ascii=True, sort_keys=True,
                             separators=(',', ':')).encode()).hexdigest()


def _timestamp(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        raise SafetyError('Evidence timestamp is invalid') from None
    if stamp.tzinfo is None:
        raise SafetyError('Evidence timestamp must include a timezone')
    return stamp


def _fresh(stamp, max_age, now):
    age = (now - _timestamp(stamp)).total_seconds()
    if not 0 <= age <= max_age:
        raise SafetyError('Evidence timestamp is stale or in the future')
    return age


def _json_env(env, name):
    try:
        result = json.loads(env.get(name, '{}'))
    except (ValueError, TypeError):
        raise SafetyError('Operator evidence is not valid JSON') from None
    if not isinstance(result, dict):
        raise SafetyError('Operator evidence must be a JSON object')
    return result


@dataclass(frozen=True)
class Config:
    target: str
    resource_id: str
    production_resource_id: str
    host: str
    database: str
    table: str
    action: str = 'preflight'
    pg_major: int = 18
    wal_reserve_bytes: int = GIB
    disk_max_age_seconds: int = 300
    timeout_seconds: int = 3600
    approval: str = ''
    disk: dict = field(default_factory=dict)
    audit: dict = field(default_factory=dict)
    compatibility: dict = field(default_factory=dict)
    accept_preexisting_nonstandard: bool = False
    connection: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_env(cls, env):
        target = env.get('REPACK_TARGET', '')
        resource_id = env.get('REPACK_RESOURCE_ID', '')
        production_id = env.get('REPACK_PRODUCTION_RESOURCE_ID', '')
        expected_host = env.get('REPACK_EXPECTED_HOST', '')
        expected_database = env.get('REPACK_EXPECTED_DATABASE', '')
        table = env.get('REPACK_TABLE', '')
        action = env.get('REPACK_ACTION', 'preflight')
        if target not in ('isolated-restore', 'production'):
            raise SafetyError('Choose an explicit isolated-restore or production target')
        if not resource_id.startswith('dpg-') or not production_id.startswith('dpg-'):
            raise SafetyError('Both target and production database resource IDs are required')
        if (target == 'production') != (resource_id == production_id):
            raise SafetyError('Target classification conflicts with the production resource ID')
        if table not in TABLES or action not in ('preflight', 'setup-extension', 'apply'):
            raise SafetyError('Table or action is outside the explicit operator allowlist')
        try:
            url = urlsplit(env.get('DATABASE_URL', ''))
            port = url.port or 5432
            query = parse_qs(url.query, keep_blank_values=True)
        except ValueError:
            raise SafetyError('Database URL is invalid') from None
        if (url.scheme not in ('postgres', 'postgresql') or not expected_host or not expected_database
                or url.hostname != expected_host or unquote(url.path.lstrip('/')) != expected_database
                or port != 5432 or not url.username or url.password is None or url.fragment):
            raise SafetyError('Database URL differs from the explicit direct target')
        # Render's resource ID is the leading label of both its direct internal
        # and external hostnames. This also excludes an independently named pool.
        if expected_host.split('.')[0] != resource_id:
            raise SafetyError('Direct database hostname does not match the resource ID')
        if set(query) - {'sslmode', 'connect_timeout'} or any(len(values) != 1 for values in query.values()):
            raise SafetyError('Unsupported connection URL options')
        sslmode = query.get('sslmode', ['require'])[0]
        if sslmode not in ('require', 'verify-ca', 'verify-full'):
            raise SafetyError('This operator requires a direct TLS connection')
        connection = {'host': expected_host, 'port': port, 'dbname': expected_database,
                      'user': unquote(url.username), 'password': unquote(url.password),
                      'sslmode': sslmode, 'connect_timeout': 10,
                      'application_name': 'phase2-storage-repack',
                      'options': '-c search_path=public,pg_catalog'}
        try:
            config = cls(target=target, resource_id=resource_id, production_resource_id=production_id,
                         host=expected_host, database=expected_database, table=table, action=action,
                         pg_major=int(env.get('REPACK_EXPECTED_PG_MAJOR', '18')),
                         wal_reserve_bytes=int(env.get('REPACK_WAL_RESERVE_BYTES', str(GIB))),
                         disk_max_age_seconds=int(env.get('REPACK_DISK_MAX_AGE_SECONDS', '300')),
                         timeout_seconds=int(env.get('REPACK_TIMEOUT_SECONDS', '3600')),
                         approval=env.get('REPACK_APPROVAL_SHA256', ''),
                         disk=_json_env(env, 'REPACK_DISK_EVIDENCE'),
                         audit=_json_env(env, 'REPACK_AUDIT_EVIDENCE'),
                         compatibility=_json_env(env, 'REPACK_COMPATIBILITY_EVIDENCE'),
                         accept_preexisting_nonstandard=env.get('REPACK_ACCEPT_PREEXISTING_NONSTANDARD_JSON') == 'true',
                         connection=connection)
        except ValueError as exc:
            if isinstance(exc, SafetyError):
                raise
            raise SafetyError('Operator resource budgets must be integers') from None
        if not (16 <= config.pg_major <= 18 and config.wal_reserve_bytes >= 512 * 1024**2
                and 1 <= config.disk_max_age_seconds <= 600 and 1 <= config.timeout_seconds <= 7200):
            raise SafetyError('Operator resource budgets are outside allowed bounds')
        return config

    def child_env(self):
        # Do not inherit ambient PGHOSTADDR/PGSERVICE/PGOPTIONS or unrelated
        # service credentials. Password is in the child environment, never argv.
        env = {'PATH': os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin'), 'LANG': 'C.UTF-8'}
        env.update(PGHOST=self.host, PGPORT='5432', PGDATABASE=self.database,
                   PGUSER=self.connection['user'], PGPASSWORD=self.connection['password'],
                   PGSSLMODE=self.connection['sslmode'], PGCONNECT_TIMEOUT='10',
                   PGAPPNAME='phase2-storage-repack-client',
                   PGOPTIONS='-c search_path=public,pg_catalog -c lock_timeout=5s')
        return env


def verify_disk(config, table_bytes, max_wal_size, *, now=None):
    evidence = config.disk
    now = now or datetime.now(timezone.utc)
    if evidence.get('resource_id') != config.resource_id:
        raise SafetyError('Disk evidence belongs to a different resource')
    age = _fresh(evidence.get('observed_at'), config.disk_max_age_seconds, now)
    values = [evidence.get(key) for key in ('free_bytes', 'used_bytes', 'capacity_bytes')]
    if any(type(value) is not int for value in values):
        raise SafetyError('Disk evidence byte values must be integers')
    free, used, capacity = values
    if not (0 <= used < capacity and 0 <= free <= capacity - used):
        raise SafetyError('Disk evidence byte values are inconsistent')
    if config.wal_reserve_bytes < max_wal_size:
        raise SafetyError('WAL reserve is smaller than the server max_wal_size setting')
    required = 2 * table_bytes + config.wal_reserve_bytes
    if free <= required:
        raise SafetyError('Insufficient observed free disk for two copies plus WAL reserve')
    return {'resource_id': config.resource_id, 'observed_at': evidence['observed_at'],
            'observation_age_seconds': round(age, 3), 'free_bytes': free,
            'used_bytes': used, 'capacity_bytes': capacity, 'required_free_bytes_exclusive': required,
            'wal_reserve_bytes': config.wal_reserve_bytes,
            'source': 'operator-supplied Render disk metrics; not pg_database_size'}


def _exception_identity(row):
    if (not isinstance(row, dict) or row.get('table') not in TABLES or not isinstance(row.get('name'), str)
            or (row['table'] == 'app_kv_store' and row.get('id') is not None)
            or (row['table'] == 'app_jsonl_store' and type(row.get('id')) is not int)
            or type(row.get('wire_bytes')) is not int or not 0 <= row['wire_bytes'] <= 128 * 1024**2
            or not re.fullmatch('[0-9a-f]{64}', str(row.get('wire_sha256', '')))):
        raise SafetyError('Compatibility exception source identity or raw checksum is invalid')
    return row['table'], row['name'], row.get('id')


def _verify_compatibility_metadata(config, now):
    original, certificate = config.audit, config.compatibility
    if not config.accept_preexisting_nonstandard:
        raise SafetyError('Pre-existing nonstandard JSON requires explicit separate acknowledgement')
    fields = ('rows', 'expected_rows', 'hashed_rows', 'valid_json_rows', 'unvisited_rows')
    counts = original.get('classifications', {})
    if (any(type(original.get(field)) is not int or original[field] < 0 for field in fields)
            or not (original['rows'] == original['expected_rows'] == original['hashed_rows'])
            or original['unvisited_rows'] != 0 or not isinstance(counts, dict)
            or set(counts) - {'VALID_JSON', 'VALID_JSON_ARRAY', 'INVALID_JSON'}
            or any(type(value) is not int or value < 0 for value in counts.values())
            or sum(counts.values()) != original['rows']
            or counts.get('VALID_JSON', 0) + counts.get('VALID_JSON_ARRAY', 0) != original['valid_json_rows']
            or counts.get('INVALID_JSON', 0) <= 0):
        raise SafetyError('Original nonstandard-JSON audit lacks complete raw coverage or has other failures')
    expected = counts['INVALID_JSON']
    if (certificate.get('status') != COMPATIBILITY_STATUS
            or certificate.get('resource_id') != config.resource_id
            or certificate.get('database') != config.database
            or certificate.get('original_status') != 'INCOMPLETE'
            or certificate.get('original_coverage_sha256') != original['coverage_sha256']
            or certificate.get('original_rows') != original['rows']
            or certificate.get('original_standard_valid_rows') != original['valid_json_rows']
            or certificate.get('automatic_repack_approval') is not False
            or certificate.get('exception_classifications') != {'PREEXISTING_NONSTANDARD_JSON_CONSTANTS': expected}
            or certificate.get('whole_dataset_application_json_valid_rows') != original['rows']
            or not re.fullmatch('[0-9a-f]{64}', str(certificate.get('supplement_coverage_sha256', '')))):
        raise SafetyError('Compatibility certificate is not bound to the original full audit and target')
    for key, value in (('expected_exception_rows', expected), ('rows', expected),
                       ('matched_raw_sha256_rows', expected), ('application_json_valid_rows', expected),
                       ('json_standard_valid_rows', 0), ('unvisited_exception_rows', 0)):
        if type(certificate.get(key)) is not int or certificate[key] != value:
            raise SafetyError('Compatibility certificate exception coverage is incomplete')
    if _timestamp(certificate.get('original_snapshot_at')) != _timestamp(original['snapshot_at']):
        raise SafetyError('Compatibility certificate refers to another original snapshot')
    _fresh(certificate.get('snapshot_at'), 86400, now)
    if _timestamp(certificate['snapshot_at']) < _timestamp(original['snapshot_at']):
        raise SafetyError('Compatibility supplement predates the original audit')
    originals, sources = original.get('exception_rows'), certificate.get('exception_sources')
    if not isinstance(originals, list) or not isinstance(sources, list) or len(originals) != expected or len(sources) != expected:
        raise SafetyError('Both original and certified exception lists must be exact and complete')
    source_by_id, original_by_id = {}, {}
    for row in originals:
        identity = _exception_identity(row)
        if identity in original_by_id or row.get('status') != 'INVALID_JSON' or row.get('json_valid') is not False:
            raise SafetyError('Original exception set is duplicated or not an invalid-JSON row set')
        original_by_id[identity] = row
    totals = {}
    for row in sources:
        identity = _exception_identity(row)
        prior = original_by_id.get(identity)
        if (identity in source_by_id or prior is None
                or row.get('status') != 'PREEXISTING_NONSTANDARD_JSON_CONSTANTS'
                or row.get('raw_matches_original') is not True
                or row.get('json_standard_valid') is not False or row.get('application_json_valid') is not True
                or row.get('raw_object_member_paths_complete') is not True
                or not (row['wire_sha256'] == row.get('original_wire_sha256') == prior['wire_sha256'])
                or not (row['wire_bytes'] == row.get('original_wire_bytes') == prior['wire_bytes'])):
            raise SafetyError('Certified source differs from an original exception or failed its compatibility check')
        tokens = row.get('constant_tokens')
        if (not isinstance(tokens, dict) or not tokens or set(tokens) - {'NaN', 'Infinity', '-Infinity'}
                or any(type(value) is not int or value <= 0 for value in tokens.values())
                or row.get('constant_nodes') != tokens):
            raise SafetyError('Compatibility source constants are missing, unexpected or incompletely classified')
        for key, value in tokens.items():
            totals[key] = totals.get(key, 0) + value
        source_by_id[identity] = row
    if certificate.get('constant_tokens') != totals or certificate.get('constant_nodes') != totals:
        raise SafetyError('Compatibility certificate constant totals disagree with its exact source set')
    table_counts = original.get('tables', {})
    if (not isinstance(table_counts, dict) or set(table_counts) != set(TABLES)
            or any(not isinstance(table_counts[table], dict)
                   or type(table_counts[table].get('expected_rows')) is not int
                   or table_counts[table]['expected_rows'] != table_counts[table].get('rows') for table in TABLES)
            or sum(table_counts[table]['expected_rows'] for table in TABLES) != original['rows']):
        raise SafetyError('Original per-table complete row counts are required for compatibility')
    return list(source_by_id.values())


def revalidate_compatibility_sources(config, sources):
    """Read-only raw SHA check; no JSONB cast or NaN conversion is performed."""
    with closing(_read_connection(config)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='30s'")
        cur.execute("SELECT current_database(), current_setting('server_encoding')")
        if cur.fetchone() != (config.database, 'UTF8'):
            raise SafetyError('Compatibility source verification reached a different database or encoding')
        for source in sources:
            table, name, row_id = _exception_identity(source)
            where = 'name=%s' if table == 'app_kv_store' else 'name=%s AND id=%s'
            args = (source['wire_bytes'], name) if row_id is None else (source['wire_bytes'], name, row_id)
            cur.execute("SELECT octet_length(payload),CASE WHEN octet_length(payload)=%s "
                        "THEN encode(sha256(convert_to(payload,'UTF8')),'hex') END FROM "
                        + table + ' WHERE ' + where, args)
            row = cur.fetchone()
            if row != (source['wire_bytes'], source['wire_sha256']):
                raise SafetyError('A certified nonstandard-JSON source is missing or has changed')


def verify_audit(config, *, now=None, invariants=None):
    evidence = config.audit
    if (evidence.get('status') not in ('AUDITED', 'INCOMPLETE') or evidence.get('database') != config.database
            or evidence.get('resource_id') != config.resource_id
            or not re.fullmatch('[0-9a-f]{64}', str(evidence.get('coverage_sha256', '')))):
        raise SafetyError('A completed audit for this exact database resource is required')
    now = now or datetime.now(timezone.utc)
    _fresh(evidence.get('snapshot_at'), 86400, now)
    if evidence['status'] == 'INCOMPLETE':
        sources = _verify_compatibility_metadata(config, now)
        if (not isinstance(invariants, dict) or set(invariants) != set(TABLES)
                or any(invariants[table].get('rows') != evidence['tables'][table]['expected_rows'] for table in TABLES)):
            raise SafetyError('Current table row counts differ from the original compatibility audit')
        revalidate_compatibility_sources(config, sources)
    return evidence['coverage_sha256']


def _connect(config):
    return psycopg2.connect(**config.connection)


def _read_connection(config):
    conn = _connect(config)
    conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
    return conn


@contextmanager
def maintenance_lease(config):
    """One dedicated autocommit session; no transaction spans the repack."""
    with closing(_connect(config)) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout='5s'")
            cur.execute('SELECT current_database()')
            if cur.fetchone()[0] != config.database:
                raise SafetyError('Maintenance lease connected to a different database')
            cur.execute('SELECT pg_try_advisory_lock(%s)', (MAINTENANCE_LOCK_ID,))
            if not cur.fetchone()[0]:
                raise SafetyError('Another maintenance or repack operator holds the shared lease')

        def checkpoint():
            with conn.cursor() as cur:
                cur.execute('''SELECT EXISTS (
                    SELECT FROM pg_locks WHERE locktype='advisory' AND classid=0 AND objid=%s
                    AND objsubid=1 AND granted AND pid=pg_backend_pid()
                    AND database=(SELECT oid FROM pg_database WHERE datname=current_database()))''',
                            (MAINTENANCE_LOCK_ID,))
                if not cur.fetchone()[0]:
                    raise SafetyError('Maintenance lease was lost')
                cur.execute('''SELECT EXISTS (
                    SELECT FROM pg_locks WHERE locktype='advisory' AND classid=0 AND objid=%s
                    AND objsubid=1 AND granted
                    AND database=(SELECT oid FROM pg_database WHERE datname=current_database()))''',
                            (REPORT_EXECUTION_LOCK_ID,))
                if cur.fetchone()[0]:
                    raise SafetyError('An active report holds the execution lock; maintenance is deferred')
        checkpoint()
        yield checkpoint
        # closing(conn) releases the session lease on success and all failures.


def inspect_database(config):
    with closing(_read_connection(config)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='30s'")
        cur.execute("SELECT current_database(), current_setting('server_version_num')::int, "
                    "pg_database_size(current_database()), pg_current_wal_lsn()::text, "
                    "pg_size_bytes(current_setting('max_wal_size')), transaction_timestamp()")
        database, version, database_bytes, wal_lsn, max_wal_size, timestamp = cur.fetchone()
        if database != config.database or version // 10000 != config.pg_major:
            raise SafetyError('Connected server database or PostgreSQL major differs from target')
        cur.execute("SELECT default_version, installed_version FROM pg_available_extensions WHERE name='pg_repack'")
        extension = cur.fetchone()
        if extension is None or extension[0] != CLIENT_VERSION or extension[1] not in (None, CLIENT_VERSION):
            raise SafetyError('Available or installed pg_repack version does not match the pinned client')
        relations = {}
        for table in TABLES:
            cur.execute('''SELECT c.oid, n.nspname, c.relkind, c.relpersistence,
                       pg_relation_filenode(c.oid), pg_relation_size(c.oid), pg_table_size(c.oid),
                       pg_indexes_size(c.oid), pg_total_relation_size(c.oid),
                       pg_has_role(c.relowner, 'USAGE'),
                       EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid=c.oid AND i.indisprimary AND i.indisvalid),
                       (SELECT count(*) FROM pg_index i WHERE i.indrelid=c.oid AND NOT i.indisvalid),
                       (SELECT count(*) FROM pg_trigger t WHERE t.tgrelid=c.oid AND t.tgname='repack_trigger')
                FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.oid=to_regclass(%s)''', (table,))
            row = cur.fetchone()
            if row is None or row[1:4] != ('public', 'r', 'p'):
                raise SafetyError('Expected public permanent storage table is absent')
            relations[table] = dict(zip(('oid', 'schema', 'kind', 'persistence', 'relfilenode', 'heap_bytes',
                                        'table_toast_bytes', 'index_bytes', 'total_bytes', 'owner_role',
                                        'valid_primary_key', 'invalid_indexes', 'repack_triggers'), row))
        target = relations[config.table]
        if not target['owner_role'] or not target['valid_primary_key'] or target['invalid_indexes'] or target['repack_triggers']:
            raise SafetyError('Table ownership, primary key, index or leftover repack preflight failed')
        cur.execute("SELECT wal_records, wal_fpi, wal_bytes::text, stats_reset FROM pg_stat_wal")
        wal = dict(zip(('records', 'full_page_images', 'bytes', 'stats_reset'), cur.fetchone()))
        cur.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
                    "AND pid<>pg_backend_pid() AND state IS DISTINCT FROM 'idle'")
        active = cur.fetchone()[0]
        cur.execute("SELECT COALESCE(sum(pg_wal_lsn_diff(pg_current_wal_lsn(),restart_lsn)),0)::text "
                    "FROM pg_replication_slots WHERE restart_lsn IS NOT NULL")
        retained = cur.fetchone()[0]
        return {'database': database, 'server_version_num': version, 'database_bytes': database_bytes,
                'wal_lsn': wal_lsn, 'max_wal_size': max_wal_size, 'measured_at': str(timestamp),
                'extension': {'available': extension[0], 'installed': extension[1]}, 'relations': relations,
                'wal': wal, 'replication_slot_retained_wal_sum_bytes': retained, 'nonidle_other_backends': active}


def fingerprints(config):
    """Hash every raw row including identity and metadata, never print payloads.

    PostgreSQL computes each SHA-256 on the native UTF-8 string, avoiding a
    client allocation of the seven large legacy values. Server work is still
    one potentially large text value at a time. All pages share one snapshot.
    At most 4096 rows cross the wire per page, each with <=2048 UTF-8 bytes
    of variable metadata, a 64-byte hash and two integers. This caps variable
    strings at 8 MiB/page, independently of payload size. Oversized metadata
    aborts rather than truncating/skipping any part of an invariant.
    """
    result = {}
    started = time.monotonic()
    with closing(_read_connection(config)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='120s'")
        cur.execute("SET LOCAL idle_in_transaction_session_timeout='60s'")
        cur.execute("SELECT current_database(), current_setting('server_encoding')")
        if cur.fetchone() != (config.database, 'UTF8'):
            raise SafetyError('Fingerprint database identity or encoding differs')
        for table in TABLES:
            digest, rows, total = sha256(), 0, 0
            after = None
            while True:
                if time.monotonic() - started > min(config.timeout_seconds, 1800):
                    raise SafetyError('Full fingerprint time budget exceeded')
                if table == 'app_kv_store':
                    where = '' if after is None else ' WHERE name>%s'
                    args = () if after is None else (after[0],)
                    cur.execute('SELECT CASE WHEN octet_length(name)+octet_length(updated_at)<=%s '
                                'THEN name ELSE NULL END,NULL::bigint,octet_length(payload),'
                                "encode(sha256(convert_to(payload,'UTF8')),'hex'),"
                                'CASE WHEN octet_length(name)+octet_length(updated_at)<=%s '
                                'THEN updated_at ELSE NULL END '
                                'FROM app_kv_store' + where + ' ORDER BY name LIMIT %s',
                                (FINGERPRINT_METADATA_BYTES, FINGERPRINT_METADATA_BYTES) + args + (FINGERPRINT_PAGE_ROWS,))
                else:
                    where = '' if after is None else ' WHERE id>%s'
                    args = () if after is None else (after[1],)
                    cur.execute('SELECT CASE WHEN octet_length(name)+octet_length(created_at)<=%s '
                                'THEN name ELSE NULL END,id,octet_length(payload),'
                                "encode(sha256(convert_to(payload,'UTF8')),'hex'),"
                                'CASE WHEN octet_length(name)+octet_length(created_at)<=%s '
                                'THEN created_at ELSE NULL END '
                                'FROM app_jsonl_store' + where + ' ORDER BY id LIMIT %s',
                                (FINGERPRINT_METADATA_BYTES, FINGERPRINT_METADATA_BYTES) + args + (FINGERPRINT_PAGE_ROWS,))
                page = cur.fetchall()
                if not page:
                    break
                for row in page:
                    if row[0] is None or row[4] is None:
                        raise SafetyError('Fingerprint identity or timestamp exceeds bounded metadata budget')
                    digest.update(json.dumps(row, ensure_ascii=True, separators=(',', ':')).encode())
                    digest.update(b'\n')
                    rows += 1
                    total += row[2]
                after = page[-1][:2]
                # Release this page before libpq/Python allocate the next one.
                del page
            result[table] = {'rows': rows, 'wire_bytes': total, 'raw_rows_sha256': digest.hexdigest()}
    return result


def _client_version(config):
    response = subprocess.run(['pg_repack', '--version'], env=config.child_env(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False)
    if response.returncode or response.stdout.decode(errors='replace').strip() != 'pg_repack ' + CLIENT_VERSION:
        raise SafetyError('Installed client is not the pinned pg_repack version')
    return CLIENT_VERSION


def command(config):
    if config.table not in TABLES:
        raise SafetyError('Table is outside the explicit operator allowlist')
    return ['pg_repack', '--no-superuser-check', '--no-kill-backend', '--wait-timeout=5',
            '--jobs=1', '--no-order', '--table=public.' + config.table]


def preflight(config):
    _client_version(config)
    before = inspect_database(config)
    invariants = fingerprints(config)
    disk = verify_disk(config, before['relations'][config.table]['total_bytes'], before['max_wal_size'])
    audit_hash = verify_audit(config, invariants=invariants)
    plan = {'target': config.target, 'resource_id': config.resource_id, 'host': config.host,
            'database': config.database, 'table': config.table, 'pg_major': config.pg_major,
            'extension': before['extension'], 'client_version': CLIENT_VERSION,
            'target_relation': before['relations'][config.table], 'invariants': invariants,
            'audit_coverage_sha256': audit_hash, 'wal_reserve_bytes': config.wal_reserve_bytes,
            'required_free_bytes_exclusive': disk['required_free_bytes_exclusive']}
    if config.audit['status'] == 'INCOMPLETE':
        plan.update(audit_original_status='INCOMPLETE',
                    compatibility_certificate_sha256=_hash(config.compatibility),
                    original_exception_set_sha256=_hash(config.audit['exception_rows']),
                    preexisting_nonstandard_json_acknowledged=True)
    return {'manifest': _hash(plan), 'plan': plan, 'before': before, 'disk': disk}


def _setup_extension(config):
    with closing(_connect(config)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='5s'")
        cur.execute("SET LOCAL statement_timeout='30s'")
        cur.execute("CREATE EXTENSION IF NOT EXISTS pg_repack VERSION '1.5.3'")
        cur.execute("SELECT extversion FROM pg_extension WHERE extname='pg_repack'")
        if cur.fetchone() != (CLIENT_VERSION,):
            raise SafetyError('Extension setup did not produce the pinned version')


def _resources():
    own, child = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return {'operator_peak_rss_kib': own.ru_maxrss, 'operator_cpu_user_seconds': own.ru_utime,
            'operator_cpu_system_seconds': own.ru_stime, 'client_peak_rss_kib': child.ru_maxrss,
            'client_cpu_user_seconds': child.ru_utime, 'client_cpu_system_seconds': child.ru_stime}


def _run_client(config, output=emit, checkpoint=None):
    started = time.monotonic()
    timed_out = False
    with tempfile.TemporaryFile() as log:
        if checkpoint is not None:
            checkpoint()
        process = subprocess.Popen(command(config), env=config.child_env(), stdout=log, stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                if checkpoint is not None:
                    checkpoint()
                remaining = config.timeout_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    timed_out = True
                    break
                try:
                    process.wait(timeout=min(10, remaining))
                except subprocess.TimeoutExpired:
                    elapsed = time.monotonic() - started
                    output('progress', {'elapsed_seconds': round(elapsed, 3), 'resources': _resources()})
        finally:
            # Cancel only our own client on deadline or output failure. Never
            # send cancellation/termination signals to application backends.
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        log.seek(0)
        digest, size, tail, warnings = sha256(), 0, b'', False
        while True:
            chunk = log.read(65536)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            text = (tail + chunk).lower()
            warnings = warnings or any(word in text for word in (b'warning:', b'error:', b'skipping', b'skipped'))
            tail = text[-64:]
    return {'returncode': process.returncode, 'timed_out': timed_out, 'warning_or_skip_detected': warnings,
            'log_sha256': digest.hexdigest(), 'log_bytes': size,
            'elapsed_seconds': round(time.monotonic() - started, 3), 'resources': _resources()}


def evaluate_result(config, receipt, after, invariants, execution):
    before = receipt['before']
    previous = before['relations'][config.table]
    current = after['relations'][config.table]
    same = receipt['plan']['invariants'] == invariants
    rewritten = previous['relfilenode'] != current['relfilenode']
    table_freed = previous['total_bytes'] - current['total_bytes']
    database_freed = before['database_bytes'] - after['database_bytes']
    executed = execution['returncode'] == 0 and not execution['timed_out'] and not execution['warning_or_skip_detected']
    if not same:
        status = 'INVARIANT_MISMATCH'
    elif not executed or not rewritten:
        status = 'REPACK_NOT_VERIFIED'
    elif table_freed <= 0 or database_freed <= 0:
        status = 'REWRITTEN_WITHOUT_MEASURED_REDUCTION'
    else:
        status = 'PHYSICAL_REDUCTION_VERIFIED'
    wal_delta = None
    if before.get('wal', {}).get('stats_reset') == after.get('wal', {}).get('stats_reset'):
        try:
            wal_delta = int(after['wal']['bytes']) - int(before['wal']['bytes'])
        except (KeyError, ValueError):
            pass
    return {'status': status, 'resource_id': config.resource_id, 'target': config.target,
            'database': config.database, 'table': config.table, 'manifest': receipt['manifest'],
            'raw_invariants_equal': same, 'relfilenode_changed': rewritten,
            'table_bytes_freed': table_freed, 'database_bytes_freed': database_freed,
            'cluster_wal_bytes_generated_during_observation': wal_delta,
            'before': before, 'after': after, 'invariants_after': invariants, 'execution': execution}


def _run_locked(config, output, checkpoint):
    receipt = preflight(config)
    checkpoint()
    receipt['coordination'] = {'maintenance_session_lock': MAINTENANCE_LOCK_ID,
                               'report_lock_observed_only': REPORT_EXECUTION_LOCK_ID}
    output('preflight', receipt)
    if config.action == 'preflight':
        return {'status': 'PREFLIGHT_ONLY', 'manifest': receipt['manifest']}
    if not config.approval or config.approval != receipt['manifest']:
        raise SafetyError('Apply/setup requires the exact current preflight manifest')
    verify_disk(config, receipt['before']['relations'][config.table]['total_bytes'], receipt['before']['max_wal_size'])
    if config.audit.get('status') == 'INCOMPLETE':
        sources = _verify_compatibility_metadata(config, datetime.now(timezone.utc))
        revalidate_compatibility_sources(config, sources)
    if config.action == 'setup-extension':
        checkpoint()
        _setup_extension(config)
        result = {'status': 'EXTENSION_READY', 'resource_id': config.resource_id, 'version': CLIENT_VERSION,
                  'setup_manifest': receipt['manifest'], 'next_step': 'new preflight before apply'}
        output('result', result)
        return result
    if receipt['before']['extension']['installed'] != CLIENT_VERSION:
        raise SafetyError('Run the separately approved setup-extension action before apply')
    execution = _run_client(config, output, checkpoint)
    checkpoint()
    after = inspect_database(config)
    invariants = fingerprints(config)
    result = evaluate_result(config, receipt, after, invariants, execution)
    output('result', result)
    return result


def run(config, output=emit):
    with maintenance_lease(config) as checkpoint:
        return _run_locked(config, output, checkpoint)


def main():
    try:
        config = Config.from_env(os.environ)
        emit('start', {'action': config.action, 'target': config.target, 'resource_id': config.resource_id,
                       'table': config.table, 'commit': os.getenv('RENDER_GIT_COMMIT', 'unknown')})
        result = run(config)
        return 0 if result['status'] in ('PREFLIGHT_ONLY', 'EXTENSION_READY', 'PHYSICAL_REDUCTION_VERIFIED') else 1
    except Exception as exc:
        # Driver/server errors can include SQL or credentials. Keep only type
        # and SQLSTATE; our own fixed safety messages are safe to include.
        detail = {'status': 'FAILED', 'error_type': type(exc).__name__, 'sqlstate': getattr(exc, 'pgcode', None)}
        if isinstance(exc, SafetyError):
            detail['reason'] = str(exc)
        emit('failed', detail)
        return 1


if __name__ == '__main__':
    sys.exit(main())
