"""Build paired session evidence from reviewed point-in-time inputs and the NOK ledger."""
from datetime import timedelta
from hashlib import sha256
import json
import re

from learning_evidence import CONTRACT, EVIDENCE_FIELDS, MIN_SESSIONS, at, numeric
from learning_experiments import checksum
from learning_parameter_registry import PARAMETERS

REFERENCE = re.compile(r'[a-f0-9]{64}')


def read_packet(path, limit=32 * 1024**2):
    with path.open('rb') as handle:
        raw = handle.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Datapakken overskrider størrelsesgrensen')
    return json.loads(raw), sha256(raw).hexdigest()


def validate_sessions(sessions, *, now, after=None):
    from datetime import date
    from market_hours import market_status
    from scanner_fresh_quote import validate_execution_quote
    if not isinstance(sessions, list) or not 0 < len(sessions) <= 3 * MIN_SESSIONS:
        raise ValueError('Datapakken må inneholde én til 120 handelsdager')
    previous = after
    for row in sessions:
        decision, observed, closed = (at(row[k]) for k in ('decision_at', 'observed_at', 'closed_at'))
        if not observed <= decision < closed <= now or (previous is not None and decision <= previous):
            raise ValueError('Overlapp, fremtidig observasjon eller ugyldig tidsrekkefølge')
        previous = closed
        day = date.fromisoformat(row['session'])
        if at(row['regime_observed_at']) > decision:
            raise ValueError('Markedsregimet er klassifisert med fremtidige data')
        if day != closed.date() or day != decision.date() or day.weekday() >= 5:
            raise ValueError('Feil handelsdag')
        refs = row['source_refs']
        if any(not REFERENCE.fullmatch(refs.get(key, '')) for key in EVIDENCE_FIELDS):
            raise ValueError('Alle datakilder må ha godkjent dokumentfingeravtrykk')
        # This adapter has no counterfactual entitlement rule for corporate actions.
        if row['corporate_actions'] != [] or row['coverage'] != 'COMPLETE_NO_CORPORATE_ACTIONS':
            raise ValueError('Mangler full dekning eller porteføljebehandling av selskapsbegivenheter')
        quotes, candidates = row['quotes'], row['candidates']
        tickers = [candidate['ticker'] for candidate in candidates]
        if not quotes or len(quotes) > 1500 or len(set(tickers)) != len(tickers) or not set(tickers) <= set(quotes):
            raise ValueError('Ufullstendig eller duplisert kandidatgrunnlag')
        for ticker, quote in quotes.items():
            if not numeric(row['liquidity_shares'].get(ticker), 1, 1e12):
                raise ValueError('Mangler dokumentert likviditet')
            if not quote.get('cost_policy', {}).get('slippage', {}).get('source_ref'):
                raise ValueError('Mangler eksplisitt dokumentert slippage')
            quote_at = at(quote['observed_at'])
            valid, _ = validate_execution_quote(quote['price'], {'execution_quote': {
                'price': quote['price'], 'market_data_at': quote['observed_at'],
                'source': quote['source'], 'adjustment': quote['adjustment']},
                'market_data_at': quote['observed_at']}, now=decision)
            if not valid or quote_at > decision or decision - quote_at > timedelta(minutes=15):
                raise ValueError('Mangler fersk, ujustert og dokumentert utførelseskurs')
            venue = row['venues'][ticker]
            if not market_status(venue, now=decision)['is_open']:
                raise ValueError('Kursgrunnlag utenfor dokumentert handelsøkt')
        for candidate in candidates:
            if not at(candidate['decision_input_at']) <= decision:
                raise ValueError('Fremtidig beslutningsgrunnlag')
            if any(not numeric(candidate.get(key), 0, 100) for key in
                   ('investment_score', 'risk_score', 'data_quality_score')):
                raise ValueError('Mangler verifiserte beslutningsscore')


def build_pairs(packet, draft, parameter, config, *, strategy_id, now, after=None):
    from services.restart_trading import replay_autonomy_sessions
    from learning_runtime import validate

    if packet['strategy_id'] != strategy_id or packet['config_sha256'] != checksum(config):
        raise ValueError('Strategi- eller konfigurasjonsversjonen er endret')
    sessions = packet['sessions']
    validate_sessions(sessions, now=now, after=after)
    # The runtime validator also walks nested dated quotes, reports and features.
    for session in sessions:
        frame = {'engine': 'AUTONOMY', 'at': session['decision_at'], 'config': config,
                 'candidates': session['candidates']}
        frame['sha256'] = checksum(frame)
        validate(frame)
    values = PARAMETERS[parameter].candidates(config[parameter])
    if len(values) != 2:
        raise ValueError('To tillatte verdier kreves for sensitivitetsanalyse')
    paired, sensitivity = [], []
    for offset in range(0, len(sessions), MIN_SESSIONS):
        rows = sessions[offset:offset + MIN_SESSIONS]
        arms = [replay_autonomy_sessions(draft, rows, settings) for settings in
                (config, {**config, parameter: values[0]}, {**config, parameter: values[1]})]
        for row, champion, challenger, neighbor in zip(rows, *arms):
            common = {key: row[key] for key in ('session', 'observed_at', 'decision_at', 'closed_at',
                                               'regime', 'source_refs')}
            common.update(contract=CONTRACT, strategy_id=strategy_id, config_sha256=checksum(config),
                          champion=champion)
            paired.append(dict(common, challenger=challenger))
            sensitivity.append(dict(common, challenger=neighbor))
    return paired, sensitivity
