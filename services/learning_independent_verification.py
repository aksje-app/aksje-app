"""Independent verification of stored Shadow pairs. No trade or cohort writes."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from services.learning_measurement_audit import DAYS, OSLO
from services.learning_outcome_integrity import SOURCE
from services.learning_signal_coverage import PREFIX as SIGNAL_REPORTS

KEY = 'controlled_learning/independent_verification.json'
PROVIDER = 'Nasdaq historical trades and dividend history'
NORDIC_PROVIDER = 'S&P Global Market Intelligence via Stock Analysis'
BASE = 'https://api.nasdaq.com/api/quote/'
NORDIC = {'NORGE': ('osl', 'XOSL', '.OL', 'NOK'), 'SVERIGE': ('sto', 'XSTO', '.ST', 'SEK')}
CURRENCIES = {'USA': 'USD', **{market: info[3] for market, info in NORDIC.items()}}
METHOD = 'INDEPENDENT_MARKET_PRICE_CHECK_V2'
POLICY = 'NEXT_COMMON_OPEN_ADJUSTED_PROXY_V2'
BASIS = 'PROVIDER_ADJUSTED_TOTAL_RETURN_PROXY_V1'
RETURN_TOLERANCE_PP = Decimal('0.10')
OPEN_TOLERANCE = Decimal('0.01')
HORIZONS = ('20', '5', '1', '60')
MAX_REPORTS = 3
MAX_PAIR_PROGRESS = 8
COMPLETE_SIGNAL_PROVENANCE = 'IMMUTABLE_SIGNAL_CENSUS_AND_FROZEN_SNAPSHOTS'


class Unavailable(Exception):
    """A source gap or a deliberately unsupported case."""


class Inconsistent(ValueError):
    """Evidence directly contradicts the documented test."""


def _date(value):
    return datetime.strptime(value, '%m/%d/%Y').date()


def _time(value):
    value = datetime.fromisoformat(value)
    if value.utcoffset() is None:
        raise Inconsistent('TIMEZONE_MISSING')
    return value.astimezone(timezone.utc)


def _number(value):
    if isinstance(value, bool):
        raise Inconsistent('NON_NUMERIC_VALUE')
    number = Decimal(str(value).strip().replace('$', '').replace(',', ''))
    if not number.is_finite():
        raise Inconsistent('NONFINITE_VALUE')
    return number


def _price(value):
    number = _number(value)
    if not 0 < number < 10**9:
        raise Inconsistent('INVALID_PRICE')
    return number


def _nasdaq(symbol, path, **params):
    import requests

    if not re.fullmatch(r'[A-Z][A-Z0-9.]{0,11}', symbol):
        raise Unavailable('NASDAQ_UNSUPPORTED_SYMBOL')
    try:
        response = requests.get(
            f'{BASE}{symbol}/{path}', params={'assetclass': 'stocks', **params}, timeout=(2, 3),
            headers={'User-Agent': 'Mozilla/5.0', 'Accept': 'application/json',
                     'Origin': 'https://www.nasdaq.com', 'Referer': 'https://www.nasdaq.com/'},
        )
        response.raise_for_status()
        payload = response.json()
        data = payload['data']
        if payload['status']['rCode'] != 200 or not isinstance(data, dict):
            raise Unavailable('NASDAQ_SYMBOL_DATA_UNAVAILABLE')
    except (requests.RequestException, KeyError, TypeError, ValueError) as exc:
        raise Unavailable('NASDAQ_RESPONSE_UNAVAILABLE') from exc
    return data


def nasdaq_return(ticker, days):
    """Compute USD gross return from independently retrieved daily OHLC and cash dividends."""
    # Nasdaq uses a dot for class shares. Reject a response for a different symbol.
    symbol = ticker.replace('-', '.')
    start, end = days[0], days[-1]
    data = _nasdaq(symbol, 'historical', fromdate=start.isoformat(), todate=end.isoformat(), limit=70)
    if data.get('symbol') != symbol:
        raise Inconsistent('NASDAQ_SYMBOL_MISMATCH')
    try:
        prices = {}
        for row in data['tradesTable']['rows']:
            day = _date(row['date'])
            if day in prices:
                raise Inconsistent('DUPLICATE_NASDAQ_DATE')
            prices[day] = (_price(row['open']), _price(row['close']))
        if set(prices) != set(days):
            raise Unavailable('NASDAQ_SESSION_GAP')
        # The same-session open already reflects dividends effective on entry day.
        dividends = _nasdaq(symbol, 'dividends')
        history = dividends['dividends']['rows'] or []
        latest = dividends['exDividendDate']
        dated = [(_date(row['exOrEffDate']), row) for row in history]
        if latest != 'N/A' and not any(day == _date(latest) for day, _ in dated):
            raise Unavailable('NASDAQ_DIVIDEND_HISTORY_INCOMPLETE')
        if (not dated and latest != 'N/A') or (dated and min(day for day, _ in dated) > start
                and any(day > end for day, _ in dated)):
            raise Unavailable('NASDAQ_DIVIDEND_HISTORY_INCOMPLETE')
        cash = {}
        for day, row in dated:
            if start < day <= end:
                if (day not in prices or row.get('currency') != 'USD'
                        or row['type'].strip().casefold() not in {'cash', 'cash dividend'}):
                    raise Unavailable('NASDAQ_CORPORATE_ACTION_UNSUPPORTED')
                cash[day] = cash.get(day, Decimal(0)) + _price(row['amount'])
        factor = prices[end][1] / prices[start][0]
        for prev, day in zip(days, days[1:]):
            if day in cash:
                prev_close = prices[prev][1]
                if cash[day] >= prev_close:
                    raise Unavailable('NASDAQ_CORPORATE_ACTION_UNSUPPORTED')
                factor *= prev_close / (prev_close - cash[day])
        return {'symbol': symbol, 'entry': str(prices[start][0]), 'exit': str(prices[end][1]),
                'dividends': {day.isoformat(): str(value) for day, value in cash.items()},
                'return_pct': str((factor - 1) * 100)}
    except (KeyError, TypeError, InvalidOperation, AttributeError) as exc:
        raise Unavailable('NASDAQ_FIELDS_UNAVAILABLE') from exc


def _stock_analysis_page(url):
    import requests

    try:
        response = requests.get(url, timeout=(2, 4))
        response.raise_for_status()
        if response.url != url:
            raise Inconsistent('NORDIC_PROVIDER_SYMBOL_REDIRECT')
        return response.text
    except requests.RequestException as exc:
        raise Unavailable('NORDIC_PROVIDER_UNAVAILABLE') from exc


def nordic_ohlc(market, ticker, days):
    from bs4 import BeautifulSoup

    exchange, _, suffix, currency = NORDIC[market]
    if not ticker.endswith(suffix):
        raise Inconsistent('NORDIC_TICKER_MARKET_MISMATCH')
    symbol = ticker.removesuffix(suffix).replace('-', '.')
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9.]{0,17}', symbol):
        raise Unavailable('NORDIC_UNSUPPORTED_SYMBOL')
    url = f'https://stockanalysis.com/quote/{exchange}/{symbol}/history/'
    soup = BeautifulSoup(_stock_analysis_page(url), 'html.parser')
    canonical = soup.find('link', rel='canonical')
    if not canonical or canonical.get('href') != url:
        raise Inconsistent('NORDIC_PROVIDER_SYMBOL_MISMATCH')
    if not soup.find('a', string='S&P Global Market Intelligence'):
        raise Unavailable('NORDIC_PROVIDER_PROVENANCE_MISSING')
    currency_tags = soup.find_all(string=re.compile(r'Currency is [A-Z]{3}'))
    if not any(f'Currency is {currency}' in text for text in currency_tags):
        raise Inconsistent('NORDIC_PROVIDER_CURRENCY_MISMATCH')
    table = next((table for table in soup.find_all('table')
                  if [cell.get_text(strip=True) for cell in table.find_all('th')][:6]
                  == ['Date', 'Open', 'High', 'Low', 'Close', 'Adj. Close']), None)
    if table is None:
        raise Unavailable('NORDIC_HISTORY_FIELDS_MISSING')
    quotes = {}
    try:
        for row in table.find_all('tr'):
            fields = [cell.get_text(strip=True) for cell in row.find_all('td')]
            if not fields:
                continue
            day = datetime.strptime(fields[0], '%b %d, %Y').date()
            if day in quotes:
                raise Inconsistent('DUPLICATE_NORDIC_DATE')
            if day in days:
                quotes[day] = tuple(_price(fields[i]) for i in range(1, 6))
    except (IndexError, InvalidOperation) as exc:
        raise Unavailable('NORDIC_HISTORY_FIELDS_MISSING') from exc
    if set(quotes) != set(days):
        raise Unavailable('NORDIC_SESSION_GAP')
    return symbol, url, quotes


def nordic_return(market, ticker, days):
    symbol, url, quotes = nordic_ohlc(market, ticker, days)
    opening, _, _, first_close, first_adjusted = quotes[days[0]]
    _, _, _, closing, last_adjusted = quotes[days[-1]]
    factor = (last_adjusted / first_adjusted) * (first_close / opening)
    return {'symbol': symbol, 'entry': str(opening), 'exit': str(closing), 'source_url': url,
            'first_close': str(first_close), 'first_adjusted_close': str(first_adjusted),
            'last_adjusted_close': str(last_adjusted), 'return_pct': str((factor - 1) * 100)}


def _key(row):
    snapshot = row.get('decision_snapshot') or {}
    return (snapshot.get('source_report_id'), row.get('entry_at'), row.get('market'),
            str(row.get('sector') or '').strip().casefold())


def _options(rows):
    ids = Counter(row.get('observation_id') for row in rows)
    links = Counter(row.get('matched_observation_id') for row in rows if row.get('group') == 'MATCHED_CONTROL')
    groups, singles = defaultdict(list), []
    for row in rows:
        report, signal, market, sector = _key(row)
        if (row.get('measurement_policy') == POLICY and row.get('status') != 'QUARANTINED'
                and row.get('observation_id') and ids[row['observation_id']] == 1 and row.get('ticker')
                and report and signal and market in CURRENCIES):
            singles.append((row,))
            if sector not in {'', 'ukjent', 'unknown', 'n/a'}:
                groups[(report, signal, market, sector)].append(row)
    prospective, replay = [], []
    for (_, _, market, _), cohort in groups.items():
        selected = {row['observation_id']: row for row in cohort if row.get('group') in {'STRICT', 'MODERATE'}}
        for control in cohort:
            link = control.get('matched_observation_id')
            if control.get('group') == 'MATCHED_CONTROL' and link in selected and links[link] == 1:
                target = selected[link]
                if target['ticker'] != control['ticker']:
                    prospective.append((target, control))
        unlinked = sorted((row for row in cohort if row.get('group') in {'MATCHED_CONTROL', 'NEAR_THRESHOLD'}
                           and not row.get('matched_observation_id')), key=lambda row: row['observation_id'])
        for target in selected.values():
            # Pick before consulting prices. This replay never promotes old rows to linked pairs.
            control = next((row for row in unlinked if row['ticker'] != target['ticker']), None)
            if control:
                replay.append((target, control))
    return prospective, replay, singles


def _windows(options):
    for horizon in HORIZONS:
        for pair in sorted(options, key=lambda rows: (rows[0]['entry_at'], rows[0]['observation_id']), reverse=True):
            if (pair[0]['market'] in CURRENCIES
                    and all(horizon in (row.get('horizon_measurements') or {}) for row in pair)):
                yield horizon, pair


def trading_window(signal, horizon, market='USA'):
    # Different calendar interface from the app's pandas_market_calendars path.
    import exchange_calendars as xcals

    calendar = xcals.get_calendar('XNYS' if market == 'USA' else NORDIC[market][1])
    candidates = calendar.sessions_in_range(signal.date(), signal.date() + timedelta(days=110))
    open_sessions = [day for day in candidates if calendar.session_open(day) > signal]
    sessions = open_sessions[:int(horizon)]
    if len(sessions) != int(horizon):
        raise Unavailable('EXCHANGE_CALENDAR_WINDOW_UNAVAILABLE')
    return [day.date() for day in sessions], calendar.session_open(sessions[0]), calendar.session_close(sessions[-1])


def _source_report(storage, rows, signal):
    report_id = _key(rows[0])[0]
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,180}', report_id):
        raise Inconsistent('SOURCE_REPORT_ID_INVALID')
    key = SIGNAL_REPORTS + hashlib.sha256(report_id.encode()).hexdigest() + '.json'
    report = storage.read_json(key, {})
    if not report:
        return 'FROZEN_SIGNAL_SNAPSHOT'
    if report.get('source_report_id') != report_id:
        raise Inconsistent('SOURCE_REPORT_SIGNAL_MISMATCH')
    target = rows[0]
    if target['group'] not in {'STRICT', 'MODERATE'}:
        return 'FROZEN_SIGNAL_SNAPSHOT'
    matches = [row for row in report['signals'] if row.get('ticker') == target['ticker']]
    if (len(matches) != 1 or matches[0].get('group') != target['group']
            or _time(matches[0]['signal_at']) != signal or matches[0].get('is_executed_trade') is not False):
        raise Inconsistent('SOURCE_REPORT_SIGNAL_MISMATCH')
    return COMPLETE_SIGNAL_PROVENANCE


def _nok_costs(storage, measures, independent, opening):
    from services.learning_cost_reference import read_contract

    contract = read_contract(storage.read_json)
    if not contract or _time(contract['recorded_at']) >= opening:
        return {'status': 'NO_APPROVED_PRE_ENTRY_COST_CONTRACT'}
    rate = _number(contract['cost_policy']['components']['model_transaction_cost_nok']['rate_bps']) / 10000
    outcomes = []
    for measure, gross_return in zip(measures, independent):
        outcome = measure.get('cost_reference') or {}
        if (outcome.get('status') != 'COSTED_REFERENCE_AVAILABLE' or outcome.get('currency') != 'NOK'
                or outcome.get('contract_sha256') != contract['sha256']):
            return {'status': 'APP_COST_EVIDENCE_MISSING'}
        gross = 1 + _number(gross_return) / 100
        model_return = 100 * (gross * (1 - rate) / (1 + rate) - 1)
        app_return = _number(outcome['model_return_after_costs_pct'])
        entry_expected = _price(outcome['entry_gross_nok']) * rate
        exit_expected = _price(outcome['exit_gross_nok']) * rate
        matches = (abs(app_return - model_return) <= RETURN_TOLERANCE_PP
                   and abs(_number(outcome['entry_cost_nok']) - entry_expected) <= Decimal('0.0001')
                   and abs(_number(outcome['exit_cost_nok']) - exit_expected) <= Decimal('0.0001'))
        outcomes.append({'model_return_nok_pct': str(round(model_return, 6)), 'app_return_nok_pct': str(app_return),
                         'matches': matches})
    return {'status': 'MODEL_COSTS_VERIFIED' if all(row['matches'] for row in outcomes) else 'MODEL_COSTS_DISAGREE',
            'contract_sha256': contract['sha256'], 'observations': outcomes}


def _registration_provenance(storage, rows, signal, opening, *, prospective):
    if prospective and any(not signal <= _time(row['registered_at']) < opening for row in rows):
        raise Inconsistent('PAIR_NOT_REGISTERED_BEFORE_ENTRY')
    for row in rows:
        snapshot = dict(row['decision_snapshot'])
        stored_hash = snapshot.pop('snapshot_sha256', None)
        encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        if (stored_hash != hashlib.sha256(encoded).hexdigest() or snapshot.get('ticker') != row['ticker']
                or snapshot.get('market') != row['market'] or snapshot.get('group') != row['group']
                or str(snapshot.get('sector') or '').strip().casefold() != _key(row)[-1]):
            raise Inconsistent('FROZEN_SIGNAL_MISMATCH')
    return _source_report(storage, rows, signal)


def _has_20d_readings(pair):
    return all('20' in (row.get('horizon_measurements') or {}) for row in pair)


def _pair_progress(storage, pairs, *, now, calendar):
    # Give the earliest unfinished pairs priority within the log budget.
    ordered = sorted(pairs, key=lambda pair: (_has_20d_readings(pair), pair[0]['entry_at'], pair[0]['observation_id']))
    progress = []
    for pair in ordered[:MAX_PAIR_PROGRESS]:
        target, control = pair
        evidence = {'candidate': target['ticker'], 'control': control['ticker'], 'market': target['market'],
                    'source_report_id': _key(target)[0]}
        try:
            signal = _time(target['entry_at'])
            dates, opening, closing = calendar(signal, '20', target['market'])
            ready_at = closing + timedelta(minutes=15)
            evidence.update(entry_date=dates[0].isoformat(), outcome_date=dates[-1].isoformat(),
                            ready_at=ready_at.isoformat(),
                            registered_at=[_time(row['registered_at']).isoformat() for row in pair])
            provenance = _registration_provenance(storage, pair, signal, opening, prospective=True)
            if provenance != COMPLETE_SIGNAL_PROVENANCE:
                evidence['status'] = 'SOURCE_REPORT_MISSING'
            elif now < ready_at:
                evidence['status'] = 'WAITING_FOR_20D_CLOSE'
            elif _has_20d_readings(pair):
                evidence['status'] = 'READY_FOR_INDEPENDENT_CHECK'
            else:
                evidence['status'] = 'OVERDUE_20D_READING'
        except (Unavailable, ValueError, TypeError, KeyError) as exc:
            evidence.update(status='REGISTRATION_CHECK_FAILED', reason=str(exc) if isinstance(exc, (Unavailable, Inconsistent)) else type(exc).__name__)
        progress.append(evidence)
    return progress


def _verify(storage, rows, horizon, mode, *, now, prices, calendar):
    signal = _time(rows[0]['entry_at'])
    market = rows[0]['market']
    currency_name = CURRENCIES[market]
    provider = PROVIDER if market == 'USA' else NORDIC_PROVIDER
    dates, opening, closing = calendar(signal, horizon, market)
    start, end = dates[0].isoformat(), dates[-1].isoformat()
    if closing + timedelta(minutes=15) > now:
        raise Inconsistent('OUTCOME_BEFORE_EXCHANGE_CLOSE')
    provenance = _registration_provenance(storage, rows, signal, opening, prospective=mode == 'PROSPECTIVE')
    checks, measures = [], []
    for row in rows:
        entry = row['entry_reference']
        measure = row['horizon_measurements'][horizon]
        basis = measure['source_basis']
        labels = (basis.get('stock_entry_ticker'), basis.get('stock_exit_ticker'))
        currency = (row.get('signal_reference') or {}).get('reference_currency')
        if any(label not in (None, row['ticker']) for label in labels) or currency not in (None, currency_name):
            raise Inconsistent('APP_INSTRUMENT_OR_CURRENCY_MISMATCH')
        if mode == 'PROSPECTIVE' and (None in labels or currency != currency_name):
            raise Inconsistent('APP_INSTRUMENT_OR_CURRENCY_UNDOCUMENTED')
        if (entry['market_date'] != start or measure['market_date'] != end
                or _time(entry['market_open_at']) != opening or _time(entry['signal_at']) != signal
                or _time(basis['exit_session_close_at']) != closing
                or not closing + timedelta(minutes=15) <= _time(measure['measured_at']) <= now
                or measure['horizon_days'] != int(horizon) or measure['return_basis'] != BASIS
                or entry.get('is_executed_fill') is not False or row.get('trade_authorized') is not False):
            raise Inconsistent('APP_HORIZON_OR_TIME_MISMATCH')
        if prices is not None:
            independent = prices(row['ticker'], dates)
        elif market == 'USA':
            independent = nasdaq_return(row['ticker'], dates)
        else:
            independent = nordic_return(market, row['ticker'], dates)
        opening_difference = _price(entry['raw_open_reference']) - _price(independent['entry'])
        difference = _number(measure['return_pct']) - _number(independent['return_pct'])
        checks.append({'ticker': row['ticker'], 'observation_id': row['observation_id'], 'external_prices': independent,
                       'app_raw_open': entry['raw_open_reference'], 'app_return_pct': measure['return_pct'],
                       'return_difference_pp': str(round(difference, 6)),
                       'within_tolerance': abs(difference) <= RETURN_TOLERANCE_PP
                       and abs(opening_difference) <= OPEN_TOLERANCE})
        measures.append(measure)
    result = {'mode': mode, 'source_report_id': _key(rows[0])[0], 'signal_provenance': provenance,
              'market': market, 'currency': currency_name, 'provider': provider,
              'sector': _key(rows[0])[-1], 'signal_at': signal.isoformat(),
              'horizon_days': int(horizon), 'entry_date': start, 'exit_date': end, 'instruments': checks,
              'cost_status': 'NET_NOK_REQUIRES_INDEPENDENT_ENDPOINT_FX_AND_COST_EVIDENCE'}
    if len(checks) == 2:
        result['independent_pair_difference_pp'] = str(round(
            _number(checks[0]['external_prices']['return_pct']) - _number(checks[1]['external_prices']['return_pct']), 6))
    if currency_name == 'NOK' and all(check['within_tolerance'] for check in checks):
        costs = _nok_costs(storage, measures, [check['external_prices']['return_pct'] for check in checks], opening)
        result['costs'] = costs
        result['cost_status'] = costs['status']
    if not all(check['within_tolerance'] for check in checks):
        result['status'] = 'PRICE_OR_RETURN_DISAGREEMENT'
    elif mode == 'PROSPECTIVE' and provenance == COMPLETE_SIGNAL_PROVENANCE:
        result['status'] = 'PROSPECTIVE_PAIR_GROSS_VERIFIED'
    else:
        result['status'] = {'PROSPECTIVE': 'SOURCE_REPORT_MISSING', 'REPLAY': 'HISTORICAL_PAIR_GROSS_VERIFIED',
                            'SINGLE': 'SINGLE_GROSS_VERIFIED'}[mode]
    return result


def verify(storage, *, now, prices=None, calendar=trading_window):
    rows = storage.read_json(SOURCE, [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('Invalid observation storage')
    prospective, replay, singles = _options(rows)
    ready = list(_windows(prospective))
    summary = {'providers': {'USA': PROVIDER, 'NORGE': NORDIC_PROVIDER, 'SVERIGE': NORDIC_PROVIDER},
               'prospective_pairs': len(prospective),
               'prospective_pairs_by_market': dict(Counter(pair[0]['market'] for pair in prospective)),
               'prospective_20d_pairs': sum(horizon == '20' for horizon, _ in ready),
               'prospective_20d_progress': _pair_progress(storage, prospective, now=now, calendar=calendar),
               'scope': 'LISTING_CURRENCY_GROSS_AND_DOCUMENTED_NOK_MODEL_COSTS',
               'return_tolerance_pp': str(RETURN_TOLERANCE_PP), 'opening_tolerance': str(OPEN_TOLERANCE)}
    attempts = []
    options = (('PROSPECTIVE', ready), ('REPLAY', _windows(replay)), ('SINGLE', _windows(singles)))
    for mode, windows in options:
        for horizon, pair in windows:
            try:
                result = _verify(storage, pair, horizon, mode, now=now, prices=prices, calendar=calendar)
            except Unavailable as exc:
                attempts.append({'mode': mode, 'status': str(exc), 'horizon_days': int(horizon),
                                 'tickers': [row['ticker'] for row in pair]})
                if len(attempts) >= MAX_REPORTS:
                    return {**summary, 'status': 'INDEPENDENT_SOURCE_UNAVAILABLE', 'attempts': attempts}
                continue
            except (ValueError, TypeError, KeyError, InvalidOperation) as exc:
                result = {'mode': mode, 'status': 'EVIDENCE_MISMATCH',
                          'reason': str(exc) if isinstance(exc, Inconsistent) else type(exc).__name__,
                          'horizon_days': int(horizon), 'tickers': [row['ticker'] for row in pair]}
            return {**summary, 'status': result['status'], 'evidence': result, 'attempts': attempts}
    return {**summary, 'status': 'NO_MATURE_PAIR_OR_OBSERVATION', 'attempts': attempts}


def run_due(storage, *, now=None):
    from runtime_identity import current_runtime_identity

    now = now or datetime.now(timezone.utc)
    day = now.astimezone(OSLO).date()
    state = storage.read_json(KEY, {}) or {}
    previous = state.get('latest') or {}
    if (previous.get('method') == METHOD and 'prospective_20d_progress' in previous
            and (previous.get('day') == day.isoformat() or day.weekday() not in DAYS)):
        return {'status': 'NOT_DUE'}
    try:
        result = verify(storage, now=now)
    except Exception as exc:
        result = {'status': 'VERIFICATION_FAILED', 'error_type': type(exc).__name__, 'prospective_20d_progress': []}
    result.update(method=METHOD, day=day.isoformat(), checked_at=now.isoformat(),
                  commit=current_runtime_identity('learning')['commit'])
    def record(current):
        current = current or {}
        first = current.get('first_verified_20d')
        if (not first and result['status'] == 'PROSPECTIVE_PAIR_GROSS_VERIFIED'
                and result['evidence']['horizon_days'] == 20):
            first = {key: result[key] for key in ('evidence', 'checked_at', 'commit')}
        return {'latest': result, 'history': [*current.get('history', [])[-11:], result],
                'first_verified_20d': first}

    storage.mutate_json(KEY, record, default={})
    return result
