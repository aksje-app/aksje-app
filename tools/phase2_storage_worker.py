"""Explicitly targeted, read-only whole-dataset operator for phase 2.

Run separately from the application. Database credentials stay in the runner's
secret configuration. Output contains aggregate evidence and hashes, not data.
"""
from contextlib import closing
from collections import Counter
from datetime import datetime, timezone
import json
from hashlib import sha256
import os
from pathlib import Path
import resource
import sys
from time import monotonic
from urllib.parse import unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.storage_service import StorageService


def emit(kind, value):
    print(json.dumps({'phase2': kind, 'evidence': value}, default=str, separators=(',', ':')), flush=True)


def validate_target(url, expected_host, expected_database, target):
    parsed = urlparse(url)
    if (parsed.scheme not in ('postgres', 'postgresql') or not expected_host or
            not expected_database or parsed.hostname != expected_host or
            unquote(parsed.path.lstrip('/')) != expected_database):
        raise ValueError('Database identity does not match the explicit operator target')
    if target not in ('isolated-restore', 'production-read-only', 'production-maintenance'):
        raise ValueError('Choose isolated-restore, production-read-only or production-maintenance')
    if target == 'isolated-restore' and expected_database == 'aksje_paper_db':
        raise ValueError('The production database cannot be labelled an isolated restore')
    if target == 'production-maintenance' and (expected_host != 'dpg-d7p6hvn7f7vs73dlgd40-a'
                                               or expected_database != 'aksje_paper_db'):
        raise ValueError('Production maintenance must identify the registered production instance')


def full_audit(storage):
    from services.full_storage_audit import audit_all
    progress = {'rows': 0, 'wire_bytes': 0}
    duplicates = {'groups': 0, 'rows': 0, 'native_bytes': 0}
    namespaces = Counter()
    namespace_hashes = {}
    current = {}

    def finish_group():
        if current:
            emit('exact_duplicate_group', {**current, 'namespace_members': dict(namespaces)})
            current.clear()
            namespaces.clear()

    def observed(item):
        kind = item['kind']
        if kind == 'row':
            progress['rows'] += 1
            progress['wire_bytes'] += item['wire_bytes']
            scope_key = (item['table'], item['namespace'])
            digest = namespace_hashes.setdefault(scope_key, sha256())
            digest.update(json.dumps([item['name'], item['id'], item['wire_sha256']],
                                     ensure_ascii=True, separators=(',', ':')).encode())
            digest.update(b'\n')
            if not item.get('json_valid'):
                emit('audit_exception', item)
            elif progress['rows'] % 25000 == 0:
                emit('audit_progress', progress)
        elif kind == 'namespace':
            digest = namespace_hashes[(item['table'], item['namespace'])]
            emit('full_namespace', {**item, 'raw_identity_sha256': digest.hexdigest()})
        elif kind == 'duplicate_group':
            finish_group()
            current.update(item)
            duplicates['groups'] += 1
            duplicates['rows'] += item['rows']
            duplicates['native_bytes'] += item['total_native_value_bytes']
        elif kind == 'duplicate_member':
            parts = item['name'].split('/')
            namespace = '/'.join(parts[:2])
            namespaces[item['table'] + ':' + namespace] += 1

    result = audit_all(storage, statement_timeout_seconds=120,
                       max_snapshot_seconds=3000, emit=observed)
    finish_group()
    emit('full_audit', result)
    emit('exact_duplicate_totals', duplicates)
    return result['status'] == 'AUDITED'


def inventory(storage):
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn, conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='30s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='60s'")
            cur.execute('SELECT current_database(), transaction_timestamp(), pg_database_size(current_database()), version()')
            database, timestamp, size, version = cur.fetchone()
            emit('database', dict(database=database, measured_at=timestamp, database_bytes=size, version=version))
            cur.execute("""
                SELECT schemaname,relname,pg_relation_size(relid),pg_table_size(relid),
                       pg_indexes_size(relid),pg_total_relation_size(relid),n_live_tup,n_dead_tup
                FROM pg_stat_user_tables ORDER BY pg_total_relation_size(relid) DESC
            """)
            columns = ('schema','table','heap_bytes','table_toast_bytes','index_bytes','total_bytes',
                       'estimated_live_rows','estimated_dead_rows')
            for row in cur.fetchall():
                emit('relation', dict(zip(columns,row)))
            cur.execute("""
                WITH documents AS (
                  SELECT 'kv' AS store,name,octet_length(payload) AS wire_bytes,pg_column_size(payload) AS native_bytes
                  FROM app_kv_store UNION ALL
                  SELECT 'jsonl',name,octet_length(payload),pg_column_size(payload) FROM app_jsonl_store
                )
                SELECT store,split_part(name,'/',1),regexp_replace(split_part(name,'/',2),'\\.jsonl?$',''),
                       count(*),sum(wire_bytes),sum(native_bytes),max(wire_bytes)
                FROM documents GROUP BY 1,2,3 ORDER BY sum(native_bytes) DESC
            """)
            columns = ('store','domain','namespace','rows','wire_bytes','native_value_bytes','max_document_bytes')
            rows = cur.fetchall()
            totals = dict(namespaces=len(rows),rows=0,wire_bytes=0,native_value_bytes=0)
            for row in rows:
                item = dict(zip(columns,row))
                emit('namespace', item)
                for key in ('rows','wire_bytes','native_value_bytes'):
                    totals[key] += int(item[key])
            emit('inventory_complete', totals)


def main():
    action = os.getenv('PHASE2_ACTION', 'inventory')
    if action not in ('inventory','audit-repositories','audit-history','audit-full','audit-json-compatibility',
                      'audit-production-contracts',
                      'plan-storage','apply-storage'):
        raise ValueError('Unknown phase 2 action')
    target = os.environ['PHASE2_TARGET']
    expected_host = os.environ['PHASE2_EXPECTED_HOST']
    expected_database = os.environ['PHASE2_EXPECTED_DATABASE']
    validate_target(os.environ.get('DATABASE_URL',''), expected_host, expected_database, target)
    if action in ('plan-storage', 'apply-storage') and target == 'production-read-only':
        raise ValueError('Read-only target cannot persist or execute maintenance plans')
    storage = StorageService(mode='postgres', allow_local_fallback=False, initialize_schema=False)
    with closing(storage._conn()) as conn:
        conn.set_session(readonly=True)
        with conn, conn.cursor() as cur:
            cur.execute('SELECT current_database()')
            if cur.fetchone()[0] != expected_database:
                raise ValueError('Server database identity mismatch')
    start = monotonic()
    emit('start', {'action':action,'target':target,'database':expected_database,
                  'commit':os.getenv('RENDER_GIT_COMMIT','unknown'),
                  'started_at':datetime.now(timezone.utc).isoformat()})
    complete = True
    if action == 'inventory':
        inventory(storage)
    elif action == 'audit-repositories':
        from tools.audit_repository_duplicates import REPOSITORIES, audit_all
        key = os.getenv('PHASE2_SCOPE', 'all')
        repositories = [kind(storage) for kind in REPOSITORIES]
        if key != 'all':
            repositories = [repository for repository in repositories if repository.key == key]
        if not repositories:
            raise ValueError('Unknown repository scope')
        # Full audits may use the controlled maintenance window. The live
        # read-only policy stays bounded; validate_target guards production identity.
        results = audit_all(storage,repositories,
                            statement_timeout_seconds=120 if target in ('isolated-restore', 'production-maintenance') else 5,
                            emit=lambda result: emit('repository_audit', result))
        for result in results:
            complete = complete and result['status']=='AUDITED'
    elif action == 'audit-full':
        complete = full_audit(storage)
    elif action == 'audit-json-compatibility':
        from services.full_storage_audit import audit_json_compatibility
        original = json.loads(os.environ['PHASE2_BASELINE_AUDIT'])
        exceptions = json.loads(os.environ['PHASE2_AUDIT_EXCEPTIONS'])
        if original.get('database') != expected_database:
            raise ValueError('Supplement must target the original audited database')
        result = audit_json_compatibility(storage, original, exceptions,
                                         emit=lambda item: emit('json_compatibility_detail',item))
        emit('json_compatibility', result)
        complete = result['status'] == 'WHOLE_DATASET_AUDITED_WITH_PREEXISTING_NONSTANDARD_JSON'
    elif action == 'audit-production-contracts':
        from services.production_contract_audit import audit_production_contracts
        expected = json.loads(os.getenv('PHASE2_EXPECTED_LEARNING_HASHES', 'null'))
        result = audit_production_contracts(storage, expected_learning_hashes=expected)
        emit('production_contracts', result)
        complete = result['status'] == 'AUDITED'
    elif action == 'audit-history':
        from services import compact_history_codec as codec
        from services.history_storage_audit import audit_scope
        key = os.getenv('PHASE2_SCOPE','all')
        scopes = codec.SCOPES if key == 'all' else (key,)
        for scope in scopes:
            result = audit_scope(storage,scope)
            emit('history_audit',result)
            complete = complete and result['status']=='AUDITED'
    else:
        from services import phase2_execution_plan as plans
        identity = {'host': expected_host, 'database': expected_database, 'target': target}
        if action == 'plan-storage':
            result = plans.create_plan(storage, stage=os.environ['PHASE2_STAGE'],
                                       scope=os.getenv('PHASE2_SCOPE',''), identity=identity,
                                       commit=os.getenv('RENDER_GIT_COMMIT','unknown'), emit=emit)
            plans.save_plan(storage, result)
            emit('plan_ready', plans.summary(result))
        else:
            result = plans.execute_plan(storage, approval=os.environ['PHASE2_APPROVAL'],
                                        identity=identity, commit=os.getenv('RENDER_GIT_COMMIT','unknown'), emit=emit)
            emit('application_result', result)
            complete = result['status'] == 'COMPLETE'
    emit('finished', {'complete':complete,'elapsed_seconds':round(monotonic()-start,3),
                      'peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
