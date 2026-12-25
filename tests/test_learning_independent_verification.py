from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json

import pytest

from services import learning_independent_verification as checks
from test_revision_trade_postgres import pg


AT = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
SIGNAL = '2026-12-14T22:00:00+00:00'
DAYS = ['2026-12-15', '2026-12-16', '2026-12-17', '2026-12-18', '2026-12-21']


def _reports(symbol, path, **params):
    # Fixed Nasdaq OHLC sample from 2026-12-15 to 2026-12-21.
    opening, closing = {'AAPL': ('332.21', '342.01'), 'PLTR': ('179.81', '207.04')}[symbol]
    if path == 'dividends':
        return {'exDividendDate': 'N/A', 'dividends': {'rows': []}}
    return {'symbol': symbol, 'tradesTable': {'rows': [
        {'date': '12/' + day[-2:] + '/2026', 'open': '$' + opening, 'close': '$' + closing}
        for day in reversed(DAYS)
    ]}}


def test_independent_exchange_window_and_dividends(monkeypatch):
    dates, opening, closing = checks.trading_window(checks._time(SIGNAL), '5')
    assert [d.isoformat() for d in dates] == DAYS
    assert opening.isoformat() == '2026-12-15T14:30:00+00:00'
    assert closing.isoformat() == '2026-12-21T21:00:00+00:00'

    def provider(symbol, path, **kwargs):
        if path == 'dividends':
            return {'exDividendDate': '12/18/2026', 'dividends': {'rows': [
                {'exOrEffDate': '12/18/2026', 'amount': '$1', 'currency': 'USD', 'type': 'Cash'}
            ]}}
        return _reports(symbol, path, **kwargs)

    monkeypatch.setattr(checks, '_nasdaq', provider)
    evidence = checks.nasdaq_return('AAPL', dates)
    # Return based on independently specified expected reinvestment arithmetic.
    assert float(evidence['return_pct']) == pytest.approx(3.25183593)
    assert evidence['dividends'] == {'2026-12-18': '1'}
    with pytest.raises(checks.Unavailable, match='NASDAQ_SESSION_GAP'):
        checks.nasdaq_return('AAPL', dates[1:])


def test_nasdaq_rejects_a_different_symbol(monkeypatch):
    monkeypatch.setattr(checks, '_nasdaq', lambda *args, **kwargs: {'symbol': 'MSFT'})
    with pytest.raises(checks.Inconsistent, match='NASDAQ_SYMBOL_MISMATCH'):
        checks.nasdaq_return('AAPL', [date(2026, 12, 15)])


def test_report_to_postgres_to_separate_price_source(pg, monkeypatch, tmp_path):
    import durable_runtime
    import learning_observation_engine as engine
    from services import storage_service
    from services.learning_signal_measurement import RETURN_BASIS

    monkeypatch.setattr(durable_runtime, 'get_storage_service', lambda: pg)
    monkeypatch.setattr(storage_service, 'get_storage_service', lambda: pg)
    monkeypatch.setattr(durable_runtime, 'mirror_json', lambda *args: None)
    for name in ('OBSERVATIONS_PATH', 'STATE_PATH', 'AUDIT_PATH'):
        monkeypatch.setattr(engine, name, tmp_path / name)
    monkeypatch.setattr(checks, '_nasdaq', _reports)

    report = {'run_id': 'VERIFY-US-REPORT', 'created_at': '2026-12-14T21:55:00+00:00',
              'signal_available_at': SIGNAL, 'candidates': [
        {'ticker': 'AAPL', 'market': 'USA', 'sector': 'Technology', 'investment_score': 91,
         'autonomy_outcome_code': 'KJØPSKANDIDAT', 'raw': {'last_price': 330, 'currency': 'USD'}},
        {'ticker': 'PLTR', 'market': 'USA', 'sector': 'Technology', 'investment_score': 68,
         'autonomy_outcome_code': 'OBSERVE', 'raw': {'last_price': 179, 'currency': 'USD'}},
        {'ticker': 'JPM', 'market': 'USA', 'sector': 'Financial', 'investment_score': 67,
         'autonomy_outcome_code': 'OBSERVE', 'raw': {'last_price': 200, 'currency': 'USD'}},
    ]}
    assert engine.register_report_observations(report, now=checks._time(SIGNAL))['created_by_group']['MATCHED_CONTROL'] == 1
    waiting = checks.verify(pg, now=AT)
    assert waiting['status'] == 'NO_MATURE_PAIR_OR_OBSERVATION'
    first_pair, = waiting['prospective_20d_progress']
    assert first_pair['status'] == 'WAITING_FOR_20D_CLOSE'
    assert first_pair['registered_at'] == [SIGNAL, SIGNAL]
    assert first_pair['candidate'] == 'AAPL' and first_pair['control'] == 'PLTR'
    assert first_pair['entry_date'] == DAYS[0]
    assert first_pair['outcome_date'] == '2027-01-13'

    # The production calculation's input is a separate fixture from the Nasdaq wire fixture.
    primary = {}
    for ticker, opening, closing, adjusted in [
        ('AAPL', 332.21, 342.01, .997), ('PLTR', 179.81, 207.04, 1), ('^SP500TR', 100., 102., 1)
    ]:
        primary[ticker] = [{'date': day, 'raw_open': opening, 'open': opening * adjusted,
                            'close': closing * adjusted, 'return_basis': RETURN_BASIS,
                            'source_ticker': ticker} for day in DAYS]
    engine.evaluate_observations(lambda *args: primary, now=AT)
    stored = pg.read_json(checks.SOURCE)
    receipt = checks.run_due(pg, now=AT)
    assert receipt['status'] == 'PROSPECTIVE_PAIR_GROSS_VERIFIED'
    evidence = receipt['evidence']
    assert evidence['horizon_days'] == 5
    assert evidence['signal_provenance'] == 'IMMUTABLE_SIGNAL_CENSUS_AND_FROZEN_SNAPSHOTS'
    assert [row['ticker'] for row in evidence['instruments']] == ['AAPL', 'PLTR']
    assert float(evidence['independent_pair_difference_pp']) == pytest.approx(-12.193822, abs=.000001)
    assert evidence['cost_status'].startswith('NET_NOK_REQUIRES')
    assert checks.run_due(pg, now=AT + timedelta(hours=1)) == {'status': 'NOT_DUE'}
    assert pg.read_json(checks.SOURCE) == stored

    wrong_price = deepcopy(stored)
    reading = wrong_price[0]['horizon_measurements']['5']
    # Make the stored calculation self-consistent while changing the actual market price.
    reading['return_pct'] += 2
    reading['price'] += 2
    reading['source_basis']['stock_adjusted_exit_close'] += reading['source_basis']['stock_adjusted_entry_open'] * .02
    pg.write_json(checks.SOURCE, wrong_price)
    assert checks.verify(pg, now=AT)['status'] == 'PRICE_OR_RETURN_DISAGREEMENT'

    wrong_date = deepcopy(stored)
    wrong_date[0]['horizon_measurements']['5']['market_date'] = '2026-12-18'
    pg.write_json(checks.SOURCE, wrong_date)
    assert checks.verify(pg, now=AT)['evidence']['reason'] == 'APP_HORIZON_OR_TIME_MISMATCH'

    too_late = deepcopy(stored)
    next(row for row in too_late if row['ticker'] == 'PLTR')['registered_at'] = '2026-12-15T14:31:00+00:00'
    pg.write_json(checks.SOURCE, too_late)
    late = checks.verify(pg, now=AT)
    assert late['evidence']['reason'] == 'PAIR_NOT_REGISTERED_BEFORE_ENTRY'
    assert late['prospective_20d_progress'][0]['reason'] == 'PAIR_NOT_REGISTERED_BEFORE_ENTRY'

    unlinked = deepcopy(stored)
    next(row for row in unlinked if row['ticker'] == 'PLTR').pop('matched_observation_id')
    pg.write_json(checks.SOURCE, unlinked)
    replay = checks.verify(pg, now=AT)
    assert replay['status'] == 'HISTORICAL_PAIR_GROSS_VERIFIED'
    assert replay['prospective_pairs'] == 0
    assert pg.read_json(checks.SOURCE) == unlinked
    assert json.loads(json.dumps(receipt)) == receipt

    dates, _, closing = checks.trading_window(checks._time(SIGNAL), '20')
    audit_at = closing + timedelta(days=1)
    pg.write_json(checks.SOURCE, stored)
    overdue = checks._pair_progress(pg, checks._options(stored)[0], now=audit_at, calendar=checks.trading_window)
    assert overdue[0]['status'] == 'OVERDUE_20D_READING'
    complete_series = {ticker: [{**rows[0], 'date': day.isoformat()} for day in dates]
                       for ticker, rows in primary.items()}
    engine.evaluate_observations(lambda *args: complete_series, now=audit_at)
    external = {'AAPL': {'entry': '332.21', 'return_pct': '2.949941302188375'},
                'PLTR': {'entry': '179.81', 'return_pct': '15.143763972026027'}}
    monday = audit_at + timedelta(days=(7 - audit_at.weekday()) % 7)
    with monkeypatch.context() as ctx:
        original_verify = checks.verify
        ctx.setattr(checks, 'verify', lambda storage, now: original_verify(
            storage, now=now, prices=lambda ticker, _: external[ticker]))
        complete = checks.run_due(pg, now=monday)
        assert complete['status'] == 'PROSPECTIVE_PAIR_GROSS_VERIFIED'
        assert complete['evidence']['horizon_days'] == 20
        assert pg.read_json(checks.KEY)['first_verified_20d']['evidence'] == complete['evidence']


def test_nordic_ohlc_and_adjusted_prices_from_independent_source(monkeypatch):
    page = """<link rel="canonical" href="https://stockanalysis.com/quote/osl/EQNR/history/">
    <a>S&amp;P Global Market Intelligence</a><div>Currency is NOK</div>
    <table><thead><tr><th>Date</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Adj. Close</th></tr></thead>
    <tbody><tr><td>Dec 15, 2026</td><td>368.70</td><td>369.70</td><td>359.20</td><td>362.20</td><td>362.20</td></tr>
    <tr><td>Dec 16, 2026</td><td>360.10</td><td>364.30</td><td>358.40</td><td>359.10</td><td>359.10</td></tr></tbody></table>"""
    monkeypatch.setattr(checks, '_stock_analysis_page', lambda url: page)
    days = [date(2026, 12, 15), date(2026, 12, 16)]
    outcome = checks.nordic_return('NORGE', 'EQNR.OL', days)
    assert outcome['entry'] == '368.70'
    assert float(outcome['return_pct']) == pytest.approx(-2.60374288)
    with pytest.raises(checks.Inconsistent, match='NORDIC_PROVIDER_SYMBOL_MISMATCH'):
        checks.nordic_return('NORGE', 'DNB.OL', days)
    with pytest.raises(checks.Unavailable, match='NORDIC_SESSION_GAP'):
        checks.nordic_return('NORGE', 'EQNR.OL', [*days, date(2026, 12, 17)])


def test_nok_model_costs_have_independent_arithmetic():
    from services.learning_cost_reference import KEY, DEFINITION_KEY, _definition, make_contract

    start = datetime(2026, 12, 15, 8, tzinfo=timezone.utc)
    prior = start - timedelta(days=1)
    commit = 'a' * 40
    contract = make_contract(at=prior, commit=commit)
    documents = {KEY: contract, DEFINITION_KEY: _definition(commit)}

    class Store:
        read_json = staticmethod(documents.get)

    costed = {'cost_reference': {'status': 'COSTED_REFERENCE_AVAILABLE', 'currency': 'NOK',
                                 'contract_sha256': contract['sha256'],
                                 'entry_gross_nok': 100, 'exit_gross_nok': 110,
                                 'entry_cost_nok': .2, 'exit_cost_nok': .22,
                                 'model_return_after_costs_pct': 9.5609}}
    assert checks._nok_costs(Store(), [costed], ['10'], start)['status'] == 'MODEL_COSTS_VERIFIED'
    costed['cost_reference']['exit_cost_nok'] = .51
    assert checks._nok_costs(Store(), [costed], ['10'], start)['status'] == 'MODEL_COSTS_DISAGREE'
    assert checks._nok_costs(Store(), [costed], ['10'], prior)['status'] == 'NO_APPROVED_PRE_ENTRY_COST_CONTRACT'
