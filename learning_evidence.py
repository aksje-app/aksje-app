"""Qualification and decision gates for paired, cost-net strategy replays."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from math import isfinite, sqrt
from random import Random
from statistics import mean, stdev

from learning_experiments import checksum
from learning_parameter_registry import PARAMETERS

CONTRACT = 'learning-2/paired-nok-v1'
MIN_SESSIONS = 40
MIN_EXITS = 20
MIN_REGIME_SESSIONS = 10
REGIMES = {'UP', 'DOWN', 'SIDEWAYS'}
EVIDENCE_FIELDS = ('point_in_time', 'session_calendar', 'complete_universe',
                   'execution_quotes', 'fx', 'corporate_actions', 'liquidity',
                   'cost_policy', 'slippage', 'decision_inputs', 'closed_fills')


def at(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not result.tzinfo:
        raise ValueError('Tidspunkt mangler tidssone')
    return result.astimezone(timezone.utc)


def numeric(value, lower, upper):
    return type(value) in {int, float} and isfinite(value) and lower <= value <= upper


def qualify(rows, *, strategy_id, config_sha256, now):
    """Accept only linked records with a documented session and net NOK metrics."""
    from datetime import date
    valid, issues, seen = [], Counter(), set()
    for row in rows:
        try:
            if not isinstance(row, dict):
                raise ValueError('Invalid record')
            if row.get('contract') != CONTRACT or row.get('strategy_id') != strategy_id or row.get('config_sha256') != config_sha256:
                issues['Ufullstendig: versjonert NOK-grunnlag for gjeldende Champion'] += 1
                continue
            source = row.get('source_refs') or {}
            missing = [field for field in EVIDENCE_FIELDS if not isinstance(source.get(field), str) or not source[field].strip()]
            if missing:
                issues.update('Ufullstendig: ' + field for field in missing)
                continue
            observed, decision, closed = (at(row[key]) for key in ('observed_at', 'decision_at', 'closed_at'))
            session = date.fromisoformat(row['session'])
            if not observed <= decision < closed or decision > now or session != closed.date() or session.weekday() >= 5:
                raise ValueError('Invalid point-in-time interval')
            if closed > now:
                issues['Foreløpig: venter på handelsdagens avslutning'] += 1
                continue
            if row['regime'] not in REGIMES:
                raise ValueError('Unknown market regime')
            for side in ('champion', 'challenger'):
                arm = row[side]
                if (not numeric(arm['return'], -.999999, 10) or not numeric(arm['cost_nok'], 0, 1e12)
                        or not numeric(arm['capital_utilization'], 0, 1)
                        or type(arm['trades']) is not int or not 0 <= arm['trades'] <= 10000
                        or not isinstance(arm['closed_pnl_nok'], list) or len(arm['closed_pnl_nok']) > arm['trades']
                        or any(not numeric(p, -1e12, 1e12) for p in arm['closed_pnl_nok'])):
                    raise ValueError('Invalid paired accounting')
            identity = row['session']
            if identity in seen:
                # Repeated sessions cannot increase sample size. Conflicting
                # versions are handled by the immutable input fingerprint.
                issues['Duplikat: handelsdag'] += 1
                continue
            seen.add(identity)
            valid.append(row)
        except (KeyError, AttributeError, TypeError, ValueError, OverflowError):
            issues['Ugyldig: tidsrekkefølge eller NOK-regnskap'] += 1
    return sorted(valid, key=lambda row: row['session']), dict(issues)


def metrics(rows, side):
    records = [row[side] for row in rows]
    r = [item['return'] for item in records]
    pnl = [p for item in records for p in item['closed_pnl_nok']]
    gains, losses = [p for p in pnl if p > 0], [p for p in pnl if p < 0]
    value = peak = 1.0
    drawdown = 0.0
    for change in r:
        value *= 1 + change
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    deviation = stdev(r) if len(r) > 1 else 0
    downside = sqrt(mean(min(0, x) ** 2 for x in r))
    return {'return_pct': 100 * (value - 1), 'max_drawdown_pct': 100 * drawdown,
            'sharpe': sqrt(252) * mean(r) / deviation if deviation else None,
            'sortino': sqrt(252) * mean(r) / downside if downside else None,
            'profit_factor': sum(gains) / -sum(losses) if losses else None,
            'expectancy_nok': mean(pnl) if pnl else None,
            'win_pct': 100 * len(gains) / len(pnl) if pnl else None,
            'average_gain_nok': mean(gains) if gains else None,
            'average_loss_nok': mean(losses) if losses else None,
            'closed_trades': len(pnl), 'trades': sum(item['trades'] for item in records),
            'capital_utilization_pct': 100 * mean(item['capital_utilization'] for item in records),
            'cost_nok': sum(item['cost_nok'] for item in records)}


def compare(rows, *, family_size):
    """One-sided family-adjusted moving-block bootstrap of paired session returns."""
    arms = {side: metrics(rows, side) for side in ('champion', 'challenger')}
    delta = [r['challenger']['return'] - r['champion']['return'] for r in rows]
    block = 5
    blocks = [sum(delta[i:i + block]) for i in range(len(delta) - block + 1)]
    rng = Random(20261211)
    draws = sorted(sum(rng.choices(blocks, k=len(delta) // block)) / (block * (len(delta) // block))
                   for _ in range(10000))
    alpha = .05 / family_size
    return {**arms, 'sessions': len(rows), 'start': rows[0]['session'], 'end': rows[-1]['session'],
            'return_difference_pp': arms['challenger']['return_pct'] - arms['champion']['return_pct'],
            'mean_session_difference_pp': 100 * mean(delta),
            'lower_bound_session_pp': 100 * draws[int(alpha * len(draws))],
            'alpha': alpha, 'block_sessions': block, 'bootstrap_draws': len(draws)}


def sufficient(rows):
    return len(rows) >= MIN_SESSIONS and all(
        sum(len(row[side]['closed_pnl_nok']) for row in rows) >= MIN_EXITS
        for side in ('champion', 'challenger'))


def acceptable(result):
    base, variant = result['champion'], result['challenger']
    return (result['return_difference_pp'] > 0 and result['lower_bound_session_pp'] > 0
            and variant['max_drawdown_pct'] <= base['max_drawdown_pct']
            and base['sharpe'] is not None and variant['sharpe'] is not None
            and variant['sharpe'] >= base['sharpe'])


def evaluate(rows, sensitivity, *, frozen_at, now):
    """Fixed chronological folds and holdout followed by a prospective shadow window."""
    family_size = 2 * len(PARAMETERS) * 6
    historical = [r for r in rows if at(r['closed_at']) < frozen_at]
    # Intervals can span a decision and its closing mark. Purge any overlap
    # with the earlier segment, including across the model freeze date.
    folds = [historical[i * MIN_SESSIONS:(i + 1) * MIN_SESSIONS] for i in range(3)]
    if any(not sufficient(fold) for fold in folds):
        return {'status': 'MANGLER DATAGRUNNLAG',
                'reason': 'Tre adskilte perioder krever hver 40 handelsdager og minst 20 avsluttede handler per arm.'}
    if any(at(right[0]['decision_at']) <= at(left[-1]['closed_at']) for left, right in zip(folds, folds[1:])):
        return {'status': 'AVVIST – UTILSTREKKELIG ROBUSTHET', 'reason': 'Testperiodenes beslutnings- og utfallsvinduer overlapper.'}
    periods = {name: compare(part, family_size=family_size) for name, part in zip(('walk_forward_1', 'walk_forward_2', 'holdout'), folds)}
    historical = [row for fold in folds for row in fold]
    result = {'periods': periods, 'historical_sha256': checksum(historical)}
    if any(p['challenger']['max_drawdown_pct'] > p['champion']['max_drawdown_pct'] for p in periods.values()):
        return {**result, 'status': 'AVVIST – ØKT RISIKO', 'reason': 'Større verdifall i minst én historisk periode.'}
    if all(p['return_difference_pp'] <= 0 for p in periods.values()):
        return {**result, 'status': 'INGEN DOKUMENTERT FORBEDRING', 'reason': 'Behold Champion. Ingen periode viser positiv netto forskjell.'}
    regimes = Counter(r['regime'] for r in historical)
    paired_regime_deltas = {regime: 100 * mean(r['challenger']['return'] - r['champion']['return']
                                             for r in historical if r['regime'] == regime) for regime in regimes}
    result.update(regimes=dict(regimes), regime_mean_session_difference_pp=paired_regime_deltas)
    overlap = {r['session']: r for r in sensitivity}
    matched = [overlap[r['session']] for r in historical if r['session'] in overlap
               and overlap[r['session']]['champion'] == r['champion']
               and overlap[r['session']]['source_refs'] == r['source_refs']]
    if (not all(acceptable(p) for p in periods.values())
            or sum(count >= MIN_REGIME_SESSIONS for count in regimes.values()) < 2
            or min(paired_regime_deltas.values()) < 0
            or len(matched) != len(historical)):
        return {**result, 'status': 'AVVIST – UTILSTREKKELIG ROBUSTHET',
                'reason': 'Kravene til uavhengige perioder, regimer eller matchet naboverdi er ikke innfridd.'}
    result['sensitivity'] = compare(matched, family_size=family_size)
    if not acceptable(result['sensitivity']):
        return {**result, 'status': 'AVVIST – UTILSTREKKELIG ROBUSTHET', 'reason': 'Naboverdien støtter ikke resultatet.'}
    shadow = [r for r in rows if at(r['decision_at']) > frozen_at][:MIN_SESSIONS]
    if not shadow:
        return {**result, 'status': 'KLAR FOR SKYGGESTEST', 'reason': 'Venter på beslutninger registrert etter frysingen.'}
    if not sufficient(shadow):
        return {**result, 'status': 'LOVENDE – KREVER MER TESTING',
                'reason': 'Skyggeutvalget har for få avsluttede handler eller økter.', 'shadow_sessions': len(shadow)}
    shadow_result = compare(shadow, family_size=family_size)
    result.update(shadow=shadow_result, shadow_sha256=checksum(shadow))
    if not acceptable(shadow_result):
        return {**result, 'status': 'AVVIST – UTILSTREKKELIG ROBUSTHET', 'reason': 'Uavhengige skyggedata bekrefter ikke resultatet.'}
    if now - at(shadow[-1]['closed_at']) > timedelta(days=30):
        return {**result, 'status': 'MANGLER DATAGRUNNLAG', 'reason': 'Skyggeresultatet er eldre enn 30 dager.'}
    return {**result, 'status': 'KLAR FOR BRUKERVURDERING',
            'reason': 'Netto forbedring i historiske perioder, ved naboverdi og i låst skyggeperiode. Vurder endringen i Autonomi.'}
