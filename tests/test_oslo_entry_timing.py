from datetime import date, datetime, timedelta, timezone

import pytest

from services import oslo_entry_timing as timing
from services.learning_cost_reference import DEFINITION_KEY, KEY as COST_KEY, _definition, make_contract
from services.learning_signal_measurement import RETURN_BASIS
from test_revision_trade_postgres import pg


SIGNAL = datetime(2026, 12, 23, 16, tzinfo=timezone.utc)


def _candidate(ticker, *, mic='XOSL'):
    return {'ticker': ticker, 'exchange_mic': mic, 'autonomy_outcome_code': 'KJØPSKANDIDAT',
            'portfolio_action': 'BUY', 'valid_for_decision': True, 'evidence_valid_for_decision': True,
            'final_decision_ready': True}


def _report(monkeypatch, rows, *, identifier='MI-OSLO', signal=SIGNAL):
    import candidate_actionability as actionability

    monkeypatch.setattr(actionability, 'load_passports', lambda: {})
    run = {'run_id': identifier, 'created_at': (signal - timedelta(minutes=10)).isoformat(),
           'signal_available_at': signal.isoformat(), 'markets': ['NORGE'], 'trigger': 'SCHEDULED',
           'final_release_gate': {'ok': True}, 'candidates': rows}
    actionability.build_actionability(run)
    return run


def _data():
    prior, future = timing._window(SIGNAL)
    before = [date.fromisoformat(row[0]) for row in prior]
    after = [date.fromisoformat(row[0]) for row in future]
    series = {ticker: {day: (100, 102, 98, 100, 100) for day in before}
              for ticker in ('WAIT.OL', 'RISE.OL', 'EVEN.OL')}
    for i, day in enumerate(after):
        series['WAIT.OL'][day] = ((110, 112, 100, 108, 108) if i == 0 else
                                  (103, 112, 98, 100 if i < 19 else 110, 100 if i < 19 else 110))
        series['RISE.OL'][day] = (110, 135, 108, 130, 130)
        series['EVEN.OL'][day] = (103, 108, 101, 106, 106)
    return series, after, future[-1][2] + timing.PUBLICATION


def _providers(series, *, wrong_open=False):
    def primary(market, ticker, days):
        assert market == 'NORGE'
        return ticker, 'https://prices.example/' + ticker, {day: series[ticker][day] for day in days}

    def alternate(tickers, start):
        return {ticker: [{'date': day.isoformat(), 'raw_open': quote[0] + (1 if wrong_open else 0),
                          'open': quote[0], 'raw_close': quote[3], 'close': quote[4],
                          'source_ticker': ticker, 'return_basis': RETURN_BASIS}
                         for day, quote in series[ticker].items() if day.isoformat() >= start] for ticker in tickers}
    return primary, alternate


def test_final_report_to_postgres_to_independent_costed_outcomes(pg, monkeypatch):
    from services.shadow_daily_guard import _message

    report = _report(monkeypatch, [_candidate(ticker) for ticker in ('WAIT.OL', 'RISE.OL', 'EVEN.OL')]
                     + [_candidate('GROWTH.OL', mic='MERK')])
    report['candidates'][0]['trend_receipt'] = {
        'times_seen': 3, 'first_discovered_at': (SIGNAL - timedelta(days=2)).isoformat()}
    assert timing.register({**report, 'final_release_gate': {}}, storage=pg, now=SIGNAL)['status'] == 'SKIPPED_NON_FINAL_REPORT'
    capture = timing.register(report, storage=pg, now=SIGNAL)
    assert (capture['registered'], capture['excluded_listing']) == (3, 1)
    assert timing.register(report, storage=pg, now=SIGNAL)['status'] == 'ALREADY_REGISTERED'
    repeat = _report(monkeypatch, [_candidate('WAIT.OL')], identifier='MI-REPEAT', signal=SIGNAL + timedelta(hours=1))
    assert timing.register(repeat, storage=pg, now=SIGNAL + timedelta(hours=1))['overlapping'] == 1
    series, days, ready = _data()
    assert days[0] == date(2026, 12, 28) and days[-1] == date(2027, 1, 26)
    start = SIGNAL - timedelta(days=1)
    pg.write_json(COST_KEY, make_contract(at=start, commit='a' * 40))
    pg.write_json(DEFINITION_KEY, _definition('a' * 40))
    primary, alternate = _providers(series)
    first_open = timing.advance(pg, now=SIGNAL + timedelta(hours=1), prices=primary, alternate=alternate)
    assert first_open['prepared'] == 2
    prepared = timing.advance(pg, now=SIGNAL + timedelta(hours=2), prices=primary, alternate=alternate)
    assert prepared['prepared'] == 3 and prepared['verified'] == 0
    state = pg.read_json(timing.KEY)
    assert timing.summarize(state, now=ready - timedelta(seconds=1))['waiting'] == 3
    sample = next(iter(state['opportunities'].values()))
    with pytest.raises(ValueError, match='twentieth session'):
        timing.measure(sample, now=ready - timedelta(seconds=1), contract=None, prices=primary, alternate=alternate)
    old_plan = sample['opening_plan']
    assert datetime.fromisoformat(old_plan['captured_at']) < datetime.fromisoformat(sample['entry_at'])
    no_plan = {**sample, 'opening_plan': None}
    with pytest.raises(timing.Unavailable, match='LIMIT_NOT_FROZEN_BEFORE_OPEN'):
        timing.measure(no_plan, now=ready, contract=None, prices=primary, alternate=alternate)

    def revised(market, ticker, dates):
        symbol, url, quotes = primary(market, ticker, dates)
        opening, high, low, close, adj = quotes[dates[1]]
        quotes[dates[1]] = opening, high + 15, low, close, adj
        return symbol, url, quotes

    with pytest.raises(timing.Inconsistent, match='PREOPEN_PRICE_BASIS_REVISED'):
        timing.measure(sample, now=ready, contract=pg.read_json(COST_KEY), prices=revised, alternate=alternate)

    _, mismatched = _providers(series, wrong_open=True)
    for _ in range(3):
        incomplete = timing.advance(pg, now=ready, prices=primary, alternate=mismatched)
    assert incomplete['verified'] == 0
    assert incomplete['problems'] == {'INDEPENDENT_ENDPOINT_PRICE_DISAGREEMENT': 3}
    for _ in range(3):
        result = timing.advance(pg, now=ready + timing.RETRY, prices=primary, alternate=alternate)
    assert result['verified'] == 3 and result['due_without_result'] == 0
    assert result['changed_entries'] == 2 and result['missed_gains'] == 1
    assert result['candidate_to_signal_count'] == 1 and result['candidate_to_signal_hours'] == 48
    saved = {row['ticker']: row['result'] for row in pg.read_json(timing.KEY)['opportunities'].values()}
    assert saved['WAIT.OL']['opening_limit'] == 106
    assert saved['WAIT.OL']['limit_rule']['entry_date'] == days[1].isoformat()
    assert saved['WAIT.OL']['baseline']['net_pct'] == pytest.approx(-.3992)
    assert saved['WAIT.OL']['limit_rule']['net_pct'] == pytest.approx(6.3698, abs=.002)
    assert saved['WAIT.OL']['limit_rule']['drawdown_pct'] < 0
    assert saved['RISE.OL']['limit_rule'] == {'entry_date': None, 'net_pct': 0.0, 'drawdown_pct': 0.0}
    assert saved['EVEN.OL']['baseline'] == saved['EVEN.OL']['limit_rule']
    assert '3/3 verifisert' in _message({'failures': [], 'oslo_entry_timing': result})
    assert 'Tapte oppganger 1' in _message({'failures': [], 'oslo_entry_timing': result})


def test_late_and_undocumented_signals_are_counted_and_excluded(pg, monkeypatch):
    rows = [_candidate('LATE.OL'), _candidate('UNCERTAIN.OL')]
    report = _report(monkeypatch, rows)
    blocked = _report(monkeypatch, [_candidate('BLOCKED.OL')], identifier='MI-BLOCKED')
    blocked['candidate_actionability']['buy_ready_count'] = 0
    assert timing.register(blocked, storage=pg, now=SIGNAL)['status'] == 'BLOCKED_REPORT_DATA'
    rows[1]['actionability']['receipt_sha256'] = 'different'
    _, future = timing._window(SIGNAL)
    capture = timing.register(report, storage=pg, now=future[0][1])
    assert capture['registered'] == 0 and capture['late'] == 1 and capture['excluded_evidence'] == 1
    assert not pg.read_json(timing.KEY)['opportunities']


def test_real_provider_probe_never_enters_sample(pg, monkeypatch):
    now = datetime(2026, 12, 26, tzinfo=timezone.utc)
    calendar = timing.sessions('NORGE', '2026-09-01', '2026-12-26')
    history = {date.fromisoformat(row[0]): (100, 102, 98, 100, 100) for row in calendar}
    primary, alternate = _providers({'EQNR.OL': history})
    result = timing.advance(pg, now=now, prices=primary, alternate=alternate)
    assert result['source_probe']['status'] == 'VERIFIED'
    assert result['source_probe']['complete_bars'] == 41
    assert result['registered'] == result['verified'] == 0
