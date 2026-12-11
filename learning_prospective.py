"""Bounded production observations. Only reviewed intake can qualify a session."""
from datetime import date, timedelta
import json

from learning_evidence import at
from learning_experiments import checksum
from learning_weekly_runtime import ROOT
from services.restart_payload_archive_values import LazyPayload

STATUS = ROOT + 'prospective.json'
PREFIX = ROOT + 'prospective_days/'
DAY_BUDGET = 64 * 1024
TOTAL_BUDGET = 24 * 1024**2
ADMISSION_DAYS = 14
MAX_DAYS = 366


def _reference(event):
    reference = {'kind': event['kind'], 'sequence': event['sequence'], 'sha256': event['hash']}
    payload = event['payload']
    if isinstance(payload, LazyPayload):
        reference['payload'] = dict(payload.reference)
    return reference


def _collect_day(chosen, day):
    from services.autonomy_nok_companion import preparation_key

    account = chosen['bundle']['accounts']['autonomy']
    runs, events, issues = [], [], set()
    for event in account['events']:
        kind = event['kind']
        if kind not in {'STRATEGY_RUN', 'FILL', 'ECONOMIC_EVENT'}:
            continue
        payload = event['payload']
        if at(payload['at']).date() != day:
            continue
        ref = {**_reference(event), 'at': payload['at']}
        if kind != 'STRATEGY_RUN':
            events.append(ref)
            continue
        request, result = payload['request'], payload['result']
        strategy_input = request['strategy_input']
        candidates = strategy_input['candidates'] if isinstance(strategy_input, dict) else strategy_input
        quotes = request['evidence']
        if isinstance(strategy_input, dict) and strategy_input.get('evidence_blocks'):
            issues.add('BLOKKERTE_KANDIDATER')
        if not result.get('execution_integrity', {}).get('ok'):
            issues.add('UTFØRELSESINTEGRITET')
        if not all(item.get('decision_input_at') for item in candidates):
            issues.add('MANGLER_TIDSSTEMPLET_BESLUTNINGSGRUNNLAG')
        ref.update(request_sha256=payload['request_sha256'], parameters_sha256=checksum(request['settings']),
                   candidates=len(candidates), quotes=len(quotes),
                   signal_sha256=checksum(candidates), outcomes_sha256=checksum(result.get('decisions', [])))
        run_id = request.get('run_id')
        if run_id:
            ref['preparation_key'] = preparation_key(chosen, run_id)
        runs.append(ref)
    if not runs:
        issues.add('MANGLER_NOK_KJØRING')
    # A signed journal proves the observed account and candidates, not the full exchange universe.
    issues.update({'MANGLER_UAVHENGIG_UNIVERSDEKNING', 'MANGLER_VERIFISERT_LIKVIDITETSDEKNING',
                   'MANGLER_FULLSTENDIG_SELSKAPSHENDELSESKILDE'})
    return {'session': day.isoformat(), 'period_id': chosen['bundle']['period_id'],
            'runs': runs, 'outcome_events': events, 'quality': 'OBSERVERT',
            'issues': sorted(issues)}


def advance(service, *, now):
    """Save at most one closed UTC day, preserving gaps in the collection window."""
    from services.production_restart import selected_snapshot

    settings = service.read_json('controlled_learning/state.json', {}) or {}
    if settings.get('emergency_stop') or settings.get('enabled') is False:
        return {'status': 'PAUSED'}
    state = service.read_json(STATUS, {}) or {}
    yesterday = now.date() - timedelta(days=1)
    # Initialize at the first full day after enabling the collector.
    if not state:
        state = {'started_at': now.isoformat(), 'next_day': (now.date() + timedelta(days=1)).isoformat(),
                 'days': 0, 'bytes': 0, 'observed': 0, 'gaps': 0}
        service.write_json(STATUS, state)
        return {'status': 'COLLECTION_STARTED'}
    day = date.fromisoformat(state['next_day'])
    if day > yesterday:
        return {'status': 'WAITING_FOR_CLOSED_DAY'}
    if state['days'] >= MAX_DAYS:
        return {'status': 'COLLECTION_BUDGET_REACHED'}
    if state.get('attempt_day') == day.isoformat() and state.get('attempts', 0) >= 2:
        row = {'session': day.isoformat(), 'quality': 'UFULLSTENDIG', 'issues': ['JOURNALLESING_AVBRUTT']}
    elif yesterday - day >= timedelta(days=ADMISSION_DAYS):
        row = {'session': day.isoformat(), 'quality': 'UFULLSTENDIG', 'issues': ['UTLØPT_INNSAMLINGSFRIST']}
    else:
        attempts = state.get('attempts', 0) if state.get('attempt_day') == day.isoformat() else 0
        service.write_json(STATUS, {**state, 'attempt_day': day.isoformat(), 'attempts': attempts + 1})
        try:
            with selected_snapshot('autonomy', storage=service) as chosen:
                if not chosen:
                    return {'status': 'WAITING_FOR_VERIFIED_NOK_JOURNAL'}
                row = _collect_day(chosen, day)
        except (ValueError, OSError, KeyError) as exc:
            detail = {'status': 'JOURNALVERIFISERING_BLOKKERT', 'error': type(exc).__name__}
            service.write_json(STATUS, {**state, 'last_status': detail})
            return detail

    if not row.get('runs'):
        row['quality'] = 'UFULLSTENDIG'
    size = len(json.dumps(row, ensure_ascii=False).encode())
    if size > DAY_BUDGET:
        row = {'session': day.isoformat(), 'quality': 'UFULLSTENDIG', 'issues': ['DAGSBUDSJETT_OVERSKREDET']}
        size = len(json.dumps(row, ensure_ascii=False).encode())
    if state['bytes'] + size > TOTAL_BUDGET:
        return {'status': 'COLLECTION_BUDGET_REACHED'}
    key = PREFIX + day.isoformat() + '.json'
    updated = {**state, 'next_day': (day + timedelta(days=1)).isoformat(), 'days': state['days'] + 1,
               'bytes': state['bytes'] + size, 'observed': state['observed'] + (row['quality'] == 'OBSERVERT'),
               'gaps': state['gaps'] + (row['quality'] == 'UFULLSTENDIG'),
               'last': {'session': day.isoformat(), 'quality': row['quality'], 'issues': row['issues']}}
    updated.pop('attempt_day', None)
    updated.pop('attempts', None)
    updated.pop('last_status', None)
    if service.using_postgres():
        service.write_json_documents({STATUS: updated}, immutable={key: row})
    else:
        if service.write_json_immutable(key, row) != row:
            raise ValueError('Prospektiv observasjon er allerede lagret med annet innhold')
        service.write_json(STATUS, updated)
    return {'status': 'DAY_RECORDED', **updated['last']}
