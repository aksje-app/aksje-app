from portfolio_history_optimizer import STOPS,HOLDS,optimize
def test_budget_and_no_fake_data():
    assert len(STOPS)*len(HOLDS)==200
    assert optimize([],"AUTONOMY")["status"]=="INSUFFICIENT_HISTORY"
    assert optimize([],"SUPER_PORTFOLIO")["status"]=="INSUFFICIENT_HISTORY"
def test_no_invalid_portfolio():
    import pytest
    with pytest.raises(ValueError):optimize([],"SUPERFUND")


def test_finished_optimizer_preserves_timestamp_and_writes_nothing(monkeypatch):
    from unittest.mock import Mock
    import portfolio_history_optimizer as optimizer

    storage = Mock()
    state = {'method_version': optimizer.METHOD_VERSION, 'status': 'COMPLETE_RESEARCH_PASS',
             'completed_tickers': ['A'], 'rejected_tickers': [], 'aggregated_tickers': ['A'],
             'total': 1, 'processed': 1, 'failed': 0, 'updated_at': '2026-11-28T00:00:00+00:00'}
    storage.read_json.side_effect = lambda key, default: (
        state if key.endswith('optimization_progress.json') else {'completed_tickers': ['A']})
    monkeypatch.setattr(optimizer, 'get_storage_service', lambda: storage)

    result = optimizer.run_once()
    assert result['updated_at'] == state['updated_at']
    assert result['status'] == 'COMPLETE_RESEARCH_PASS'
    storage.write_json.assert_not_called()
