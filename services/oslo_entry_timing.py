"""Prospective, read-only-to-trading comparison of two Oslo entry rules."""

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from statistics import mean, median

from services.learning_cost_reference import cost_reference, read_contract
from services.learning_independent_verification import Inconsistent, Unavailable, nordic_ohlc
from services.learning_position_outcomes import digest, stamp
from services.learning_signal_measurement import RETURN_BASIS, positive, sessions


KEY = 'controlled_learning/oslo_entry_timing_v1.json'
POLICY = {'id': 'OSLO_OPENING_LIMIT_V1', 'atr_sessions': 20, 'limit_atr': 1.5,
          'opening_attempts': 3, 'outcome_sessions': 20, 'max_opportunities': 120,
          'require_limit_before_open': True, 'adjusted_basis_tolerance': .0001,
          'market': 'XOSL', 'cost': 'APPROVED_NOK_MODEL', 'trade_authorized': False}
PUBLICATION = timedelta(minutes=15)
RETRY = timedelta(hours=6)


@lru_cache(maxsize=32)
def _window(signal):
    days = sessions('NORGE', (signal - timedelta(days=65)).date().isoformat(),
                    (signal + timedelta(days=65)).date().isoformat())
    prior = [row for row in days if row[2] + PUBLICATION <= signal][-(POLICY['atr_sessions'] + 1):]
    future = [row for row in days if row[1] > signal][:POLICY['outcome_sessions']]
    if len(prior) != POLICY['atr_sessions'] + 1 or len(future) != POLICY['outcome_sessions']:
        raise ValueError('Incomplete Oslo exchange calendar')
    return prior, future


def _state(value):
    if not value:
        return {'policy': POLICY, 'opportunities': {}, 'recent_reports': []}
    if value.get('policy') != POLICY:
        raise ValueError('Oslo timing policy changed after registration')
    return value


def _is_oslo(candidate):
    raw = candidate.get('raw') or {}
    mic = candidate.get('exchange_mic') or raw.get('exchange_mic')
    venue = candidate.get('exchange_name') or candidate.get('market_segment') or raw.get('exchange_name') or ''
    return str(mic).upper() == 'XOSL' if mic else venue.strip().casefold() in {'oslo børs', 'euronext oslo børs'}


def register(run, *, storage, now=None):
    if (run.get('trigger') != 'SCHEDULED' or run.get('test_run') or run.get('analysis_aborted')
            or not (run.get('final_release_gate') or {}).get('ok')):
        return {'status': 'SKIPPED_NON_FINAL_REPORT'}
    if 'NORGE' not in (run.get('markets') or []):
        return {'status': 'SKIPPED_OTHER_MARKET'}
    from candidate_actionability import _checksum

    signal = stamp(run['signal_available_at'])
    registered = now or datetime.now(timezone.utc)
    if not stamp(run['created_at']) <= signal <= registered:
        raise ValueError('Invalid point-in-time report registration')
    report_id = run['run_id']
    control = dict(run.get('candidate_actionability') or {})
    control_checksum = control.pop('control_sha256', None)
    all_ready = [candidate for candidate in run.get('candidates', [])
                 if (candidate.get('actionability') or {}).get('buy_ready') is True]
    has_census = (control.get('report_id') == report_id and control_checksum == _checksum(control)
                  and control.get('buy_ready_count') == len(all_ready))
    market_available = 'NORGE' not in ((run.get('data_quality') or {}).get('failed_markets') or [])
    ready = []
    if has_census and market_available:
        ready = [candidate for candidate in all_ready if str(candidate.get('ticker') or '').upper().endswith('.OL')]
    oslo = [candidate for candidate in ready if _is_oslo(candidate)]
    actions = {}
    for candidate in oslo:
        action = dict(candidate['actionability'])
        evidence = action.pop('receipt_sha256', None)
        ticker = str(candidate['ticker']).upper()
        if action.get('ticker') == ticker and evidence == _checksum(action):
            discovery = candidate.get('trend_receipt') or {}
            first_seen = None
            try:
                if discovery.get('times_seen') and stamp(discovery['first_discovered_at']) <= signal:
                    first_seen = stamp(discovery['first_discovered_at']).isoformat()
            except (KeyError, TypeError, ValueError):
                pass
            if ticker in actions and actions[ticker] != (evidence, first_seen):
                raise ValueError('Conflicting buy-ready receipts for Oslo candidate')
            actions[ticker] = evidence, first_seen
    tickers = sorted(actions)
    capture = {'report_id': report_id, 'signal_at': signal.isoformat(), 'eligible': len(tickers),
               'excluded_listing': len(ready) - len(oslo), 'excluded_evidence': len(oslo) - len(tickers),
               'registered': 0, 'late': 0,
               'overlapping': 0, 'capacity': 0}
    if tickers:
        prior, future = _window(signal)
        entry, deadline = future[0][1], future[-1][2] + PUBLICATION

    def add(current):
        state = _state(current)
        if report_id in state['recent_reports']:
            capture['status'] = 'ALREADY_REGISTERED'
            return state
        recorded_at = now or datetime.now(timezone.utc)
        for ticker in tickers:
            if recorded_at >= entry - timedelta(minutes=1):
                capture['late'] += 1
                continue
            if any(row['ticker'] == ticker and stamp(row['ready_at']) >= entry
                   for row in state['opportunities'].values()):
                capture['overlapping'] += 1
                continue
            if len(state['opportunities']) >= POLICY['max_opportunities']:
                capture['capacity'] += 1
                continue
            key = digest([report_id, ticker])
            row = {'ticker': ticker, 'report_id': report_id, 'signal_at': signal.isoformat(),
                   'buy_ready_sha256': actions[ticker][0], 'first_candidate_at': actions[ticker][1],
                   'registered_at': recorded_at.isoformat(), 'entry_at': entry.isoformat(),
                   'ready_at': deadline.isoformat(), 'prior_days': [day[0] for day in prior],
                   'outcome_days': [day[0] for day in future]}
            state['opportunities'][key] = {**row, 'signal_sha256': digest(row)}
            capture['registered'] += 1
        capture['status'] = 'RECORDED' if has_census and market_available else 'BLOCKED_REPORT_DATA'
        state['last_capture'] = capture
        state['recent_reports'] = [*state['recent_reports'], report_id][-128:]
        return state

    storage.mutate_json(KEY, add)
    return capture


def _adjusted(quote):
    opening, high, low, close, adjusted = (positive(value) for value in quote)
    if not low <= min(opening, close) <= max(opening, close) <= high:
        raise ValueError('Inconsistent daily OHLC')
    factor = adjusted / close
    return opening * factor, high * factor, low * factor, adjusted


def _opening_limit(bars):
    true_ranges = [max(high - low, abs(high - previous[3]), abs(low - previous[3]))
                   for previous, (_, high, low, _) in zip(bars, bars[1:])]
    atr = positive(mean(true_ranges))
    reference = max(row[3] for row in bars[1:])
    return reference, atr, reference + POLICY['limit_atr'] * atr


def _leg(bars, offset, future, contract):
    if offset is None:
        return {'entry_date': None, 'net_pct': 0.0, 'drawdown_pct': 0.0}
    opening = bars[offset][0]
    mark_values = [1.0, *(bar[3] / opening for bar in bars[offset:])]
    peak, drawdown = 1.0, 0.0
    for value in mark_values:
        peak = max(peak, value)
        drawdown = min(drawdown, 100 * (value / peak - 1.0))
    gross = mark_values[-1]
    result = cost_reference(gross_factor=gross, currency='NOK', entry_at=future[offset][1],
                            exit_at=future[-1][2], contract=contract)
    if result['status'] != 'COSTED_REFERENCE_AVAILABLE':
        raise Unavailable(result['status'])
    return {'entry_date': future[offset][0], 'gross_pct': round((gross - 1) * 100, 4),
            'net_pct': result['model_return_after_costs_pct'], 'drawdown_pct': round(drawdown, 4)}


def _check_prices(ticker, days, quotes, alternate, offsets):
    indexed = {row['date']: row for row in alternate}
    for offset in offsets:
        first, last = days[offset], days[-1]
        entry, exit = indexed.get(first.isoformat(), {}), indexed.get(last.isoformat(), {})
        if any(row.get('source_ticker') != ticker or row.get('return_basis') != RETURN_BASIS for row in (entry, exit)):
            raise Unavailable('INDEPENDENT_SESSIONS_MISSING')
        try:
            raw_open, raw_close = positive(entry['raw_open']), positive(exit['raw_close'])
            provider_open, provider_close = float(quotes[first][0]), float(quotes[last][3])
            if (abs(raw_open - provider_open) > max(.01, provider_open * .0005)
                    or abs(raw_close - provider_close) > max(.01, provider_close * .0005)):
                raise Inconsistent('INDEPENDENT_ENDPOINT_PRICE_DISAGREEMENT')
            gross = _adjusted(quotes[last])[3] / _adjusted(quotes[first])[0]
            independent = positive(exit['close']) / positive(entry['open'])
            if abs(gross - independent) > .001:
                raise Inconsistent('INDEPENDENT_TOTAL_RETURN_DISAGREEMENT')
        except (KeyError, TypeError) as exc:
            raise Unavailable('INDEPENDENT_PRICE_FIELDS_MISSING') from exc


def _frozen_window(row):
    frozen = {key: row[key] for key in ('ticker', 'report_id', 'signal_at', 'buy_ready_sha256', 'first_candidate_at',
                                       'registered_at', 'entry_at', 'ready_at', 'prior_days', 'outcome_days')}
    if digest(frozen) != row['signal_sha256']:
        raise Inconsistent('SIGNAL_RECEIPT_CHANGED')
    signal = stamp(row['signal_at'])
    prior, future = _window(signal)
    if (not signal <= stamp(row['registered_at']) < future[0][1]
            or [day[0] for day in prior] != row['prior_days'] or [day[0] for day in future] != row['outcome_days']):
        raise Inconsistent('SIGNAL_OR_CALENDAR_CHANGED')
    return prior, future


def _limit_inputs(bars):
    reference, atr, limit = _opening_limit(bars)
    anchor = bars[-1][3]
    return {key: value / anchor for key, value in (('reference_ratio', reference), ('atr_ratio', atr), ('limit_ratio', limit))}


def prepare(row, *, clock, prices):
    prior, future = _frozen_window(row)
    historical = [date.fromisoformat(day[0]) for day in prior]
    _, url, quotes = prices('NORGE', row['ticker'], historical)
    values = _limit_inputs([_adjusted(quotes[day]) for day in historical])
    captured = clock()
    if not stamp(row['registered_at']) <= captured < future[0][1] - timedelta(minutes=1):
        raise Unavailable('LIMIT_NOT_FROZEN_BEFORE_OPEN')
    plan = {**values, 'captured_at': captured.isoformat(), 'source_url': url}
    return {**plan, 'sha256': digest(plan)}


def measure(row, *, now, contract, prices, alternate):
    prior, future = _frozen_window(row)
    if now < future[-1][2] + PUBLICATION:
        raise ValueError('Outcome requested before the twentieth session closed')
    prepared = dict(row.get('opening_plan') or {})
    if not prepared:
        raise Unavailable('LIMIT_NOT_FROZEN_BEFORE_OPEN')
    checksum = prepared.pop('sha256', None)
    if (checksum != digest(prepared) or not stamp(row['registered_at']) <= stamp(prepared['captured_at']) < future[0][1]):
        raise Inconsistent('PREOPEN_RECEIPT_CHANGED')
    if not contract or stamp(contract['recorded_at']) >= future[0][1]:
        raise Unavailable('UNQUALIFIED_COST_CONTRACT')
    ticker = row['ticker']
    historical = [date.fromisoformat(day[0]) for day in prior]
    experimental = [date.fromisoformat(day[0]) for day in future]
    _, url, quotes = prices('NORGE', ticker, historical + experimental)
    prior_bars = [_adjusted(quotes[day]) for day in historical]
    replay = _limit_inputs(prior_bars)
    if any(abs(value - prepared[key]) > POLICY['adjusted_basis_tolerance'] for key, value in replay.items()):
        raise Inconsistent('PREOPEN_PRICE_BASIS_REVISED')
    anchor = prior_bars[-1][3]
    reference, atr, limit = (positive(prepared[key]) * anchor for key in ('reference_ratio', 'atr_ratio', 'limit_ratio'))
    bars = [_adjusted(quotes[day]) for day in experimental]
    delayed = next((i for i, bar in enumerate(bars[:POLICY['opening_attempts']]) if bar[0] <= limit), None)
    _check_prices(ticker, experimental, quotes, alternate([ticker], experimental[0].isoformat()).get(ticker, []),
                  {0, delayed} if delayed is not None else {0})
    standard = _leg(bars, 0, future, contract)
    limited = _leg(bars, delayed, future, contract)
    return {'baseline': standard, 'limit_rule': limited, 'source_url': url,
            'independent_provider': 'Yahoo Finance', 'reference': round(reference, 6),
            'atr20': round(atr, 6), 'opening_limit': round(limit, 6),
            'outcome_date': experimental[-1].isoformat(), 'cost_contract_sha256': contract['sha256'],
            'missed_gain': delayed is None and standard['net_pct'] > 0,
            'avoided_loss': delayed is None and standard['net_pct'] < 0}


def _probe(*, now, prices, alternate):
    # Historical source check, never an opportunity in the experiment.
    ticker = 'EQNR.OL'
    needed = POLICY['atr_sessions'] + 1 + POLICY['outcome_sessions']
    calendar = sessions('NORGE', (now - timedelta(days=95)).date().isoformat(), now.date().isoformat())
    days = [date.fromisoformat(row[0]) for row in calendar if row[2] + PUBLICATION <= now][-needed:]
    checked_at = now.isoformat()
    try:
        if len(days) != needed:
            raise Unavailable('PROBE_CALENDAR_INCOMPLETE')
        _, _, quotes = prices('NORGE', ticker, days)
        _opening_limit([_adjusted(quotes[day]) for day in days[:-POLICY['outcome_sessions']]])
        outcome_days = days[-POLICY['outcome_sessions']:]
        _check_prices(ticker, outcome_days, quotes, alternate([ticker], outcome_days[0].isoformat()).get(ticker, []), {0})
        return {'status': 'VERIFIED', 'checked_at': checked_at, 'ticker': ticker,
                'complete_bars': len(days), 'last_bar': days[-1].isoformat()}
    except (Unavailable, Inconsistent) as exc:
        return {'status': 'INCOMPLETE', 'checked_at': checked_at, 'reason': str(exc)}
    except (KeyError, TypeError, ValueError):
        return {'status': 'INCOMPLETE', 'checked_at': checked_at, 'reason': 'UNVERIFIED_OHLC'}


def advance(storage, *, now=None, prices=nordic_ohlc, alternate=None):
    from learning_observation_engine import yfinance_series_loader

    supplied_now = now
    clock = lambda: supplied_now or datetime.now(timezone.utc)
    now = clock()
    alternate = alternate or yfinance_series_loader
    snapshot = _state(storage.read_json(KEY))
    preparing = [(key, row) for key, row in snapshot['opportunities'].items()
                 if not row.get('opening_plan') and now < stamp(row['entry_at']) - timedelta(minutes=1)]
    preparing.sort(key=lambda item: (item[1].get('last_plan_attempt_at', ''), item[1]['entry_at'], item[0]))
    pending = [(key, row) for key, row in snapshot['opportunities'].items()
               if not row.get('result') and stamp(row['ready_at']) <= now
               and row.get('problem') != 'LIMIT_NOT_FROZEN_BEFORE_OPEN'
               and (not row.get('attempted_at') or now - stamp(row['attempted_at']) >= RETRY)]
    pending.sort(key=lambda item: (item[1].get('attempted_at', ''), item[1]['ready_at'], item[0]))
    previous_probe = snapshot.get('source_probe') or {}
    probe = None
    if not pending and not preparing and previous_probe.get('status') != 'VERIFIED' and (
            not previous_probe or now - stamp(previous_probe['checked_at']) >= RETRY):
        probe = _probe(now=now, prices=prices, alternate=alternate)
    updates = {}
    for key, row in preparing[:2]:
        change = {'last_plan_attempt_at': now.isoformat()}
        try:
            change.update(opening_plan=prepare(row, clock=clock, prices=prices), plan_problem=None)
        except (Unavailable, Inconsistent) as exc:
            change['plan_problem'] = str(exc)
        except (KeyError, ValueError, TypeError):
            change['plan_problem'] = 'INVALID_PREOPEN_PRICE_OR_REGISTRATION_EVIDENCE'
        updates[key] = change
    contract = read_contract(storage.read_json) if pending else None
    for key, row in pending[:1]:
        update = {'attempted_at': now.isoformat()}
        try:
            update['result'] = measure(row, now=now, contract=contract, prices=prices, alternate=alternate)
            update['problem'] = None
        except (Unavailable, Inconsistent) as exc:
            update['problem'] = str(exc)
        except (KeyError, ValueError, TypeError):
            update['problem'] = 'INVALID_PRICE_OR_REGISTRATION_EVIDENCE'
        updates[key] = update
    if updates or probe:
        def apply(current):
            state = _state(current)
            for key, patch in updates.items():
                row = state['opportunities'][key]
                if patch.get('opening_plan') and clock() >= stamp(row['entry_at']):
                    patch = {'last_plan_attempt_at': now.isoformat(), 'plan_problem': 'LIMIT_NOT_FROZEN_BEFORE_OPEN'}
                if not row.get('result'):
                    row.update(patch)
            if probe:
                state['source_probe'] = probe
            return state

        snapshot = storage.mutate_json(KEY, apply)
    return summarize(snapshot, now=now)


def summarize(state, *, now):
    rows = list(_state(state)['opportunities'].values())
    results = [row['result'] for row in rows if row.get('result')]
    pending = [row for row in rows if not row.get('result')]
    future = [row['ready_at'] for row in pending
              if stamp(row['ready_at']) > now and (row.get('opening_plan') or stamp(row['entry_at']) > now)]
    missed_plan = sum(not row.get('opening_plan') and stamp(row['entry_at']) <= now for row in pending)
    problems = {}
    for row in pending:
        problem = row.get('problem') or row.get('plan_problem')
        if problem:
            problems[problem] = problems.get(problem, 0) + 1
    capture = (state or {}).get('last_capture')
    result = {'status': 'COLLECTING' if capture else 'WAITING_FOR_FIRST_REPORT', 'last_capture': capture,
              'registered': len(rows), 'verified': len(results), 'waiting': len(future),
              'prepared': sum(bool(row.get('opening_plan')) for row in rows), 'missing_preopen_plan': missed_plan,
              'due_without_result': sum(stamp(row['ready_at']) <= now for row in pending),
              'next_maturity': min(future, default=None),
              'problems': problems, 'source_probe': (state or {}).get('source_probe'), 'trade_authorized': False}
    observed = [(stamp(row['signal_at']) - stamp(row['first_candidate_at'])).total_seconds() / 3600
                for row in rows if row.get('first_candidate_at')]
    if observed:
        result.update(candidate_to_signal_count=len(observed), candidate_to_signal_hours=round(median(observed), 1))
    if results:
        baseline = mean(row['baseline']['net_pct'] for row in results)
        limit_rule = mean(row['limit_rule']['net_pct'] for row in results)
        result.update(baseline_net_pct=round(baseline, 4), limit_net_pct=round(limit_rule, 4),
                      difference_pp=round(limit_rule - baseline, 4),
                      baseline_drawdown_pct=min(row['baseline']['drawdown_pct'] for row in results),
                      limit_drawdown_pct=min(row['limit_rule']['drawdown_pct'] for row in results),
                      changed_entries=sum(row['baseline']['entry_date'] != row['limit_rule']['entry_date'] for row in results),
                      missed_gains=sum(row['missed_gain'] for row in results),
                      avoided_losses=sum(row['avoided_loss'] for row in results),
                      verified_entry_dates=len({row['baseline']['entry_date'] for row in results}))
    return result
