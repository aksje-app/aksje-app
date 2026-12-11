"""Advance reviewed Autonomy replay in bounded, restartable folds."""
from datetime import datetime, timedelta, timezone
import json
from time import process_time

from learning_evidence import CONTRACT, MIN_SESSIONS, at
from learning_experiments import checksum
from learning_parameter_registry import PARAMETERS
from learning_replay_evidence import _replay_days, build_pairs
from learning_source_intake import active_campaign, load_source, market_dates, restore_forward_cycles
from learning_weekly_runtime import INPUTS, ROOT, STATE, production_profile, register_evidence_locked

PROGRESS = ROOT + 'intake_progress.json'
SUMMARY = ROOT + 'intake_summary.json'
JOURNAL_STATUS = ROOT + 'intake_journal.json'
MAX_CHECKPOINT = 2 * 1024**2
READY = {'KLAR FOR SKYGGESTEST', 'LOVENDE – KREVER MER TESTING'}
ARM_SOFT_CPU_SECONDS = 35


class ReplayDeferred(Exception):
    """A completed arm can be reused in the next worker invocation."""



def forward_calendar(markets, after):
    """Freeze the first 40 full trading days after the history decision."""
    start = at(after).date() + timedelta(days=1)
    end = start + timedelta(days=100)
    window = market_dates(markets, start, end)[:MIN_SESSIONS]
    if len(window) != MIN_SESSIONS:
        raise ValueError('Børskalenderen kunne ikke avgrense skyggevinduet')
    return window


def journal_shadow_matches(receipt, history, campaign):
    """Require the frozen calendar and the active campaign's admitted journal sources."""
    if not campaign or not history or not receipt.get('shadow_frozen_at'):
        return False
    if (receipt.get('campaign_id') != campaign['id'] or history.get('campaign_id') != campaign['id']
            or history.get('history_packet_sha256') != checksum(campaign['history'])
            or at(receipt['shadow_frozen_at']) < at(history['frozen_at'])):
        return False
    dates = forward_calendar(campaign['markets'], receipt['shadow_frozen_at'])
    keys = [campaign['forward'].get(day) for day in dates]
    return (all(keys) and [row['session'] for row in receipt['shadow_rows']] == dates
            and receipt.get('shadow_packet_sha256') == checksum(keys))


def _save(service, progress, status, **detail):
    progress['summary'] = {'status': status, **detail}
    size = len(json.dumps(progress, ensure_ascii=False).encode())
    if size > MAX_CHECKPOINT:
        raise ValueError('Replay-sjekkpunktet overskrider minnebudsjettet')
    if service.using_postgres():
        service.write_json_documents({PROGRESS: progress, SUMMARY: progress['summary']})
    else:
        service.write_json(PROGRESS, progress)
        service.write_json(SUMMARY, progress['summary'])
    return progress['summary']


def _receipt_metadata(service, progress, name, key):
    cache = progress.setdefault('receipts', {})
    cached = cache.get(name)
    if cached and cached['key'] == key:
        return cached
    receipt = service.read_json(key) or {}
    metadata = {field: receipt.get(field) for field in ('campaign_id', 'history_key', 'strategy_id', 'config_sha256')}
    metadata['key'] = key
    cache[name] = metadata
    return metadata


def _select_task(service, progress, campaign, config, state, inputs):
    plans = progress['plans']
    waiting = {}
    for name, result in (state.get('latest', {}).get('rows') or {}).items():
        if name not in PARAMETERS or result.get('status') not in READY:
            continue
        history_key = inputs.get(name)
        if not history_key or result.get('evidence_key') != history_key:
            continue
        result_source = _receipt_metadata(service, progress, name, history_key)
        if (result_source.get('campaign_id') != campaign['id'] or result_source.get('history_key')
                or progress['failed'].get(f'{name}:shadow')):
            continue
        plan = plans.get(name)
        if not plan or plan['history_key'] != history_key:
            frozen = result['tested_at']
            plan = {'history_key': history_key, 'frozen_at': frozen,
                    'dates': forward_calendar(campaign['markets'], frozen)}
            plans[name] = plan
        missing = [day for day in plan['dates'] if day not in campaign['forward']]
        if missing:
            waiting[name] = {'received': MIN_SESSIONS - len(missing), 'next_missing': missing[0]}
            continue
        return {'parameter': name, 'phase': 'shadow', **plan}, waiting

    for name, spec in PARAMETERS.items():
        if len(spec.candidates(config[name])) != 2 or progress['failed'].get(f'{name}:history'):
            continue
        prior_key = inputs.get(name)
        prior = _receipt_metadata(service, progress, name, prior_key) if prior_key else None
        if (prior and prior.get('strategy_id') == campaign['strategy_id']
                and prior.get('config_sha256') == campaign['config_sha256'] and prior.get('campaign_id') == campaign['id']):
            continue
        return {'parameter': name, 'phase': 'history', 'expected_key': prior_key,
                'part': 0, 'rows': [], 'sensitivity': []}, waiting
    return None, waiting


def advance_one(service, *, now=None):
    """Run at most one historical fold or one matured shadow window."""
    now = now or datetime.now(timezone.utc)
    campaign = active_campaign(service)
    if not campaign:
        return {'status': 'NO_REGISTERED_SOURCES'}
    settings = service.read_json('controlled_learning/state.json', {}) or {}
    if settings.get('emergency_stop') or settings.get('enabled') is False:
        return {'status': 'PAUSED'}
    config, strategy = production_profile(service)
    config_hash = checksum(config)
    if campaign['strategy_id'] != strategy or campaign['config_sha256'] != config_hash:
        return {'status': 'STALE_SOURCE_PROFILE'}
    progress = service.read_json(PROGRESS, {}) or {}
    if progress.get('campaign_id') != campaign['id']:
        progress = {'campaign_id': campaign['id'], 'failed': {}, 'plans': {}}
    state = service.read_json(STATE, {}) or {}
    inputs = service.read_json(INPUTS, {}) or {}
    task = progress.get('task')
    expected = (task or {}).get('expected_key', (task or {}).get('history_key'))
    if task and inputs.get(task['parameter']) != expected:
        progress.pop('task')
        task = None
    waiting = (progress.get('summary') or {}).get('waiting', {})
    if not task:
        task, waiting = _select_task(service, progress, campaign, config, state, inputs)
        if not task:
            status = 'WAITING_FOR_FORWARD_SOURCES' if waiting else 'INTAKE_COMPLETE'
            summary = {'status': status, 'waiting': waiting, 'blocked': progress['failed']}
            if progress.get('summary') == summary:
                return summary
            return _save(service, progress, **summary)
        progress['task'] = task

    name, phase = task['parameter'], task['phase']
    if task.get('attempts', 0) >= 2:
        progress['failed'][f'{name}:{phase}'] = 'Replay avbrutt to ganger i samme del. Kontroller ressursbudsjett og kildestørrelse.'
        progress.pop('task')
        return _save(service, progress, 'REPLAY_BLOCKED', parameter=name, phase=phase,
                     waiting=waiting, blocked=progress['failed'])
    task['attempts'] = task.get('attempts', 0) + 1
    _save(service, progress, 'REPLAYING', parameter=name, phase=phase, waiting=waiting)
    if phase == 'history':
        offset = task['part'] * MIN_SESSIONS
        keys = campaign['history'][offset:offset + MIN_SESSIONS]
    else:
        keys = [campaign['forward'][day] for day in task['dates']]
    arms = task.setdefault('arms', {})
    advanced = False

    def replay_arm(draft, rows, settings):
        nonlocal advanced
        key = checksum(settings)
        if key in arms:
            return arms[key]
        if advanced and process_time() >= ARM_SOFT_CPU_SECONDS:
            raise ReplayDeferred
        arms[key] = _replay_days(draft, rows, settings)
        advanced = True
        task['attempts'] = 0
        _save(service, progress, 'ARM_CHECKPOINTED', parameter=name, phase=phase, waiting=waiting)
        return arms[key]

    try:
        draft = load_source(service, campaign['draft'])
        sessions = [load_source(service, key) for key in keys]
        after = at(task['frozen_at']) if phase == 'shadow' else None
        if phase == 'shadow':
            if any(not row.get('journal', {}).get('events') for row in sessions):
                raise ValueError('Skyggegrunnlaget mangler NOK-journalreferanse')
            decoded = sum(event.get('payload', {}).get('uncompressed_bytes', 0)
                          for row in sessions for event in row['journal']['events'])
            if decoded > 64 * 1024**2:
                raise ValueError('Skyggevinduets journalpayload overskrider replaybudsjettet')
            sessions = [restore_forward_cycles(service, row) for row in sessions]
        packet = {'strategy_id': strategy, 'config_sha256': config_hash, 'sessions': sessions,
                  'expected_sessions': task.get('dates', [row['session'] for row in sessions])}
        paired, sensitivity = build_pairs(packet, draft, name, config, strategy_id=strategy, now=now,
                                         after=after, sensitivity=phase == 'history', replay_arm=replay_arm)
    except ReplayDeferred:
        return progress['summary']
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        progress['failed'][f'{name}:{phase}'] = str(exc)[:200]
        progress.pop('task')
        return _save(service, progress, 'REPLAY_BLOCKED', parameter=name, phase=phase,
                     waiting=waiting, blocked=progress['failed'])

    receipt = {'contract': CONTRACT, 'parameter': name, 'strategy_id': strategy,
               'config_sha256': config_hash, 'values': PARAMETERS[name].candidates(config[name]),
               'draft_sha256': checksum(draft), 'campaign_id': campaign['id']}
    if phase == 'history':
        task['part'] += 1
        task['attempts'] = 0
        task.pop('arms', None)
        task['rows'].extend(paired)
        task['sensitivity'].extend(sensitivity)
        if task['part'] < 3:
            return _save(service, progress, 'CHECKPOINTED', parameter=name, phase=phase,
                         folds=task['part'], waiting=waiting)
        receipt.update(frozen_at=now.isoformat(), history_packet_sha256=checksum(campaign['history']),
                       rows=task['rows'], sensitivity=task['sensitivity'])
    else:
        receipt.update(history_key=task['history_key'], shadow_rows=paired,
                       shadow_packet_sha256=checksum(keys), shadow_frozen_at=task['frozen_at'])
    register_evidence_locked(service, name, receipt, expected=task.get('expected_key', task.get('history_key')))
    progress.pop('task')
    return _save(service, progress, 'EVIDENCE_PUBLISHED', parameter=name, phase=phase, waiting=waiting)
