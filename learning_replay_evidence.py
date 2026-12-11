"""Build paired session evidence from reviewed point-in-time inputs and the NOK ledger."""
from datetime import date, timedelta
from hashlib import sha256
import json
import re

from learning_evidence import CONTRACT, EVIDENCE_FIELDS, MIN_SESSIONS, REGIMES, at, numeric
from learning_experiments import checksum
from learning_parameter_registry import PARAMETERS

REFERENCE = re.compile(r'[a-f0-9]{64}')


def read_packet(path, limit=32 * 1024**2):
    with path.open('rb') as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Datapakken overskrider størrelsesgrensen')
    return json.loads(raw), sha256(raw).hexdigest()


def _validate_cycle(cycle, *, decision):
    from market_hours import market_status
    from scanner_fresh_quote import validate_execution_quote

    quotes, candidates = cycle['quotes'], cycle['candidates']
    tickers = [candidate['ticker'] for candidate in candidates]
    if not quotes or len(quotes) > 1500 or len(set(tickers)) != len(tickers) or not set(tickers) <= set(quotes):
        raise ValueError('Ufullstendig eller duplisert kandidatgrunnlag')
    opened = {}
    for ticker, quote in quotes.items():
        volume = cycle['liquidity_shares'].get(ticker)
        volume_at = at(cycle['liquidity_observed_at'][ticker])
        if not numeric(volume, 1, 1e12) or not timedelta(0) <= decision - volume_at <= timedelta(days=7):
            raise ValueError('Mangler dokumentert likviditet før beslutning')
        if not quote.get('cost_policy', {}).get('slippage', {}).get('source_ref'):
            raise ValueError('Mangler eksplisitt dokumentert slippage')
        valid, _ = validate_execution_quote(quote['price'], {'execution_quote': {
            'price': quote['price'], 'market_data_at': quote['observed_at'],
            'source': quote['source'], 'adjustment': quote['adjustment']},
            'market_data_at': quote['observed_at']}, now=decision)
        if not valid:
            raise ValueError('Mangler fersk, ujustert og dokumentert utførelseskurs')
        venue = cycle['venues'][ticker]
        if venue not in opened:
            opened[venue] = market_status(venue, now=decision)['is_open']
        if not opened[venue]:
            raise ValueError('Kursgrunnlag utenfor dokumentert handelsøkt')
    for candidate in candidates:
        if at(candidate['decision_input_at']) > decision:
            raise ValueError('Fremtidig beslutningsgrunnlag')
        if any(not numeric(candidate.get(key), 0, 100) for key in
               ('investment_score', 'risk_score', 'data_quality_score')):
            raise ValueError('Mangler verifiserte beslutningsscore')


def validate_sessions(sessions, *, now, after=None):
    if not isinstance(sessions, list) or not 0 < len(sessions) <= 3 * MIN_SESSIONS:
        raise ValueError('Datapakken må inneholde én til 120 handelsdager')
    previous = after
    for row in sessions:
        decision, observed, closed = (at(row[k]) for k in ('decision_at', 'observed_at', 'closed_at'))
        if not observed <= decision < closed <= now or (previous is not None and (decision <= previous or observed <= previous)):
            raise ValueError('Overlapp, fremtidig observasjon eller ugyldig tidsrekkefølge')
        previous = closed
        day = date.fromisoformat(row['session'])
        if row['regime'] not in REGIMES or at(row['regime_observed_at']) > decision:
            raise ValueError('Markedsregimet er ukjent eller bruker fremtidige data')
        if day != closed.date() or day != decision.date() or day.weekday() >= 5:
            raise ValueError('Feil handelsdag')
        refs = row['source_refs']
        if any(not REFERENCE.fullmatch(refs.get(key, '')) for key in EVIDENCE_FIELDS):
            raise ValueError('Alle datakilder må ha godkjent dokumentfingeravtrykk')
        # This adapter has no counterfactual entitlement rule for corporate actions.
        if row['corporate_actions'] != [] or row['coverage'] != 'COMPLETE_NO_CORPORATE_ACTIONS':
            raise ValueError('Mangler full dekning eller porteføljebehandling av selskapsbegivenheter')
        cycles = row['cycles']
        if not 0 < len(cycles) <= 96:
            raise ValueError('Mangler fullstendig beslutningsbane')
        times = [at(cycle['decision_at']) for cycle in cycles]
        if times != sorted(set(times)) or not decision == times[0] <= times[-1] < closed:
            raise ValueError('Beslutningsbanen har ugyldig rekkefølge eller tidsavgrensning')
        if row['expected_cycle_times'] != [cycle['decision_at'] for cycle in cycles]:
            raise ValueError('En eller flere ordinære beslutninger mangler i perioden')
        for cycle, timestamp in zip(cycles, times):
            _validate_cycle(cycle, decision=timestamp)


def _replay_days(draft, rows, settings):
    from itertools import accumulate
    from math import prod
    from services.restart_trading import learning_replay_opening, replay_autonomy_sessions

    cycles = [{**cycle, 'session': f'{row["session"]}-{i}'} for row in rows
              for i, cycle in enumerate(row['cycles'])]
    opening = learning_replay_opening(draft, cycles[0]['decision_at'])
    points = replay_autonomy_sessions(opening, cycles, settings)
    boundaries = [0, *accumulate(len(row['cycles']) for row in rows)]
    result = []
    for start, end in zip(boundaries, boundaries[1:]):
        day = points[start:end]
        result.append({'return': prod(1 + cycle['return'] for cycle in day) - 1,
                       'capital_utilization': day[-1]['capital_utilization'],
                       'cost_nok': sum(cycle['cost_nok'] for cycle in day),
                       'trades': sum(cycle['trades'] for cycle in day),
                       'closed_pnl_nok': [pnl for cycle in day for pnl in cycle['closed_pnl_nok']]})
    return result


def build_pairs(packet, draft, parameter, config, *, strategy_id, now, after=None, sensitivity=True,
                replay_arm=None):
    from learning_runtime import validate

    if packet['strategy_id'] != strategy_id or packet['config_sha256'] != checksum(config):
        raise ValueError('Strategi- eller konfigurasjonsversjonen er endret')
    sessions = packet['sessions']
    if packet['expected_sessions'] != [row['session'] for row in sessions]:
        raise ValueError('En eller flere økter mangler i den arkiverte kalenderen')
    validate_sessions(sessions, now=now, after=after)
    # The runtime validator also walks nested dated quotes, reports and features.
    for row in sessions:
        for cycle in row['cycles']:
            frame = {'engine': 'AUTONOMY', 'at': cycle['decision_at'], 'config': config,
                     'candidates': cycle['candidates']}
            frame['sha256'] = checksum(frame)
            validate(frame, strict=True)
    values = PARAMETERS[parameter].candidates(config[parameter])
    if len(values) != 2:
        raise ValueError('To tillatte verdier kreves for sensitivitetsanalyse')
    run_arm = replay_arm or _replay_days
    paired, neighbors = [], []
    for offset in range(0, len(sessions), MIN_SESSIONS):
        rows = sessions[offset:offset + MIN_SESSIONS]
        champion_rows = run_arm(draft, rows, config)
        challenger_rows = run_arm(draft, rows, {**config, parameter: values[0]})
        neighbor_rows = (run_arm(draft, rows, {**config, parameter: values[1]})
                         if sensitivity else [None] * len(rows))
        for row, champion, challenger, neighbor in zip(rows, champion_rows, challenger_rows, neighbor_rows):
            common = {key: row[key] for key in ('session', 'observed_at', 'decision_at', 'closed_at',
                                               'regime', 'source_refs')}
            common.update(contract=CONTRACT, strategy_id=strategy_id, config_sha256=checksum(config),
                          champion=champion)
            paired.append(dict(common, challenger=challenger))
            if neighbor is not None:
                neighbors.append(dict(common, challenger=neighbor))
    return paired, neighbors
