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
