"""One-time operator for the user-approved, disposable PR 234 copy."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime
import json
import os

import psycopg2
from psycopg2 import sql

import logical_storage_transfer as transfer

DESTINATION = ('dpg-dce80a6gekts73au205g-a', 'aksje_pr234_compact_5gb_20261211')
SOURCE = ('dpg-dce9j96q1p3s73dpn0d0-a', 'aksje_paper_db_8cdv')
PREVIEW_ACTION = 'inspect-approved-destination'
RESET_ACTION = 'reset-approved-destination'
SPACE_ACTION = 'inspect-approved-space'
STAGE_ACTION = 'stage-empty-receiver'
REPLACE_ACTION = 'replace-empty-receiver'
RUNTIME_ACTION = 'verify-cutover-runtime'
PRODUCTION_COMMIT = 'de5220de29105388e864223fc48997318c5b38ae'
STAGED_NAME = 'pr234_receiver_catalog_stage'
SHADOW_NAME = 'pr234_receiver_empty_before_reclaim'
CATALOG_FIELDS = ('profile', 'security', 'extensions', 'schema_catalog_sha256', 'counts')
MAX_SOURCE_BYTES = 2_500_000_000


def read_inventory(cur, endpoint):
    cur.execute("""
        SELECT d.oid, current_database(), pg_get_userbyid(d.datdba) = current_user,
               current_setting('server_version_num')::int, pg_database_size(d.oid)
        FROM pg_database d WHERE d.datname=current_database()
    """)
    oid, database, is_owner, version, size = cur.fetchone()
    if database != endpoint.database or not is_owner or version // 10000 != endpoint.pg_major:
        raise transfer.SafetyError('Connected destination or database owner differs')
    cur.execute("""
        SELECT c.relname,c.oid,c.relkind,pg_get_userbyid(c.relowner)=current_user
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p','m','v','f','S')
        AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid='pg_class'::regclass
                        AND d.objid=c.oid AND d.deptype='e')
        ORDER BY c.relname
    """)
    objects = cur.fetchall()
    return {'identity': endpoint.identity(), 'oid': oid, 'objects': objects}, size


def run(action):
    if action not in (PREVIEW_ACTION, RESET_ACTION, SPACE_ACTION, STAGE_ACTION, REPLACE_ACTION,
                      RUNTIME_ACTION):
        raise transfer.SafetyError('Unknown destination reset operation')
    configuration = transfer.Config.from_env({**os.environ, 'TRANSFER_ACTION': 'preflight'})
    source, destination = configuration.source, configuration.destination
    if (source.resource_id, source.database) != SOURCE:
        raise transfer.SafetyError('Expected the verified PR 234 copy as source')
    if (destination.resource_id, destination.database) != DESTINATION:
        raise transfer.SafetyError('The only disposable resource is the approved five-GB copy')
    if transfer.catalog(source)['physical_bytes'] >= MAX_SOURCE_BYTES:
        raise transfer.SafetyError('The verified compact source is no longer under 2.5 GB')
    if action == SPACE_ACTION:
        inspect_space(destination)
        return
    if action == STAGE_ACTION:
        stage_receiver(destination)
        return
    if action == REPLACE_ACTION:
        replace_receiver(destination)
        return
    if action == RUNTIME_ACTION:
        verify_runtime(destination)
        return
    before = transfer.catalog(destination)
    tables = sql.SQL(', ').join(sql.Identifier('public', name) for name in transfer.APP_TABLES)
    sequence = sql.Identifier('public', transfer.SEQUENCE)

    with transfer._libpq_environment():
        conn = psycopg2.connect(**destination.connection)
    with closing(conn):
        conn.set_session(readonly=(action == PREVIEW_ACTION))
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='30s'")
            cur.execute("SET LOCAL lock_timeout='3s'")
            plan, initial_bytes = read_inventory(cur, destination)
            expected_objects = {(name, 'r') for name in transfer.APP_TABLES} | {(transfer.SEQUENCE, 'S')}
            if ({(name, kind) for name, _, kind, _ in plan['objects']} != expected_objects
                    or any(not owner for _, _, _, owner in plan['objects'])):
                raise transfer.SafetyError('Unexpected or missing destination objects')
            manifest = transfer.repack._hash(plan)
            if action == PREVIEW_ACTION:
                transfer.emit('reset_preview', {
                    'status': 'DESTINATION_RESET_PREVIEW', 'manifest': manifest,
                    'destination': plan['identity'], 'tables': list(transfer.APP_TABLES),
                    'database_bytes': initial_bytes, 'max_wal_size_bytes': before['max_wal_size'],
                })
                return
            if manifest != os.environ.get('TRANSFER_RESET_APPROVAL'):
                raise transfer.SafetyError('Reset requires the exact destination inventory manifest')
            cur.execute('SELECT pg_try_advisory_xact_lock(%s)', (transfer.repack.MAINTENANCE_LOCK_ID,))
            if not cur.fetchone()[0]:
                raise transfer.SafetyError('Another operator holds the maintenance lock')
            cur.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE NOWAIT').format(tables))
            if read_inventory(cur, destination)[0] != plan:
                raise transfer.SafetyError('Destination schema changed before acquiring the locks')
            cur.execute("""
                SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                    WHERE datname=current_database() AND pid<>pg_backend_pid()
                    AND backend_type='client backend')
            """)
            if cur.fetchone()[0]:
                raise transfer.SafetyError('Another client is connected to the disposable database')
            cur.execute(sql.SQL('DROP TABLE {} RESTRICT').format(tables))
            cur.execute(sql.SQL('DROP SEQUENCE IF EXISTS {} RESTRICT').format(sequence))

    empty = transfer.catalog(destination, empty=True)
    if any(empty[field] != before[field] for field in ('extensions', 'profile', 'security')):
        raise transfer.SafetyError('Destination provider configuration differs after reset')
    transfer.emit('reset_result', {
        'status': 'APPROVED_DESTINATION_EMPTIED', 'manifest': manifest,
        'destination': destination.identity(), 'database_bytes_before': initial_bytes,
        'database_bytes_after': empty['physical_bytes'], 'max_wal_size_bytes': empty['max_wal_size'],
    })



def inspect_space(destination):
    with closing(transfer._read(destination)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='20s'")
        plan, size = read_inventory(cur, destination)
        if plan['objects']:
            raise transfer.SafetyError('Application relations exist on the destination')
        cur.execute("""
            SELECT n.nspname,c.relname,pg_total_relation_size(c.oid),
                   pg_get_userbyid(c.relowner)=current_user
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE c.relkind IN ('r','m') AND NOT c.relisshared
             ORDER BY pg_total_relation_size(c.oid) DESC LIMIT 12
        """)
        relations = cur.fetchall()
        cur.execute("""
            SELECT pg_has_role(current_user,'pg_checkpoint','MEMBER'),
                   has_function_privilege(current_user,
                     'pg_catalog.pg_ls_waldir()','EXECUTE'),
                   current_setting('checkpoint_timeout'),
                   pg_size_bytes(current_setting('max_wal_size'))
        """)
        checkpoint, can_list_wal, timeout, max_wal = cur.fetchone()
        wal = None
        if can_list_wal:
            cur.execute('SELECT count(*),coalesce(sum(size),0) FROM pg_ls_waldir()')
            wal = cur.fetchone()
        cur.execute("SELECT rolcreatedb FROM pg_roles WHERE rolname=current_user")
        can_create = cur.fetchone()[0]
        cur.execute("""
            SELECT datname, pg_database_size(oid), has_database_privilege(oid,'CONNECT'),
                   datlocprovider, datcollate, datctype
            FROM pg_database WHERE datname IN ('postgres','template1',current_database())
            ORDER BY datname
        """)
        databases = cur.fetchall()
        full_catalog = transfer.catalog(destination, empty=True)
        destination_defaults, destination_extensions = clone_catalog(cur)
        templates = {}
        for name, template_bytes, can_connect, *_ in databases:
            if name == destination.database or not can_connect:
                continue
            endpoint = replace(destination, database=name,
                               connection={**destination.connection, 'dbname': name})
            with closing(transfer._read(endpoint)) as template, template, template.cursor() as check:
                check.execute("SET LOCAL statement_timeout='10s'")
                defaults, extensions = clone_catalog(check)
                check.execute("""SELECT datistemplate, pg_get_userbyid(datdba)=current_user
                    FROM pg_database WHERE datname=current_database()""")
                is_template, is_owner = check.fetchone()
                templates[name] = {'bytes': template_bytes, 'default_acl_equal': defaults == destination_defaults,
                                   'extensions_equal': extensions == destination_extensions,
                                   'can_clone': is_template or is_owner}
        transfer.emit('space_result', {'status': 'DESTINATION_SPACE_INSPECTED',
            'destination': plan['identity'], 'database_bytes': size, 'largest_relations': relations,
            'checkpoint_role': checkpoint, 'checkpoint_timeout': timeout,
            'can_create_database': can_create, 'databases': databases,
            'profile': full_catalog['profile'], 'security': full_catalog['security'],
            'extensions': full_catalog['extensions'], 'template_compatibility': templates,
            'max_wal_size_bytes': max_wal, 'wal_file_count_and_bytes': wal})


def clone_catalog(cur):
    cur.execute("""SELECT pg_get_userbyid(d.defaclrole), COALESCE(n.nspname,'-'),
                d.defaclobjtype, pg_get_userbyid(a.grantor),
                pg_get_userbyid(NULLIF(a.grantee,0)), a.privilege_type, a.is_grantable
        FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
        CROSS JOIN LATERAL aclexplode(d.defaclacl) a ORDER BY 1,2,3,4,5,6,7""")
    defaults = cur.fetchall()
    cur.execute("""SELECT e.extname,e.extversion,e.extconfig,n.nspname,pg_get_userbyid(e.extowner)
        FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace ORDER BY 1""")
    return defaults, cur.fetchall()


def stage_receiver(destination):
    baseline = transfer.catalog(destination, empty=True)
    if baseline['security']['database_role_settings'] != [['ALL_ROLES', ['TimeZone=utc']]]:
        raise transfer.SafetyError('Unexpected database settings for empty receiver')
    if baseline['physical_bytes'] < 250_000_000:
        raise transfer.SafetyError('Receiver no longer needs an empty catalog rebuild')
    with closing(transfer._read(destination)) as conn, conn, conn.cursor() as cur:
        original_identity, _ = read_inventory(cur, destination)
        cur.execute("""SELECT COALESCE(sum(pg_relation_size(oid,'main')
                    +pg_relation_size(oid,'fsm')+pg_relation_size(oid,'vm')
                    +pg_relation_size(oid,'init')),0)
              FROM pg_class WHERE NOT relisshared AND relkind IN ('r','i','S','m','t')""")
        registered_bytes = int(cur.fetchone()[0])
        original_catalog = clone_catalog(cur)
    if original_identity['objects'] or registered_bytes > 32 * 1024**2:
        raise transfer.SafetyError('Registered relation storage exceeds the empty catalog limit')
    with transfer._libpq_environment():
        admin = psycopg2.connect(**{**destination.connection, 'dbname': 'postgres'})
    with closing(admin):
        admin.autocommit = True
        with admin.cursor() as cur:
            cur.execute("SET statement_timeout='45s'")
            cur.execute("SET lock_timeout='3s'")
            cur.execute("""SELECT oid, pg_get_userbyid(datdba)=current_user, datistemplate,
                         datallowconn, datconnlimit, datacl IS NULL
                    FROM pg_database WHERE datname=%s""", (destination.database,))
            if cur.fetchone() != (original_identity['oid'], True, False, True, -1, True):
                raise transfer.SafetyError('Receiver database flags are outside the reviewed defaults')
            cur.execute("SELECT EXISTS (SELECT FROM pg_database WHERE datname=%s)", (STAGED_NAME,))
            if cur.fetchone()[0]:
                raise transfer.SafetyError('A staged catalog already exists')
            cur.execute(sql.SQL('CREATE DATABASE {} TEMPLATE {} STRATEGY WAL_LOG').format(
                sql.Identifier(STAGED_NAME), sql.Identifier(destination.database)))
            cur.execute(sql.SQL("ALTER DATABASE {} SET TimeZone TO 'utc'").format(
                sql.Identifier(STAGED_NAME)))
    staged = replace(destination, database=STAGED_NAME,
                     connection={**destination.connection, 'dbname': STAGED_NAME})
    staged_catalog = transfer.catalog(staged, empty=True)
    with closing(transfer._read(staged)) as conn, conn, conn.cursor() as cur:
        staged_identity, _ = read_inventory(cur, staged)
        if clone_catalog(cur) != original_catalog:
            raise transfer.SafetyError('The staged PostgreSQL extension ownership or default ACL differs')
    if (staged_catalog['physical_bytes'] > 32 * 1024**2
            or any(staged_catalog[key] != baseline[key] for key in CATALOG_FIELDS)):
        raise transfer.SafetyError('The staged empty catalog differs or is oversized')
    manifest = receiver_manifest(destination, original_identity['oid'], staged_identity['oid'], baseline)
    transfer.emit('staged_result', {'status': 'EMPTY_RECEIVER_CATALOG_VERIFIED',
        'manifest': transfer.repack._hash(manifest), 'original_oid': original_identity['oid'],
        'staged_oid': staged_identity['oid'], 'size_before_bytes': baseline['physical_bytes'],
        'staged_bytes': staged_catalog['physical_bytes'], 'registered_bytes': registered_bytes})


def receiver_manifest(destination, original_oid, staged_oid, baseline):
    return {'destination': destination.identity(), 'original_oid': original_oid,
            'staged_oid': staged_oid, 'profile': {key: baseline[key] for key in CATALOG_FIELDS}}


def describe_empty(endpoint):
    catalog = transfer.catalog(endpoint, empty=True)
    with closing(transfer._read(endpoint)) as conn, conn, conn.cursor() as cur:
        identity, _ = read_inventory(cur, endpoint)
        return catalog, identity['oid'], clone_catalog(cur)


def replace_receiver(destination):
    staged = replace(destination, database=STAGED_NAME,
                     connection={**destination.connection, 'dbname': STAGED_NAME})
    shadow = replace(destination, database=SHADOW_NAME,
                     connection={**destination.connection, 'dbname': SHADOW_NAME})
    baseline, old_oid, previous_grants = describe_empty(destination)
    candidate, new_oid, staged_grants = describe_empty(staged)
    manifest = receiver_manifest(destination, old_oid, new_oid, baseline)
    if (os.environ.get('TRANSFER_REBUILD_APPROVAL') != transfer.repack._hash(manifest)
            or previous_grants != staged_grants
            or any(candidate[key] != baseline[key] for key in CATALOG_FIELDS)
            or candidate['physical_bytes'] > 32 * 1024**2
            or baseline['physical_bytes'] - candidate['physical_bytes'] < 200_000_000):
        raise transfer.SafetyError('Empty receiver replacement no longer matches the approved stage')
    with transfer._libpq_environment():
        admin = psycopg2.connect(**{**destination.connection, 'dbname': 'postgres'})
    with closing(admin), admin.cursor() as cur:
        cur.execute("SET statement_timeout='20s'")
        cur.execute("SET lock_timeout='3s'")
        cur.execute("""SELECT datname,oid,pg_get_userbyid(datdba)=current_user FROM pg_database
                       WHERE datname IN (%s,%s,%s) ORDER BY oid""", (destination.database, STAGED_NAME, SHADOW_NAME))
        if dict((name, (oid, is_owner)) for name, oid, is_owner in cur.fetchall()) != {
                destination.database: (old_oid, True), STAGED_NAME: (new_oid, True)}:
            raise transfer.SafetyError('Receiver database identity changed before the switch')
        cur.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(
            sql.Identifier(destination.database), sql.Identifier(SHADOW_NAME)))
        cur.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(
            sql.Identifier(STAGED_NAME), sql.Identifier(destination.database)))
        admin.commit()
        try:
            current, current_oid, current_grants = describe_empty(destination)
            retired, retired_oid, retired_grants = describe_empty(shadow)
            if (current_oid != new_oid or retired_oid != old_oid
                    or (current_grants, retired_grants) != (staged_grants, previous_grants)
                    or any(current[key] != candidate[key] or retired[key] != baseline[key]
                           for key in CATALOG_FIELDS)):
                raise transfer.SafetyError('Logical database switch did not preserve the reviewed state')
        except Exception:
            cur.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(
                sql.Identifier(destination.database), sql.Identifier(STAGED_NAME)))
            cur.execute(sql.SQL('ALTER DATABASE {} RENAME TO {}').format(
                sql.Identifier(SHADOW_NAME), sql.Identifier(destination.database)))
            admin.commit()
            raise
        admin.autocommit = True
        cur.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(SHADOW_NAME)))
    final, final_oid, final_grants = describe_empty(destination)
    if (final_oid != new_oid or final_grants != previous_grants
            or any(final[key] != baseline[key] for key in CATALOG_FIELDS)):
        raise transfer.SafetyError('Empty receiver failed final catalog verification')
    transfer.emit('reclaim_result', {'status': 'EMPTY_RECEIVER_STORAGE_RECLAIMED',
        'destination': destination.identity(), 'database_bytes_before': baseline['physical_bytes'],
        'database_bytes_after': final['physical_bytes'], 'dropped_empty_database_oid': old_oid})


def verify_runtime(destination):
    since = datetime.fromisoformat(os.environ['TRANSFER_ROLLOUT_STARTED_AT'])
    if since.tzinfo is None:
        raise transfer.SafetyError('Expected a timezone-aware production rollout time')
    current_catalog = transfer.catalog(destination)
    with closing(transfer._read(destination)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='15s'")
        cur.execute("""SELECT name,payload FROM public.app_kv_store
                       WHERE name IN ('runtime/identities.json','scheduler/unattended_state.json',
                                      'super_portfolio/job_status.json')""")
        documents = {name: json.loads(payload) for name, payload in cur.fetchall()}
        cur.execute("""SELECT r.relname, pg_total_relation_size(r.oid),
                              pg_table_size(r.oid), pg_indexes_size(r.oid),
                              stat.n_live_tup, stat.n_dead_tup, toast.n_dead_tup
                       FROM pg_stat_user_tables stat
                       JOIN pg_class r ON r.oid=stat.relid
                       LEFT JOIN pg_stat_all_tables toast ON toast.relid=r.reltoastrelid
                       WHERE stat.schemaname='public'
                       ORDER BY pg_total_relation_size(r.oid) DESC""")
        relations = cur.fetchall()
    identities = documents.get('runtime/identities.json', {})
    roles = {}
    for name in ('web', 'report_scheduler'):
        identity = identities.get(name, {})
        observed = identity.get('observed_at')
        ready = (identity.get('commit') == PRODUCTION_COMMIT and bool(observed)
                 and datetime.fromisoformat(observed) >= since)
        roles[name] = {'verified': ready, 'observed_at': observed}
    report = documents.get('scheduler/unattended_state.json', {})
    scheduler = report.get('scheduler') or {}
    runs = scheduler.get('runs')
    report_count = len(runs) if isinstance(runs, list) else runs if type(runs) is int else None
    simulation = documents.get('super_portfolio/job_status.json', {})
    started = report.get('started_at')
    completed = report.get('completed_at')
    cycle = {'state': report.get('state'), 'started_at': started, 'completed_at': completed,
             'verified_after_rollout': bool(started and datetime.fromisoformat(started) >= since),
             'database_ready': (report.get('database_preflight') or {}).get('ready'),
             'cluster_aligned': (report.get('cluster_alignment') or {}).get('aligned'),
             'due_jobs_state': scheduler.get('state'), 'reports_run': report_count,
             'report_acceptance': (report.get('report_cycle_acceptance') or {}).get('status')}
    transfer.emit('runtime_result', {'status': 'PRODUCTION_DATABASE_RUNTIME_CHECK',
        'destination': destination.identity(), 'physical_bytes': current_catalog['physical_bytes'],
        'production_commit': PRODUCTION_COMMIT, 'roles': roles, 'report_cycle': cycle,
        'relations': [{
            'table': row[0], 'total_bytes': row[1], 'table_bytes': row[2], 'index_bytes': row[3],
            'estimated_live_tuples': row[4], 'estimated_dead_tuples': row[5],
            'estimated_dead_toast_tuples': row[6],
        } for row in relations],
        'scheduled_simulation': {key: simulation.get(key) for key in
                                 ('state', 'phase', 'heartbeat_at', 'updated_at')}})


def main():
    try:
        run(os.environ.get('TRANSFER_ACTION'))
        return 0
    except Exception as exc:
        transfer.emit('reset_failed', {'status': 'RESET_STOPPED',
            'reason': str(exc) if isinstance(exc, transfer.SafetyError) else type(exc).__name__})
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
