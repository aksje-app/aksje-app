"""Independent Nasdaq verification of stored US Shadow pairs. No trade or cohort writes."""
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
BASE = 'https://api.nasdaq.com/api/quote/'
POLICY = 'NEXT_COMMON_OPEN_ADJUSTED_PROXY_V2'
BASIS = 'PROVIDER_ADJUSTED_TOTAL_RETURN_PROXY_V1'
RETURN_TOLERANCE_PP = Decimal('0.10')
OPEN_TOLERANCE_USD = Decimal('0.01')
HORIZONS = ('20', '5', '1', '60')
MAX_REPORTS = 3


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


def _key(row):
    snapshot = row.get('decision_snapshot') or {}
    return (snapshot.get('source_report_id'), row.get('entry_at'), row.get('market'),
            str(row.get('sector') or '').strip().casefold())


def _options(rows):
    ids = Counter(row.get('observation_id') for row in rows)
    links = Counter(row.get('matched_observation_id') for row in rows if row.get('group') == 'MATCHED_CONTROL')
    groups = defaultdict(list)
    for row in rows:
        report, signal, market, sector = _key(row)
        if (row.get('measurement_policy') == POLICY and row.get('status') != 'QUARANTINED'
                and row.get('observation_id') and ids[row['observation_id']] == 1 and row.get('ticker')
                and report and signal and market and sector not in {'', 'ukjent', 'unknown', 'n/a'}):
            groups[(report, signal, market, sector)].append(row)
    prospective, replay, singles = [], [], []
    for (_, _, market, _), cohort in groups.items():
        selected = {row['observation_id']: row for row in cohort if row.get('group') in {'STRICT', 'MODERATE'}}
        for control in cohort:
            link = control.get('matched_observation_id')
            if control.get('group') == 'MATCHED_CONTROL' and link in selected and links[link] == 1:
                target = selected[link]
                if target['ticker'] != control['ticker']:
                    prospective.append((target, control))
        if market != 'USA':
            continue
        unlinked = sorted((row for row in cohort if row.get('group') in {'MATCHED_CONTROL', 'NEAR_THRESHOLD'}
                           and not row.get('matched_observation_id')), key=lambda row: row['observation_id'])
        for target in selected.values():
            singles.append((target,))
            # Pick before consulting prices. This replay never promotes old rows to linked pairs.
            control = next((row for row in unlinked if row['ticker'] != target['ticker']), None)
            if control:
                replay.append((target, control))
    return prospective, replay, singles


def _windows(options):
    for horizon in HORIZONS:
        for pair in sorted(options, key=lambda rows: (rows[0]['entry_at'], rows[0]['observation_id']), reverse=True):
            if pair[0]['market'] == 'USA' and all(horizon in (row.get('horizon_measurements') or {}) for row in pair):
                yield horizon, pair


def trading_window(signal, horizon):
    # Different calendar interface from the app's pandas_market_calendars path.
    import exchange_calendars as xcals

    calendar = xcals.get_calendar('XNYS')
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
    matches = [row for row in report['signals'] if row.get('ticker') == target['ticker']]
    if (len(matches) != 1 or matches[0].get('group') != target['group']
            or _time(matches[0]['signal_at']) != signal or matches[0].get('is_executed_trade') is not False):
        raise Inconsistent('SOURCE_REPORT_SIGNAL_MISMATCH')
    return 'IMMUTABLE_SIGNAL_CENSUS_AND_FROZEN_SNAPSHOTS'


def _verify(storage, rows, horizon, mode, *, now, prices, calendar):
    signal = _time(rows[0]['entry_at'])
    dates, opening, closing = calendar(signal, horizon)
    start, end = dates[0].isoformat(), dates[-1].isoformat()
    if closing + timedelta(minutes=15) > now:
        raise Inconsistent('OUTCOME_BEFORE_EXCHANGE_CLOSE')
    if mode == 'PROSPECTIVE' and any(not signal <= _time(row['registered_at']) < opening for row in rows):
        raise Inconsistent('PAIR_NOT_REGISTERED_BEFORE_ENTRY')
    for row in rows:
        snapshot = dict(row['decision_snapshot'])
        stored_hash = snapshot.pop('snapshot_sha256', None)
        encoded = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
        if (stored_hash != hashlib.sha256(encoded).hexdigest() or snapshot.get('ticker') != row['ticker']
                or snapshot.get('market') != row['market'] or snapshot.get('group') != row['group']
                or str(snapshot.get('sector') or '').strip().casefold() != _key(row)[-1]):
            raise Inconsistent('FROZEN_SIGNAL_MISMATCH')
    provenance = _source_report(storage, rows, signal)
    checks = []
    for row in rows:
        entry = row['entry_reference']
        measure = row['horizon_measurements'][horizon]
        basis = measure['source_basis']
        labels = (basis.get('stock_entry_ticker'), basis.get('stock_exit_ticker'))
        currency = (row.get('signal_reference') or {}).get('reference_currency')
        if any(label not in (None, row['ticker']) for label in labels) or currency not in (None, 'USD'):
            raise Inconsistent('APP_INSTRUMENT_OR_CURRENCY_MISMATCH')
        if mode == 'PROSPECTIVE' and (None in labels or currency != 'USD'):
            raise Inconsistent('APP_INSTRUMENT_OR_CURRENCY_UNDOCUMENTED')
        if (entry['market_date'] != start or measure['market_date'] != end
                or _time(entry['market_open_at']) != opening or _time(entry['signal_at']) != signal
                or _time(basis['exit_session_close_at']) != closing
                or not closing + timedelta(minutes=15) <= _time(measure['measured_at']) <= now
                or measure['horizon_days'] != int(horizon) or measure['return_basis'] != BASIS
                or entry.get('is_executed_fill') is not False or row.get('trade_authorized') is not False):
            raise Inconsistent('APP_HORIZON_OR_TIME_MISMATCH')
        independent = prices(row['ticker'], dates)
        opening_difference = _price(entry['raw_open_reference']) - _price(independent['entry'])
        difference = _number(measure['return_pct']) - _number(independent['return_pct'])
        checks.append({'ticker': row['ticker'], 'observation_id': row['observation_id'], 'nasdaq': independent,
                       'app_raw_open': entry['raw_open_reference'], 'app_return_pct': measure['return_pct'],
                       'return_difference_pp': str(round(difference, 6)),
                       'within_tolerance': abs(difference) <= RETURN_TOLERANCE_PP
                       and abs(opening_difference) <= OPEN_TOLERANCE_USD})
    result = {'mode': mode, 'source_report_id': _key(rows[0])[0], 'signal_provenance': provenance,
              'market': 'USA', 'sector': _key(rows[0])[-1], 'signal_at': signal.isoformat(),
              'horizon_days': int(horizon), 'entry_date': start, 'exit_date': end, 'instruments': checks,
              'cost_status': 'NET_NOK_REQUIRES_INDEPENDENT_ENDPOINT_FX_AND_COST_EVIDENCE'}
    if len(checks) == 2:
        result['independent_pair_difference_pp'] = str(round(
            _number(checks[0]['nasdaq']['return_pct']) - _number(checks[1]['nasdaq']['return_pct']), 6))
    if not all(check['within_tolerance'] for check in checks):
        result['status'] = 'PRICE_OR_RETURN_DISAGREEMENT'
    elif mode == 'PROSPECTIVE' and provenance == 'IMMUTABLE_SIGNAL_CENSUS_AND_FROZEN_SNAPSHOTS':
        result['status'] = 'PROSPECTIVE_PAIR_GROSS_VERIFIED'
    else:
        result['status'] = {'PROSPECTIVE': 'SOURCE_REPORT_MISSING', 'REPLAY': 'HISTORICAL_PAIR_GROSS_VERIFIED',
                            'SINGLE': 'SINGLE_GROSS_VERIFIED'}[mode]
    return result


def verify(storage, *, now, prices=nasdaq_return, calendar=trading_window):
    rows = storage.read_json(SOURCE, [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('Invalid observation storage')
    prospective, replay, singles = _options(rows)
    ready = list(_windows(prospective))
    summary = {'provider': PROVIDER, 'prospective_pairs': len(prospective),
               'prospective_us_pairs': sum(pair[0]['market'] == 'USA' for pair in prospective),
               'prospective_us_20d_pairs': sum(horizon == '20' for horizon, _ in ready),
               'scope': 'USA_GROSS_USD', 'return_tolerance_pp': str(RETURN_TOLERANCE_PP),
               'open_tolerance_usd': str(OPEN_TOLERANCE_USD)}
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
    return {**summary, 'status': 'NO_MATURE_US_PAIR_OR_OBSERVATION', 'attempts': attempts}


def run_due(storage, *, now=None):
    from runtime_identity import current_runtime_identity

    now = now or datetime.now(timezone.utc)
    day = now.astimezone(OSLO).date()
    state = storage.read_json(KEY, {}) or {}
    previous = state.get('latest') or {}
    if previous.get('day') == day.isoformat() or (previous and day.weekday() not in DAYS):
        return {'status': 'NOT_DUE'}
    try:
        result = verify(storage, now=now)
    except Exception as exc:
        result = {'status': 'VERIFICATION_FAILED', 'error_type': type(exc).__name__}
    result.update(day=day.isoformat(), checked_at=now.isoformat(),
                  commit=current_runtime_identity('learning')['commit'])
    storage.mutate_json(KEY, lambda current: {'latest': result,
        'history': [*(current or {}).get('history', [])[-11:], result]}, default={})
    return result
