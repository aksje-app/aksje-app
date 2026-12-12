"""One-time operator for the user-approved, disposable PR 234 copy."""

from contextlib import closing
from dataclasses import replace
import os

import psycopg2
from psycopg2 import sql

import logical_storage_transfer as transfer

DESTINATION = ('dpg-dce80a6gekts73au205g-a', 'aksje_pr234_compact_5gb_20261211')
SOURCE = ('dpg-dce9j96q1p3s73dpn0d0-a', 'aksje_paper_db_8cdv')
PREVIEW_ACTION = 'inspect-approved-destination'
RESET_ACTION = 'reset-approved-destination'
SPACE_ACTION = 'inspect-approved-space'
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
    if action not in (PREVIEW_ACTION, RESET_ACTION, SPACE_ACTION):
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
