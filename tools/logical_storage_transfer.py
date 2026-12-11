"""Guarded, streaming logical copy into an empty isolated five-GB database.

This is an operator, not an app startup/migration. Preflight is read-only;
restore requires the reviewed preflight SHA and fresh disk evidence. Neither
action changes the source. No cleanup, role creation, application import,
extension installation, backend cancellation or production destination exists.
"""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import resource
import selectors
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, unquote, urlsplit

import psycopg2
from psycopg2 import sql

try:
    from tools import repack_storage as repack
except ModuleNotFoundError:  # Direct script entry point in the dedicated image.
    import repack_storage as repack


PRODUCTION_RESOURCE_ID = 'dpg-d7p6hvn7f7vs73dlgd40-a'
PRODUCTION_DATABASE = 'aksje_paper_db'
SMALL_TABLES = ('alert_state', 'app_auth_sessions', 'app_remember_tokens',
                'app_settings', 'app_users', 'paper_daily_count',
                'paper_positions', 'paper_state', 'paper_trades', 'trading_rules')
APP_TABLES = tuple(sorted((*repack.TABLES, *SMALL_TABLES)))
SEQUENCE = 'app_jsonl_store_id_seq'
EXCLUDED_EXTENSIONS = ('plpgsql', 'pg_stat_statements', 'pg_repack')
FIVE_GB = 5_000_000_000
MIB = 1024 ** 2
SCHEMA_LIMIT = 8 * MIB
ROW_PAGE = 4096
SafetyError = repack.SafetyError


def emit(kind, evidence):
    print(json.dumps({'logical_transfer': kind, 'evidence': evidence},
                     sort_keys=True, separators=(',', ':'), default=str), flush=True)


@dataclass(frozen=True)
class Endpoint:
    resource_id: str
    host: str
    database: str
    pg_major: int = 18
    timeout_seconds: int = 3600
    connection: dict = field(default_factory=dict, repr=False)

    @classmethod
    def from_env(cls, env, side):
        prefix = 'TRANSFER_' + side + '_'
        resource_id, host, database = (env.get(prefix + key, '')
                                       for key in ('RESOURCE_ID', 'HOST', 'DATABASE'))
        try:
            parsed = urlsplit(env.get(prefix + 'DATABASE_URL', ''))
            port = parsed.port or 5432
            query = parse_qs(parsed.query, keep_blank_values=True)
        except ValueError:
            raise SafetyError('Transfer connection URL is invalid') from None
        if (not re.fullmatch(r'dpg-[a-z0-9-]+', resource_id)
                or host.split('.')[0] != resource_id or not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]{0,62}', database)
                or parsed.scheme not in ('postgres', 'postgresql')
                or parsed.hostname != host or unquote(parsed.path.lstrip('/')) != database
                or port != 5432 or not parsed.username or parsed.password is None or parsed.fragment
                or set(query) - {'sslmode', 'connect_timeout'}
                or any(len(values) != 1 for values in query.values())):
            raise SafetyError('Transfer URL does not match the explicit direct database identity')
        sslmode = query.get('sslmode', ['require'])[0]
        if sslmode not in ('require', 'verify-ca', 'verify-full'):
            raise SafetyError('Transfer requires TLS for both direct database connections')
        return cls(resource_id, host, database, connection={
            'host': host, 'port': port, 'dbname': database,
            'user': unquote(parsed.username), 'password': unquote(parsed.password),
            'sslmode': sslmode, 'connect_timeout': 10,
            'application_name': 'phase2-logical-transfer',
            'options': '-c search_path=public,pg_catalog -c lock_timeout=5s'})

    def identity(self):
        return {'resource_id': self.resource_id, 'host': self.host,
                'database': self.database, 'pg_major': self.pg_major}

    def child_env(self, *, readonly):
        # Never inherit PGHOSTADDR, PGSERVICE, PGPASSFILE, PGOPTIONS or app secrets.
        env = {'PATH': os.environ.get('PATH', '/usr/local/bin:/usr/bin:/bin'),
               'LANG': 'C.UTF-8'}
        env.update(PGHOST=self.connection['host'], PGPORT=str(self.connection.get('port', 5432)),
                   PGDATABASE=self.database, PGUSER=self.connection['user'],
                   PGPASSWORD=self.connection.get('password', ''),
                   PGSSLMODE=self.connection['sslmode'], PGCONNECT_TIMEOUT='10',
                   PGAPPNAME='phase2-logical-transfer-client',
                   PGOPTIONS='-c search_path=public,pg_catalog -c lock_timeout=5s'
                   + (' -c default_transaction_read_only=on' if readonly else ''))
        return env


@dataclass(frozen=True)
class Config:
    source: Endpoint
    destination: Endpoint
    action: str = 'preflight'
    approval: str = ''
    disk: dict = field(default_factory=dict)
    timeout_seconds: int = 3600

    @classmethod
    def from_env(cls, env):
        try:
            timeout = int(env.get('TRANSFER_TIMEOUT_SECONDS', '3600'))
        except (ValueError, TypeError):
            raise SafetyError('Transfer timeout must be an integer') from None
        if not 30 <= timeout <= 7200:
            raise SafetyError('Transfer timeout is outside the allowed range')
        config = cls(replace(Endpoint.from_env(env, 'SOURCE'), timeout_seconds=timeout),
                     replace(Endpoint.from_env(env, 'DESTINATION'), timeout_seconds=timeout),
                     env.get('TRANSFER_ACTION', 'preflight'),
                     env.get('TRANSFER_APPROVAL_SHA256', ''),
                     repack._json_env(env, 'TRANSFER_DISK_EVIDENCE'), timeout)
        validate_pair(config)
        return config


def validate_pair(config):
    source, target = config.source, config.destination
    if config.action not in ('preflight', 'restore'):
        raise SafetyError('Transfer action is outside the allowlist')
    if (target.resource_id == PRODUCTION_RESOURCE_ID or target.database == PRODUCTION_DATABASE
            or target.resource_id == source.resource_id or target.host == source.host
            or target.database == source.database):
        raise SafetyError('Destination must be isolated from the source and existing production')
    if source.pg_major != target.pg_major:
        raise SafetyError('Both PostgreSQL major versions must match')


def _read(endpoint):
    with _libpq_environment():
        conn = psycopg2.connect(**endpoint.connection)
    conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
    return conn


@contextmanager
def _libpq_environment():
    """This single-threaded operator never accepts ambient libpq redirects."""
    saved = {key: value for key, value in os.environ.items() if key.startswith('PG')}
    for key in saved:
        os.environ.pop(key, None)
    try:
        yield
    finally:
        os.environ.update(saved)


def _role(name, app_role):
    return 'APP_OWNER' if name in (app_role, 'pg_database_owner') else name


def catalog(endpoint, *, empty=False):
    """Bounded catalog inspection; defaults/grants are compared, never changed."""
    with closing(_read(endpoint)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='120s'")
        cur.execute("SET LOCAL idle_in_transaction_session_timeout='60s'")
        cur.execute('''SELECT current_database(),current_user,current_setting('server_version_num')::int,
            pg_database_size(current_database()),pg_size_bytes(current_setting('max_wal_size')),
            pg_get_userbyid(d.datdba),jsonb_build_object(
             'encoding',pg_encoding_to_char(d.encoding),'provider',d.datlocprovider,
             'collate',d.datcollate,'ctype',d.datctype,
             'locale',COALESCE(to_jsonb(d)->>'datlocale',to_jsonb(d)->>'daticulocale'),
             'collation_version',d.datcollversion,
             'actual_collation_version',pg_database_collation_actual_version(d.oid),
             'tablespace',t.spcname,'timezone',current_setting('TimeZone'),
             'default_toast_compression',current_setting('default_toast_compression'))
            FROM pg_database d JOIN pg_tablespace t ON t.oid=d.dattablespace
            WHERE d.datname=current_database()''')
        database, role, version, physical, max_wal, owner, profile = cur.fetchone()
        if (database != endpoint.database or role != endpoint.connection['user']
                or owner != role or version // 10000 != endpoint.pg_major
                or profile['encoding'] != 'UTF8' or profile['tablespace'] != 'pg_default'):
            raise SafetyError('Connected database, owner, version or encoding differs from the reviewed identity')
        cur.execute('SELECT extname,extversion,extconfig FROM pg_extension ORDER BY extname')
        extensions = cur.fetchall()
        if any(name not in EXCLUDED_EXTENSIONS or config for name, _, config in extensions):
            raise SafetyError('Unknown extension or extension-owned configuration data cannot be excluded')
        cur.execute('''SELECT n.nspname,pg_get_userbyid(n.nspowner),
            COALESCE(pg_get_userbyid(a.grantor),'PUBLIC'),
            COALESCE(pg_get_userbyid(NULLIF(a.grantee,0)),'PUBLIC'),a.privilege_type,a.is_grantable
            FROM pg_namespace n CROSS JOIN LATERAL
             aclexplode(COALESCE(n.nspacl,acldefault('n',n.nspowner))) a
            WHERE n.nspname='public' ORDER BY 1,2,3,4,5,6''')
        public_acl = sorted([[_role(value, role) if isinstance(value, str) else value
                              for value in row] for row in cur.fetchall()])
        if not public_acl or any(row[1] != 'APP_OWNER' or row[3] not in ('APP_OWNER', 'PUBLIC')
                                 or (row[3] == 'PUBLIC' and row[4] != 'USAGE') for row in public_acl):
            raise SafetyError('Public schema ownership or grants are outside the supported mapping')
        cur.execute('''SELECT pg_get_userbyid(a.grantor),
            COALESCE(pg_get_userbyid(NULLIF(a.grantee,0)),'PUBLIC'),a.privilege_type,a.is_grantable
            FROM pg_database d CROSS JOIN LATERAL aclexplode(COALESCE(d.datacl,acldefault('d',d.datdba))) a
            WHERE d.datname=current_database() ORDER BY 1,2,3,4''')
        database_acl = sorted([[_role(value, role) if isinstance(value, str) else value
                                for value in row] for row in cur.fetchall()])
        if any(row[1] not in ('APP_OWNER', 'postgres', 'PUBLIC') for row in database_acl):
            raise SafetyError('Database grants contain an unsupported external role')
        cur.execute('''SELECT rolsuper,rolinherit,rolcreaterole,rolcreatedb,rolcanlogin,rolreplication,rolbypassrls
            FROM pg_roles WHERE rolname=current_user''')
        role_capabilities = list(cur.fetchone())
        cur.execute('''SELECT pg_get_userbyid(m.roleid),m.admin_option,
            to_jsonb(m)->>'inherit_option',to_jsonb(m)->>'set_option'
            FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member
            WHERE r.rolname=current_user ORDER BY 1''')
        memberships = [[_role(row[0], role), *row[1:]] for row in cur.fetchall()]
        cur.execute('''SELECT pg_get_userbyid(d.defaclrole),COALESCE(n.nspname,'-'),d.defaclobjtype,
            pg_get_userbyid(a.grantor),COALESCE(pg_get_userbyid(NULLIF(a.grantee,0)),'PUBLIC'),
            a.privilege_type,a.is_grantable FROM pg_default_acl d
            LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
            CROSS JOIN LATERAL aclexplode(d.defaclacl) a ORDER BY 1,2,3,4,5,6,7''')
        defaults = sorted([[_role(value, role) if isinstance(value, str) else value
                            for value in row] for row in cur.fetchall()])
        if any(row[0] not in ('APP_OWNER', 'postgres') or row[1] not in ('-', 'public')
               or row[2] not in ('r', 'S', 'f', 'T')
               or row[4] not in ('APP_OWNER', 'postgres', 'PUBLIC') for row in defaults):
            raise SafetyError('Default grants contain an unsupported role or schema')
        cur.execute('''SELECT CASE WHEN s.setrole=0 THEN 'ALL_ROLES' ELSE pg_get_userbyid(s.setrole) END,
            s.setconfig FROM pg_db_role_setting s WHERE s.setdatabase=(
              SELECT oid FROM pg_database WHERE datname=current_database())
            OR (s.setdatabase=0 AND s.setrole=(SELECT oid FROM pg_roles WHERE rolname=current_user))
            ORDER BY 1''')
        settings = [[_role(name, role), sorted(values)] for name, values in cur.fetchall()]
        cur.execute('''SELECT n.nspname,c.relname,c.relkind,c.relpersistence,
            pg_get_userbyid(c.relowner),c.relacl IS NULL,c.relrowsecurity,c.relforcerowsecurity,
            c.reltablespace,c.reloptions,c.relreplident
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname NOT IN ('pg_catalog','information_schema')
             AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp_%'
             AND NOT EXISTS (SELECT FROM pg_depend d WHERE d.classid='pg_class'::regclass
                  AND d.objid=c.oid AND d.deptype='e') ORDER BY n.nspname,c.relname''')
        relations = cur.fetchall()
        if len(relations) > 128:
            raise SafetyError('Application relation inventory exceeds the bounded allowlist')
        for row in relations:
            if (row[0] != 'public' or row[2] not in ('r', 'i', 'S') or row[3] != 'p'
                    or row[4] != role or not row[5] or row[6] or row[7] or row[8] != 0):
                raise SafetyError('Unsupported application relation, ownership, ACL or row security')
        tables = sorted(row[1] for row in relations if row[2] == 'r')
        sequences = sorted(row[1] for row in relations if row[2] == 'S')
        if empty:
            if relations:
                raise SafetyError('Destination application schema is not empty')
        elif tables != list(APP_TABLES) or sequences != [SEQUENCE]:
            raise SafetyError('Source application tables or sequences differ from the audited allowlist')
        # Unknown namespaces, routines, large objects, publication and security
        # objects are not silently omitted by the full dump.
        cur.execute('''SELECT
          (SELECT count(*) FROM pg_namespace n WHERE n.nspname NOT IN ('public','information_schema')
            AND n.nspname NOT LIKE 'pg_%' AND NOT EXISTS (SELECT FROM pg_depend d
              WHERE d.classid='pg_namespace'::regclass AND d.objid=n.oid AND d.deptype='e')),
          (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND NOT EXISTS
              (SELECT FROM pg_depend d WHERE d.classid='pg_proc'::regclass AND d.objid=p.oid AND d.deptype='e')),
          (SELECT count(*) FROM pg_largeobject_metadata),
          (SELECT count(*) FROM pg_event_trigger),(SELECT count(*) FROM pg_publication),
          (SELECT count(*) FROM pg_subscription),(SELECT count(*) FROM pg_foreign_server),
          (SELECT count(*) FROM pg_policy),
          (SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND NOT t.tgisinternal)''')
        if any(cur.fetchone()):
            raise SafetyError('Unsupported namespace, executable object, security policy or external data exists')
        cur.execute('''SELECT count(*) FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
            AND (NOT i.indisvalid OR NOT i.indisready)''')
        if cur.fetchone()[0]:
            raise SafetyError('Invalid or unfinished indexes block transfer')
        cur.execute('''WITH RECURSIVE roots(classid,objid) AS (
             SELECT 'pg_class'::regclass::oid,c.oid FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='public' AND c.relname=ANY(%s)
             UNION SELECT 'pg_attrdef'::regclass::oid,a.oid FROM pg_attrdef a
               JOIN pg_class c ON c.oid=a.adrelid WHERE c.relname=ANY(%s)
             UNION SELECT 'pg_constraint'::regclass::oid,k.oid FROM pg_constraint k
               JOIN pg_class c ON c.oid=k.conrelid WHERE c.relname=ANY(%s)),
           deps(classid,objid) AS (SELECT * FROM roots UNION
             SELECT d.refclassid,d.refobjid FROM deps x JOIN pg_depend d
              ON d.classid=x.classid AND d.objid=x.objid WHERE d.deptype<>'e')
           SELECT EXISTS(SELECT FROM deps x JOIN pg_depend d ON d.classid=x.classid AND d.objid=x.objid
              WHERE d.deptype='e' AND d.refclassid='pg_extension'::regclass)''',
                    (list(APP_TABLES),) * 3)
        if cur.fetchone()[0]:
            raise SafetyError('Application objects depend on an excluded extension')
        cur.execute('''SELECT c.relname,a.attnum,a.attname,format_type(a.atttypid,a.atttypmod),
            a.attnotnull,a.attidentity,a.attgenerated,a.attstorage,a.attcompression,
            pg_get_expr(d.adbin,d.adrelid),COALESCE(nc.nspname||'.'||co.collname,'')
            FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_type t ON t.oid=a.atttypid
            LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
            LEFT JOIN pg_collation co ON co.oid=a.attcollation LEFT JOIN pg_namespace nc ON nc.oid=co.collnamespace
            WHERE n.nspname='public' AND c.relname=ANY(%s) AND a.attnum>0 AND NOT a.attisdropped
            ORDER BY c.relname,a.attnum''', (list(APP_TABLES),))
        columns = cur.fetchall()
        if len(columns) > 512 or any(row[3] not in ('text','integer','bigint','boolean','real','double precision') for row in columns):
            raise SafetyError('Application column inventory or types are unsupported')
        cur.execute('''SELECT c.relname,k.conname,k.contype,pg_get_constraintdef(k.oid,true),k.convalidated
            FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relname=ANY(%s) ORDER BY c.relname,k.conname''', (list(APP_TABLES),))
        constraints = cur.fetchall()
        cur.execute('''SELECT c.relname,i.relname,pg_get_indexdef(i.oid),x.indisvalid,x.indisready,x.indisreplident
            FROM pg_index x JOIN pg_class i ON i.oid=x.indexrelid JOIN pg_class c ON c.oid=x.indrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relname=ANY(%s)
            ORDER BY c.relname,i.relname''', (list(APP_TABLES),))
        indexes = cur.fetchall()
        cur.execute('''SELECT 'relation',c.relname,d.objsubid,
            encode(sha256(convert_to(d.description,'UTF8')),'hex')
            FROM pg_description d JOIN pg_class c ON d.classoid='pg_class'::regclass AND c.oid=d.objoid
            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
             AND NOT EXISTS(SELECT FROM pg_depend e WHERE e.classid='pg_class'::regclass AND e.objid=c.oid AND e.deptype='e')
            UNION ALL SELECT 'schema','public',0,encode(sha256(convert_to(d.description,'UTF8')),'hex')
            FROM pg_description d JOIN pg_namespace n ON d.classoid='pg_namespace'::regclass AND n.oid=d.objoid
            WHERE n.nspname='public'
            UNION ALL SELECT 'constraint',c.relname||'.'||k.conname,0,
            encode(sha256(convert_to(d.description,'UTF8')),'hex')
            FROM pg_description d JOIN pg_constraint k ON d.classoid='pg_constraint'::regclass AND k.oid=d.objoid
            JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' ORDER BY 1,2,3''')
        comments = cur.fetchall()
        sequence = None
        if sequences:
            cur.execute('''SELECT format_type(s.seqtypid,NULL),s.seqstart,s.seqincrement,s.seqmax,
                s.seqmin,s.seqcache,s.seqcycle,c.relname,a.attname,d.deptype
                FROM pg_sequence s JOIN pg_class q ON q.oid=s.seqrelid
                LEFT JOIN pg_depend d ON d.classid='pg_class'::regclass AND d.objid=q.oid
                  AND d.refclassid='pg_class'::regclass AND d.deptype IN ('a','i')
                LEFT JOIN pg_class c ON c.oid=d.refobjid LEFT JOIN pg_attribute a
                  ON a.attrelid=c.oid AND a.attnum=d.refobjsubid
                WHERE q.oid='public.app_jsonl_store_id_seq'::regclass''')
            sequence = list(cur.fetchone())
            if sequence[-3:] != ['app_jsonl_store', 'id', 'a']:
                raise SafetyError('Sequence ownership dependency is unsupported')
        semantic = {'relations': [[*row[:4], 'APP_OWNER', *row[5:]] for row in relations],
                    'columns': columns, 'constraints': constraints, 'indexes': indexes,
                    'sequence_definition': sequence, 'comment_hashes': comments}
        return {'identity': endpoint.identity(), 'physical_bytes': physical, 'max_wal_size': max_wal,
                'profile': {**profile, 'server_version_num': version},
                'security': {'public_schema_acl': public_acl, 'default_acl': defaults,
                             'database_acl': database_acl, 'role_capabilities': role_capabilities,
                             'role_memberships': memberships, 'database_role_settings': settings},
                'extensions': [[name, version] for name, version, _ in extensions],
                'schema_catalog_sha256': repack._hash(semantic),
                'counts': {'tables': len(tables), 'columns': len(columns),
                           'indexes': len(indexes), 'constraints': len(constraints),
                           'sequences': len(sequences)}, 'sequence_definition': sequence}


def all_fingerprints(endpoint):
    deadline = time.monotonic() + endpoint.timeout_seconds
    with _libpq_environment():
        result = {'storage': repack.fingerprints(endpoint), 'relational': {}}
    with closing(_read(endpoint)) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL statement_timeout='120s'")
        cur.execute("SET LOCAL timezone='UTC'")
        cur.execute("SET LOCAL datestyle='ISO, YMD'")
        cur.execute("SET LOCAL extra_float_digits=3")
        for table in SMALL_TABLES:
            # A named cursor streams only fixed-size hashes, including duplicate
            # rows; the database, not Python, handles the potentially large row.
            with conn.cursor(name='transfer_rows') as stream:
                stream.itersize = ROW_PAGE
                stream.execute(sql.SQL("SELECT h FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') AS h "
                                       "FROM public.{} t) rows ORDER BY h COLLATE \"C\"").format(sql.Identifier(table)))
                digest, count = sha256(), 0
                for row in stream:
                    if count % ROW_PAGE == 0 and time.monotonic() >= deadline:
                        raise SafetyError('Relational fingerprint time budget exceeded')
                    digest.update(row[0].encode('ascii'))
                    count += 1
                result['relational'][table] = {'rows': count, 'row_sha256': digest.hexdigest()}
        cur.execute('SELECT last_value,is_called FROM public.app_jsonl_store_id_seq')
        last, called = cur.fetchone()
        result['sequence_value'] = {'last_value': last, 'is_called': called}
    return result


def _stop_own(processes):
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _watch(processes, deadline, *, capture=False, checkpoint=lambda: None):
    output, logs = bytearray(), [{'bytes': 0, 'sha256': sha256()} for _ in processes]
    selector = selectors.DefaultSelector()
    for index, process in enumerate(processes):
        selector.register(process.stderr, selectors.EVENT_READ, (index, False))
    if capture:
        selector.register(processes[0].stdout, selectors.EVENT_READ, (0, True))
    last_check = time.monotonic()
    timed_out = False
    try:
        while selector.get_map() or any(process.poll() is None for process in processes):
            if time.monotonic() >= deadline:
                timed_out = True
                break
            if time.monotonic() - last_check >= 5:
                checkpoint()
                last_check = time.monotonic()
            for key, _ in selector.select(0.2):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                index, is_output = key.data
                if is_output:
                    if len(output) + len(chunk) > SCHEMA_LIMIT:
                        raise SafetyError('Schema proof exceeds its bounded metadata budget')
                    output.extend(chunk)
                else:
                    logs[index]['bytes'] += len(chunk)
                    logs[index]['sha256'].update(chunk)
                    if logs[index]['bytes'] > MIB:
                        raise SafetyError('Child diagnostics exceed their bounded budget; content is withheld')
            if any(process.poll() not in (None, 0) for process in processes):
                break
    finally:
        selector.close()
        _stop_own(processes)
    evidence = {'exit_codes': [process.returncode for process in processes], 'timed_out': timed_out,
                'diagnostics': [{'bytes': row['bytes'], 'sha256': row['sha256'].hexdigest()} for row in logs]}
    evidence['clean'] = not timed_out and all(code == 0 for code in evidence['exit_codes']) and not any(row['bytes'] for row in logs)
    return bytes(output), evidence


def _capture(command, endpoint, deadline):
    process = subprocess.Popen(command, env=endpoint.child_env(readonly=True),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    content, execution = _watch([process], deadline, capture=True)
    if not execution['clean']:
        raise SafetyError('Read-only schema client failed or produced diagnostics; content is withheld')
    return content


def dump_command(*, schema=False):
    command = ['pg_dump', '--format=custom', '--compress=0', '--no-password', '--no-owner',
               '--no-privileges', '--no-tablespaces', '--lock-wait-timeout=5s']
    command += ['--exclude-extension=' + extension for extension in EXCLUDED_EXTENSIONS]
    if schema:
        command.append('--schema-only')
    return command


def restore_command(config):
    validate_pair(config)
    return ['pg_restore', '--single-transaction', '--exit-on-error', '--no-owner',
            '--no-privileges', '--no-tablespaces', '--no-password', '--dbname=' + config.destination.database]


def schema_proof(endpoint, deadline):
    archive = _capture(dump_command(schema=True), endpoint, deadline)
    with tempfile.NamedTemporaryFile(prefix='transfer-schema-', suffix='.dump') as temporary:
        os.chmod(temporary.name, 0o600)
        temporary.write(archive)
        temporary.flush()
        toc = _capture(['pg_restore', '--list', temporary.name], endpoint, deadline).decode('utf8')
        allowed = ('SEQUENCE OWNED BY', 'FK CONSTRAINT', 'ENCODING', 'STDSTRINGS', 'SEARCHPATH',
                   'SCHEMA', 'COMMENT', 'TABLE', 'SEQUENCE', 'DEFAULT', 'CONSTRAINT', 'INDEX')
        counts = {}
        for line in toc.splitlines():
            if not line or line.startswith(';'):
                continue
            match = re.fullmatch(r'\d+;\s+\d+\s+\d+\s+(' + '|'.join(allowed) + r')\s+(.+)', line)
            if not match:
                raise SafetyError('Full schema archive contains an unsupported object class')
            kind, detail = match.groups()
            if kind == 'SCHEMA' and not detail.startswith('- public '):
                raise SafetyError('Full schema archive contains an unsupported namespace')
            counts[kind] = counts.get(kind, 0) + 1
        plain = _capture(['pg_restore', '--no-owner', '--no-privileges', '--no-tablespaces',
                          '--file=-', '--restrict-key=Phase2LogicalTransferProof', temporary.name], endpoint, deadline)
    # Only pg_restore's known owner-comment metadata is mapped. No SQL, literal,
    # comment body, row payload, identifier or restrict token is generalized.
    plain = re.sub(rb'(?m)^(-- Name:.*; Owner:) [^\r\n]*$', rb'\1 APP_OWNER', plain)
    return {'schema_sql_sha256': sha256(plain).hexdigest(), 'toc_types': counts,
            'schema_sql_bytes': len(plain)}


def verify_disk(config, source_bytes, target_wal):
    disk = config.disk
    if disk.get('resource_id') != config.destination.resource_id:
        raise SafetyError('Destination disk evidence belongs to a different resource')
    repack._fresh(disk.get('observed_at'), 300, datetime.now(timezone.utc))
    if any(type(disk.get(key)) is not int for key in ('capacity_bytes', 'used_bytes', 'free_bytes')):
        raise SafetyError('Destination disk evidence must use exact integer byte bounds')
    if not (disk['capacity_bytes'] == FIVE_GB and 0 <= disk['used_bytes'] < FIVE_GB
            and 0 <= disk['free_bytes'] <= FIVE_GB - disk['used_bytes']):
        raise SafetyError('Destination must have a consistent five-GB capacity observation')
    wal = max(target_wal, 640 * MIB)
    required = source_bytes + wal + 1024 * MIB
    if disk['free_bytes'] <= required:
        raise SafetyError('Insufficient fresh free disk for source physical size, WAL and one-GiB margin')
    return {**disk, 'required_free_bytes_exclusive': required,
            'wal_reserve_bytes': wal, 'additional_margin_bytes': 1024 * MIB}


def _versions(config, deadline):
    for program in ('pg_dump', 'pg_restore'):
        value = _capture([program, '--version'], config.source, deadline).decode('ascii')
        match = re.search(r'\(PostgreSQL\) (\d+)\.', value)
        if not match or int(match.group(1)) != config.source.pg_major:
            raise SafetyError('Official dump and restore clients must match both server major versions')


def preflight(config, *, deadline=None):
    validate_pair(config)
    deadline = deadline or time.monotonic() + config.timeout_seconds
    _versions(config, deadline)
    source, target = catalog(config.source), catalog(config.destination, empty=True)
    source_ceiling = ((source['physical_bytes'] + MIB - 1) // MIB) * MIB
    disk = verify_disk(config, source_ceiling, target['max_wal_size'])
    proof = all_fingerprints(config.source)
    source_schema, target_schema = (schema_proof(endpoint, deadline)
                                    for endpoint in (config.source, config.destination))
    # Timestamps, runtime counters and the independently refreshed disk sample
    # are not approval material. All content/catalog/security/identity is.
    stable_source = {key: value for key, value in source.items() if key not in ('physical_bytes', 'max_wal_size')}
    stable_target = {key: value for key, value in target.items() if key not in ('physical_bytes', 'max_wal_size')}
    code_hash = sha256(Path(__file__).read_bytes() + b'\0' + Path(repack.__file__).read_bytes()).hexdigest()
    plan = {'version': 1, 'operator_code_sha256': code_hash,
            'source': stable_source, 'destination_empty': stable_target,
            'source_schema': source_schema, 'destination_schema': target_schema,
            'fingerprints': proof, 'source_physical_ceiling_bytes': source_ceiling,
            'destination_wal_bytes': target['max_wal_size']}
    provider_equal = ([item for item in source['extensions'] if item[0] != 'pg_repack']
                      == [item for item in target['extensions'] if item[0] != 'pg_repack'])
    compatible = source['profile'] == target['profile'] and source['security'] == target['security'] and provider_equal
    return {'status': 'PREFLIGHT_ONLY' if compatible else 'PREFLIGHT_BLOCKED', 'restore_ready': compatible,
            'manifest': repack._hash(plan), 'plan': plan, 'disk': disk,
            'source_physical_bytes': source['physical_bytes'], 'destination_physical_bytes': target['physical_bytes'],
            'compatibility': {'locale_and_settings_equal': source['profile'] == target['profile'],
                              'mapped_security_equal': source['security'] == target['security'],
                              'provider_extensions_equal': provider_equal}}


def _stream(config, deadline, checkpoint):
    started = time.monotonic()
    dump = subprocess.Popen(dump_command(), env=config.source.child_env(readonly=True),
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        restore = subprocess.Popen(restore_command(config), env=config.destination.child_env(readonly=False),
                                   stdin=dump.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except BaseException:
        _stop_own([dump])
        raise
    dump.stdout.close()
    _, result = _watch([dump, restore], deadline, checkpoint=checkpoint)
    result['elapsed_seconds'] = round(time.monotonic() - started, 3)
    result['operator_peak_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result['children_peak_rss_kib'] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return result


def run(config, output=emit):
    validate_pair(config)
    deadline = time.monotonic() + config.timeout_seconds
    with ExitStack() as stack:
        checkpoints = []
        for endpoint in (config.source, config.destination):
            lease = replace(endpoint, connection={**endpoint.connection,
                'options': endpoint.connection.get('options', '') + ' -c default_transaction_read_only=on'})
            with _libpq_environment():
                checkpoints.append(stack.enter_context(repack.maintenance_lease(lease)))

        def checkpoint():
            if time.monotonic() >= deadline:
                raise SafetyError('Whole transfer time budget exceeded')
            for check in checkpoints:
                check()

        receipt = preflight(config, deadline=deadline)
        output('preflight', receipt)
        if config.action == 'preflight':
            return receipt
        if (not receipt['restore_ready'] or not re.fullmatch('[0-9a-f]{64}', config.approval)
                or config.approval != receipt['manifest']):
            raise SafetyError('Restore requires the exact unchanged reviewed preflight manifest')
        checkpoint()
        # Recheck identity/emptiness and freshness immediately before the only
        # mutating child; never wipe a partial or concurrently initialized target.
        target = catalog(config.destination, empty=True)
        verify_disk(config, receipt['plan']['source_physical_ceiling_bytes'], target['max_wal_size'])
        execution = _stream(config, deadline, checkpoint)
        if not execution['clean']:
            result = {'status': 'TARGET_REJECTED', 'complete': False, 'manifest': receipt['manifest'],
                      'execution': execution, 'reason': 'Dump or transactional restore failed or emitted diagnostics'}
            output('result', result)
            return result
        checkpoint()
        source_after = all_fingerprints(config.source)
        target_after = all_fingerprints(config.destination)
        source_catalog = catalog(config.source)
        target_catalog = catalog(config.destination)
        source_schema = schema_proof(config.source, deadline)
        target_schema = schema_proof(config.destination, deadline)
        comparisons = {
            'source_raw_unchanged': source_after == receipt['plan']['fingerprints'],
            'destination_all_rows_and_sequence_equal': target_after == receipt['plan']['fingerprints'],
            'source_schema_unchanged': source_schema == receipt['plan']['source_schema'],
            'destination_full_schema_equal': target_schema == receipt['plan']['source_schema'],
            'source_catalog_unchanged': {key:value for key,value in source_catalog.items()
                if key not in ('physical_bytes','max_wal_size')} == receipt['plan']['source'],
            'destination_catalog_equal': target_catalog['schema_catalog_sha256'] == receipt['plan']['source']['schema_catalog_sha256'],
            'source_locale_security_unchanged': all(source_catalog[key] == receipt['plan']['source'][key] for key in ('profile','security')),
            'destination_locale_security_equal': all(target_catalog[key] == receipt['plan']['source'][key] for key in ('profile','security'))}
        comparisons['destination_provider_extensions_unchanged'] = target_catalog['extensions'] == receipt['plan']['destination_empty']['extensions']
        checkpoint()
        ok = all(comparisons.values())
        result = {'status': 'LOGICAL_RESTORE_VERIFIED' if ok else 'TARGET_REJECTED',
                  'complete': ok, 'manifest': receipt['manifest'], 'comparisons': comparisons,
                  'execution': execution, 'destination': config.destination.identity(),
                  'destination_physical_bytes': target_catalog['physical_bytes'],
                  'source_physical_bytes_after': source_catalog['physical_bytes'],
                  'fingerprints': target_after, 'production_destination': False,
                  'source_snapshots': 'separate read-only snapshots; full before/after equality required'}
        output('result', result)
        return result


def main():
    try:
        result = run(Config.from_env(os.environ))
        return 0 if result['status'] in ('PREFLIGHT_ONLY', 'LOGICAL_RESTORE_VERIFIED') else 1
    except Exception as exc:
        # Database and child errors can contain COPY lines, SQL and credentials.
        emit('failed', {'status': 'FAILED_TARGET_NOT_APPROVED', 'error_type': type(exc).__name__,
                        'reason': str(exc) if isinstance(exc, SafetyError) else 'Underlying error details withheld'})
        return 1


if __name__ == '__main__':
    sys.exit(main())
