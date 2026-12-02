from strategy_history_worker import simulate, STOPS, HOLDS

def test_grid_dimensions():
    assert len(STOPS) * len(HOLDS) == 16

def test_next_open_and_gap_stop():
    rows = [{"date":str(i),"open":100.0,"low":100.0,"close":100.0} for i in range(10)]
    rows[1].update(open=110.0, low=110.0)  # no entry-day stop in this gap scenario
    rows[2].update(open=98.0,low=97.0,close=99.0)
    assert simulate(rows, 5.0, 5)[0] < -10

def test_insufficient_history():
    assert simulate([{"open":100,"close":100}], 5, 5) == []


def test_finished_history_never_checks_capacity_or_rewrites_terminal_progress(monkeypatch):
    from unittest.mock import Mock
    import strategy_history_worker as worker

    storage = Mock()
    progress = {'status': 'STORAGE_PAUSED', 'reason': 'capacity',
                'completed_tickers': ['A'], 'rejected_tickers': ['B']}
    storage.read_json.side_effect = lambda key, default: (
        {'symbols': ['A', 'B']} if key.endswith('universe.json') else progress.copy())
    monkeypatch.setattr(worker, 'get_storage_service', lambda: storage)

    finished = worker.run_once()
    assert finished['status'] == 'COMPLETED' and finished['rejected'] == 1
    assert 'reason' not in finished
    storage.storage_usage_report.assert_not_called()
    storage.write_json.assert_called_once()

    progress = finished
    storage.reset_mock()
    assert worker.run_once() == finished
    storage.storage_usage_report.assert_not_called()
    storage.write_json.assert_not_called()

    storage.read_json.side_effect = lambda key, default: (
        {'symbols': ['A', 'B', 'C']} if key.endswith('universe.json') else progress.copy())
    storage.storage_usage_report.return_value = {'database_bytes': 80, 'capacity_bytes': 100}
    assert worker.run_once()['status'] == 'STORAGE_PAUSED'
    storage.storage_usage_report.assert_called_once()
