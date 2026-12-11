from unittest.mock import MagicMock

import pytest

from tools.phase2_storage_worker import validate_target


def test_operator_requires_exact_host_database_and_target():
    validate_target('postgresql://user:secret@test-host/test_copy','test-host','test_copy','isolated-restore')
    with pytest.raises(ValueError,match='identity'):
        validate_target('postgresql://user:secret@production/test_copy','test-host','test_copy','isolated-restore')
    with pytest.raises(ValueError,match='identity'):
        validate_target('postgresql://user:secret@test-host/live_db','test-host','test_copy','isolated-restore')
    with pytest.raises(ValueError,match='production database'):
        validate_target('postgresql://user:secret@prod/aksje_paper_db','prod','aksje_paper_db','isolated-restore')
    with pytest.raises(ValueError,match='Choose'):
        validate_target('postgresql://user:secret@test-host/test_copy','test-host','test_copy','production-write')
    with pytest.raises(ValueError,match='registered production instance'):
        validate_target('postgresql://test@test-host/test_copy','test-host','test_copy','production-maintenance')


@pytest.mark.parametrize('target,host,database,timeout', [
    ('isolated-restore', 'test-host', 'test_copy', 120),
    ('production-maintenance', 'dpg-d7p6hvn7f7vs73dlgd40-a', 'aksje_paper_db', 120),
    ('production-read-only', 'dpg-d7p6hvn7f7vs73dlgd40-a', 'aksje_paper_db', 5),
    ('production-read-only', 'test-host', 'test_copy', 5),
])
def test_repository_audit_timeout_respects_operator_policy(monkeypatch, target, host, database, timeout):
    from tools import audit_repository_duplicates as auditor
    from tools import phase2_storage_worker as worker

    for name, value in {
        'PHASE2_ACTION': 'audit-repositories', 'PHASE2_TARGET': target,
        'PHASE2_EXPECTED_HOST': host, 'PHASE2_EXPECTED_DATABASE': database,
        'DATABASE_URL': f'postgresql://test@{host}/{database}', 'PHASE2_SCOPE': 'all',
    }.items():
        monkeypatch.setenv(name, value)
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value.fetchone.return_value = (database,)
    storage_factory = MagicMock()
    storage_factory.return_value._conn.return_value = connection
    audit = MagicMock(return_value=[{'status': 'AUDITED'}] * 7)
    monkeypatch.setattr(worker, 'StorageService', storage_factory)
    monkeypatch.setattr(worker, 'emit', MagicMock())
    monkeypatch.setattr(auditor, 'audit_all', audit)

    assert worker.main() == 0
    storage_factory.assert_called_once_with(mode='postgres', allow_local_fallback=False, initialize_schema=False)
    connection.set_session.assert_called_once_with(readonly=True)
    connection.close.assert_called_once_with()
    audit.assert_called_once()
    assert len(audit.call_args.args[1]) == 7
    assert audit.call_args.kwargs['statement_timeout_seconds'] == timeout
