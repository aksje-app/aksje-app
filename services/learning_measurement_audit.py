"""Scheduled checks of stored Shadow outcomes against their recorded source data."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from services.learning_outcome_integrity import SOURCE, STATUS as QUARANTINED, issues
from services.learning_position_outcomes import number, stamp
from services.learning_signal_measurement import BENCHMARKS, POLICY, RETURN_BASIS, positive, sessions

KEY = 'controlled_learning/measurement_audit.json'
DAYS = (0, 2, 4)
OSLO = ZoneInfo('Europe/Oslo')
HORIZONS = (1, 5, 20, 60)
TOLERANCE = .0002
PUBLICATION_DELAY = timedelta(minutes=15)


def _stored_reading_checks(row, reading, horizon, market_session, now):
    day, _, close = market_session
    if (reading.get('market_date') != day or reading.get('horizon_days') != horizon
            or reading.get('measurement_policy') != POLICY or reading.get('return_basis') != RETURN_BASIS):
        raise ValueError('feil horisont eller kursgrunnlag')
    basis = reading['source_basis']
    if stamp(basis['exit_session_close_at']) != close or not close + PUBLICATION_DELAY <= stamp(reading['measured_at']) <= now:
        raise ValueError('måletid utenfor gyldig vindu')
    gross = 100 * (positive(basis['stock_adjusted_exit_close']) / positive(basis['stock_adjusted_entry_open']) - 1)
    if abs(number(reading['return_pct']) - gross) > TOLERANCE or abs(positive(reading['price']) - (100 + gross)) > TOLERANCE:
        raise ValueError('kursavkastning avviker fra lagrede priser')
    if reading.get('net_return_pct') is not None:
        raise ValueError('kursobservasjon er merket som nettoresultat')
    ticker = row['ticker']
    stock_labels = [basis.get('stock_entry_ticker'), basis.get('stock_exit_ticker')]
    if any(label not in (None, ticker) for label in stock_labels):
        raise ValueError('feil instrumentidentitet')
    if reading.get('benchmark_return_pct') is None:
        if reading.get('excess_return_pct') is not None or reading.get('benchmark_price') is not None:
            raise ValueError('benchmarkutfall mangler sammenhengende grunnlag')
        return 'missing_benchmark'
    expected = BENCHMARKS[row['market']]
    benchmark_labels = [basis.get('benchmark_entry_ticker'), basis.get('benchmark_exit_ticker')]
    if not expected or row.get('benchmark_ticker') != expected or any(label not in (None, expected) for label in benchmark_labels):
        raise ValueError('feil benchmarkidentitet')
    index_return = 100 * (positive(basis['benchmark_adjusted_exit_close']) / positive(basis['benchmark_adjusted_entry_open']) - 1)
    if (abs(number(reading['benchmark_return_pct']) - index_return) > TOLERANCE
            or abs(number(reading['excess_return_pct']) - (gross - index_return)) > TOLERANCE
            or abs(positive(reading['benchmark_price']) - (100 + index_return)) > TOLERANCE):
        raise ValueError('benchmarkavkastning avviker fra lagrede priser')
    return 'source_labelled' if all(stock_labels + benchmark_labels) else 'missing_source_labels'


def audit(rows, *, now):
    if not isinstance(rows, list):
        raise ValueError('Ugyldig observasjonslager')
    from learning_observation_engine import matched_pairs

    counts = Counter()
    failures = Counter()
    quality = Counter()
    horizons = {str(day): Counter() for day in HORIZONS}
    current = []
    signals = {}
    market_starts = {}
    ids = Counter(row.get('observation_id') for row in rows if isinstance(row, dict))
    for row in rows:
        if not isinstance(row, dict):
            failures['ugyldig observasjon'] += 1
        elif row.get('status') == QUARANTINED:
            counts['quarantined'] += 1
        elif row.get('measurement_policy') != POLICY:
            counts['legacy'] += 1
        else:
            counts['current'] += 1
            oid = row.get('observation_id')
            try:
                signal = stamp(row['entry_at'])
                if not oid or ids[oid] != 1 or not row.get('ticker') or row['market'] not in BENCHMARKS:
                    raise ValueError('ugyldig instrument, marked eller duplikat')
                if not now - timedelta(days=5 * 366) <= signal <= now:
                    raise ValueError('signaltid utenfor kontrollens tidsrom')
            except (KeyError, TypeError, ValueError) as exc:
                failures[str(exc)] += 1
                continue
            current.append(row)
            signals[oid] = signal
            market = row['market']
            market_starts[market] = min(signal, market_starts.get(market, signal))

    calendars = {market: sessions(market, start.date().isoformat(), (now + timedelta(days=1)).date().isoformat())
                 for market, start in market_starts.items()}
    verified_rows = []
    for row in current:
        signal = signals[row['observation_id']]
        calendar = [session for session in calendars[row['market']] if session[1] > signal][:60]
        readings = row.get('horizon_measurements', {})
        if not isinstance(readings, dict):
            failures['ugyldig måleformat'] += 1
            continue
        for day in HORIZONS:
            if len(calendar) >= day and calendar[day - 1][2] + PUBLICATION_DELAY <= now:
                horizons[str(day)]['due'] += 1
                if str(day) not in readings:
                    horizons[str(day)]['missing'] += 1
        if not readings:
            counts['unmeasured'] += 1
            continue
        counts['measured'] += 1
        for day in readings:
            if day in horizons:
                horizons[day]['stored'] += 1
        try:
            entry = row['entry_reference']
            if (not calendar or entry['market_date'] != calendar[0][0] or stamp(entry['market_open_at']) != calendar[0][1]
                    or stamp(entry['signal_at']) != signal or entry.get('is_executed_fill') is not False
                    or row.get('trade_authorized') is not False):
                raise ValueError('inngangsreferanse samsvarer ikke med første børsåpning')
            positive(entry['raw_open_reference'])
            if issues(row):
                raise ValueError('lagrede kursutfall er innbyrdes uforenlige')
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
            failures[str(exc)] += 1
            continue
        for day, reading in readings.items():
            try:
                if day not in horizons or len(calendar) < int(day):
                    raise ValueError('ugyldig handelshorisont')
                coverage = _stored_reading_checks(row, reading, int(day), calendar[int(day) - 1], now)
            except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
                failures[str(exc)] += 1
                continue
            horizons[day]['checked'] += 1
            quality[coverage] += 1
            if day == '20' and coverage != 'missing_benchmark':
                verified_rows.append(row)

    pairs = sum(1 for _ in matched_pairs(verified_rows))
    missing = sum(row['missing'] for row in horizons.values())
    status = ('AVVIK' if failures else 'INGEN_MÅLINGER' if not counts['measured']
              else 'UFULLSTENDIG' if missing or quality['missing_benchmark'] or quality['missing_source_labels']
              else 'BESTÅTT')
    return {'status': status, 'scope': 'lagrede kursdata, børsøkter og beregninger',
            'counts': dict(counts), 'horizons': {day: dict(row) for day, row in horizons.items()},
            'coverage': dict(quality), 'errors': dict(failures), 'checked_pairs_20d': pairs}


def run_due(service, *, now=None):
    """One bounded report on first use and each Monday, Wednesday and Friday."""
    from learning_weekly_runtime import evaluation_inputs
    from runtime_identity import current_runtime_identity

    now = now or datetime.now(timezone.utc)
    day = now.astimezone(OSLO).date()
    state = service.read_json(KEY, {}) or {}
    previous = state.get('latest') or {}
    if previous.get('day') == day.isoformat() or (previous and day.weekday() not in DAYS):
        return {'status': 'NOT_DUE'}
    try:
        result = audit(service.read_json(SOURCE, []), now=now)
        result['registered_parameter_inputs'] = len(evaluation_inputs(service))
    except Exception as exc:
        result = {'status': 'KONTROLL_FEILET', 'error_type': type(exc).__name__}
    result.update(day=day.isoformat(), checked_at=now.isoformat(),
                  commit=current_runtime_identity('learning')['commit'])
    service.mutate_json(KEY, lambda current: {'latest': result,
        'history': [*(current or {}).get('history', [])[-11:], result]}, default={})
    return result
