"""Real read-only PostgreSQL and synthetic signed NOK journals; no live data."""
import ast
import builtins
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import pytest

from test_revision_trade_postgres import pg
from services import production_contract_audit as audit
from services import production_restart as control, simulation_restart as restart
from services import portfolio_accounting as ledger
from services.economic_opening import digest


@pytest.fixture
def approved(pg, tmp_path, monkeypatch):
    """Construct documented synthetic approvals, never call live activation."""
    certificate, private = tmp_path/'public.pem', tmp_path/'private.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-keyout', str(private), '-out', str(certificate), '-days', '1',
                    '-subj', '/CN=ISOLATED CONTRACT AUDIT TEST'], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    monkeypatch.setenv('APP_ENVIRONMENT', 'production')
    monkeypatch.setenv('NOK_DEPLOYMENT_ID', 'ISOLATED_LOCAL_CONTRACT_TEST')
    monkeypatch.setenv('NOK_APPROVAL_CERTIFICATE', str(certificate))
    monkeypatch.setenv('NOK_APPROVAL_CERT_SHA256', sha256(certificate.read_bytes()).hexdigest())
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'current-test-commit')
    at = '2026-12-01T09:00:00+00:00'
    period = 'synthetic-contract'
    archive = {'archive_id': 'SYNTHETIC', 'cipher_sha256': 'a'*64,
               'manifest_sha256': 'b'*64, 'file_count': 1}
    memory = restart._Drafts()
    memory.key = restart._key(period)
    bundle = {**restart.plan(period, start_at=at, prepared_by='ISOLATED TEST'),
              'status': 'PREPARED_NOT_ACTIVE', 'archive': archive, 'accounts': {},
              'learning_reset': False, 'legacy_positions_transferred': False,
              'legacy_sales_created': False, 'archive_review_at': at}
    controls = {}
    routes = {}
    for family, capital in restart.CAPITALS.items():
        opening = {'at': at, 'base_currency': 'NOK', 'cash_nok': capital, 'positions': {},
                   'source_ref': 'ISOLATED SYNTHETIC CAPITAL', 'source_archive': archive}
        document = ledger.prepare(family, opening, prepared_by='ISOLATED TEST', storage=memory)
        payload = {'schema': 'NOK_PRODUCTION_GRANT_V1', 'environment': 'production',
                   'deployment_id': control.installation(), 'period_id': period, 'family': family,
                   'capital_nok': capital, 'opening_sha256': document['opening_sha256'],
                   'start_at': at, 'approved_at': at, 'approved_by': 'ISOLATED TEST',
                   'approval_ref': 'SYNTHETIC SIGNED FIXTURE', 'archive': archive,
                   'strategy_policy': 'EXISTING_CANONICAL_CONFIGURATION_AND_GOVERNANCE',
                   'settings': {}, 'cost_policy': {}}
        grant = control.sign(payload, private)
        approval = {key: payload[key] for key in ('approved_by', 'approval_ref', 'family',
                                                 'opening_sha256', 'start_at', 'approved_at')}
        approval.update(scope='production', deployment_id=control.installation(), grant_sha256=digest(grant))
        with control.permission(period, family):
            ledger.approve(family, approval, storage=memory)
        if family == 'paper':
            ledger.settle(family, {'trade_id': 'SYNTHETIC-FILL', 'ticker': 'TEST', 'side': 'BUY',
                                  'quantity': 2, 'price': 100, 'currency': 'NOK', 'observed_at': at,
                                  'source': 'TEST ONLY', 'at': at, 'fee': 2, 'cost_currency': 'NOK',
                                  'cost_components': {'brokerage_nok': 2, 'fx_cost_nok': 0, 'other_nok': 0},
                                  'cost_source_ref': 'TEST ONLY'}, storage=memory)
        bundle['accounts'][family] = deepcopy(memory.accounts[ledger.key(family)])
        record = {'grant': grant, 'approval_sha256': digest(approval), 'transitions': []}
        control._transition(record, 'RUNNING', 'ISOLATED TEST', 'FIXTURE', at)
        controls[family] = record
        routes[control.route_key(family)] = {'period_id': period, 'family': family,
                                           'deployment_id': control.installation(), 'grant_sha256': digest(grant)}
    bundle['opening_sha256s'] = {family: document['opening_sha256']
                                for family, document in bundle['accounts'].items()}
    bundle['preparation_sha256'] = digest({key: value for key, value in bundle.items() if key != 'accounts'})
    bundle['production_controls'] = controls
    restart.verify_bundle(bundle)
    pg.write_json(restart._key(period), bundle)
    pg.write_json_documents({**routes,
                             audit.LEARNING_STATE: {'worker_exit': 'EXITED'},
                             audit.LEARNING_PREFIX + 'intake_journal.json': {'status': 'OBSERVED_NOK_JOURNAL'},
                             audit.LEARNING_PREFIX + 'prospective.json': {'days': [], 'observed': 0}})
    return pg, bundle


def raw_hashes(storage):
    with storage._conn() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT name,encode(sha256(convert_to(payload,'UTF8')),'hex') FROM app_kv_store ORDER BY name")
        return dict(cursor.fetchall())


@pytest.mark.parametrize('archived', [False, True])
def test_all_three_signed_journals_verified_once_with_no_side_effects(approved, monkeypatch, archived):
    pg, bundle = approved
    if archived:
        from services import restart_payload_archive
        with pg._conn() as connection, connection.cursor() as cursor:
            encoded, _ = restart_payload_archive.encode_document(cursor, restart._key(bundle['period_id']), bundle)
            cursor.execute('UPDATE app_kv_store SET payload=%s WHERE name=%s',
                           (encoded, restart._key(bundle['period_id'])))
    before = raw_hashes(pg)
    expected = {name: value for name, value in before.items() if name.startswith(audit.LEARNING_PREFIX)}
    verified = []
    original_verify = ledger.verify
    def observe(document, **kwargs):
        verified.append(document['family'])
        return original_verify(document, **kwargs)
    monkeypatch.setattr(ledger, 'verify', observe)
    original_import = builtins.__import__
    def safe_import(name, *args, **kwargs):
        forbidden = ('scheduled_runner', 'learning_worker_scheduler', 'tools.learning_shadow_worker',
                     'services.notification_service', 'services.history_research_notifications')
        assert name not in forbidden, 'Contract reader must not import a scheduler or notification sender'
        return original_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', safe_import)
    connections = []
    original_connection = pg._conn
    def connect():
        value = original_connection()
        connections.append(value)
        return value
    monkeypatch.setattr(pg, '_conn', connect)
    result = audit.audit_production_contracts(pg, expected_learning_hashes=expected)
    assert result['status'] == 'AUDITED', result
    assert len(connections) == 1 and connections[0].closed
    assert sorted(verified) == sorted(restart.CAPITALS)
    assert len(result['bundles']) == 1 and result['bundles'][0]['families_verified'] == 3
    assert {row['family']: row['event_count'] for row in result['families']} == {'paper': 3, 'autonomy': 2, 'super_portfolio': 2}
    assert result['learning2']['rows'] == 3 and result['learning2']['baseline_matches']
    assert not result['learning2']['active_campaign_present']
    assert not result['learning2']['running_checkpoint_present']
    assert raw_hashes(pg) == before
    assert 'SYNTHETIC SIGNED FIXTURE' not in json.dumps(result)
    assert 'synthetic-contract' not in json.dumps(result)


@pytest.mark.parametrize('statement', [
    "INSERT INTO app_kv_store(name,payload,updated_at) VALUES('forbidden','{}','now')",
    "UPDATE app_kv_store SET payload='{}'", 'DELETE FROM app_kv_store',
    'CREATE TABLE forbidden_contract_write(id integer)',
])
def test_postgres_rejects_every_persistent_write_in_audit_session(pg, statement):
    import psycopg2.errors
    before = raw_hashes(pg)
    with audit.readonly_snapshot(pg) as view:
        with pytest.raises(psycopg2.errors.ReadOnlySqlTransaction):
            with view.connection.cursor() as cursor:
                cursor.execute(statement)
        with pytest.raises(RuntimeError, match='another database connection'):
            view._conn()
        with pytest.raises(RuntimeError, match='mutations'):
            view.write_json('forbidden', {})
    assert raw_hashes(pg) == before


@pytest.mark.parametrize('damage', ['certificate', 'installation', 'signature', 'journal', 'route', 'missing_route', 'learning'])
def test_damaged_trust_journal_route_or_learning_baseline_fails_closed(approved, monkeypatch, damage):
    pg, bundle = approved
    expected = {name: value for name, value in raw_hashes(pg).items() if name.startswith(audit.LEARNING_PREFIX)}
    if damage == 'certificate':
        monkeypatch.setenv('NOK_APPROVAL_CERT_SHA256', '0'*64)
    elif damage == 'installation':
        monkeypatch.setenv('NOK_DEPLOYMENT_ID', 'ANOTHER INSTALLATION')
    elif damage in ('signature', 'journal'):
        if damage == 'signature':
            bundle['production_controls']['paper']['grant']['signature'] = 'AAAA'
        else:
            bundle['accounts']['paper']['events'][-1]['hash'] = '0'*64
        pg.write_json(restart._key(bundle['period_id']), bundle)
    elif damage == 'route':
        key = control.route_key('autonomy')
        pg.write_json(key, {**pg.read_json(key), 'grant_sha256': '0'*64})
    elif damage == 'missing_route':
        with pg._conn() as connection, connection.cursor() as cursor:
            cursor.execute('DELETE FROM app_kv_store WHERE name=%s', (control.route_key('super_portfolio'),))
    else:
        pg.write_json(audit.LEARNING_STATE, {'worker_exit': 'CHANGED'})
    before = raw_hashes(pg)
    result = audit.audit_production_contracts(pg, expected_learning_hashes=expected)
    assert result['status'] == 'BLOCKED' and result['failure']
    assert raw_hashes(pg) == before
    assert set(result['failure']) == {'stage', 'reason_type'}


@pytest.mark.parametrize('kind', ['campaign', 'job'])
@pytest.mark.parametrize('commit', ['current-test-commit', 'different-test-commit', None])
def test_active_learning_binding_is_not_relabelled_or_ignored(approved, monkeypatch, kind, commit):
    pg, _ = approved
    if commit is None:
        monkeypatch.delenv('RENDER_GIT_COMMIT')
        monkeypatch.delenv('GIT_COMMIT', raising=False)
        monkeypatch.delenv('SOURCE_COMMIT', raising=False)
    strategy = 'autonomy_main@1.1.0:' + (commit or 'unknown')
    key, value = ((audit.LEARNING_INDEX, {'campaign': {'strategy_id': strategy}}) if kind == 'campaign'
                  else (audit.LEARNING_STATE, {'job': {'status': 'RUNNING', 'strategy_id': strategy}}))
    pg.write_json(key, value)
    before = raw_hashes(pg)
    # The candidate's real runtime identity is unchanged except in the unknown case.
    result = audit.audit_production_contracts(pg)
    assert result['status'] == ('AUDITED' if commit == 'current-test-commit' else 'BLOCKED')
    assert raw_hashes(pg) == before


def test_cleanup_failure_cannot_leave_a_successful_audit(approved, monkeypatch):
    pg, _ = approved
    original = pg._conn
    class Connection:
        def __init__(self): self.real = original()
        def __getattr__(self, key): return getattr(self.real, key)
        def rollback(self): raise RuntimeError('Injected cleanup failure')
    monkeypatch.setattr(pg, '_conn', Connection)
    result = audit.audit_production_contracts(pg)
    assert result['status'] == 'BLOCKED' and result['failure']['reason_type'] == 'RuntimeError'


@pytest.mark.parametrize('status', ['PAUSED', 'INVALID_STATUS'])
def test_paused_account_is_read_without_resume_and_unknown_control_status_blocks(approved, status):
    pg, bundle = approved
    control._transition(bundle['production_controls']['autonomy'], status, 'ISOLATED TEST',
                        'FIXTURE CONTROL', '2026-12-02T09:00:00+00:00')
    pg.write_json(restart._key(bundle['period_id']), bundle)
    before = raw_hashes(pg)
    result = audit.audit_production_contracts(pg)
    assert result['status'] == ('AUDITED' if status == 'PAUSED' else 'BLOCKED')
    if status == 'PAUSED':
        row = next(item for item in result['families'] if item['family'] == 'autonomy')
        assert row['status'] == 'PAUSED' and row['control_event_count'] == 2
    else:
        assert 'INVALID_STATUS' not in json.dumps(result)
    assert raw_hashes(pg) == before


def test_unknown_strategy_version_with_same_commit_does_not_pass(approved):
    pg, _ = approved
    pg.write_json(audit.LEARNING_INDEX, {'campaign': {'strategy_id': 'different-strategy:current-test-commit'}})
    result = audit.audit_production_contracts(pg)
    assert result['status'] == 'BLOCKED'
    assert result['learning2']['campaign_strategy_matches_runtime'] is False


def test_unknown_runtime_literal_cannot_validate_active_learning(approved, monkeypatch):
    from app_version import AUTONOMY_STRATEGY_VERSION_ID
    pg, _ = approved
    monkeypatch.setenv('RENDER_GIT_COMMIT', 'ukjent')
    pg.write_json(audit.LEARNING_INDEX, {'campaign': {'strategy_id': AUTONOMY_STRATEGY_VERSION_ID + ':ukjent'}})
    assert audit.audit_production_contracts(pg)['status'] == 'BLOCKED'


def test_metadata_limit_never_reports_a_partial_namespace_as_audited(approved, monkeypatch):
    pg, _ = approved
    monkeypatch.setattr(audit, 'MAX_LEARNING_METADATA_ROWS', 2)
    result = audit.audit_production_contracts(pg)
    assert result['status'] == 'BLOCKED'
    assert result['failure'] == {'stage': 'LEARNING_PRESERVATION', 'reason_type': 'TimeoutError'}


def test_fixed_learning_paths_match_the_actual_loader_contract():
    root = Path(__file__).resolve().parents[1]
    def assignment(filename, variable):
        tree = ast.parse((root/filename).read_text())
        return next(node.value for node in tree.body if isinstance(node, ast.Assign)
                    and any(isinstance(target, ast.Name) and target.id == variable for target in node.targets))
    assert ast.literal_eval(assignment('learning_weekly_runtime.py', 'ROOT')) == audit.LEARNING_PREFIX
    expression = assignment('learning_source_intake.py', 'INDEX')
    assert isinstance(expression, ast.BinOp) and isinstance(expression.left, ast.Name) and expression.left.id == 'ROOT'
    assert audit.LEARNING_PREFIX + ast.literal_eval(expression.right) == audit.LEARNING_INDEX
