"""Durable weekly parameter evaluation on the isolated learning worker."""
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from time import monotonic, process_time
from zoneinfo import ZoneInfo
import os
import resource

from learning_evidence import CONTRACT, at, evaluate, qualify
from learning_experiments import checksum
from learning_parameter_registry import PARAMETERS, UPSTREAM

OSLO = ZoneInfo('Europe/Oslo')
ROOT = 'controlled_learning/v2/'
STATE = ROOT + 'state.json'
INPUTS = ROOT + 'active_inputs.json'
ADVISORY_LOCK = 1245523311
CATCHUP = timedelta(days=3)
MAX_EVIDENCE_BYTES = 32 * 1024**2


def shadow_mode():
    """Unrecognized or missing configuration keeps parameter activation disabled."""
    return os.getenv('LEARNING_2_MODE', 'shadow').strip().lower() != 'governed'


def scheduled_slot(now):
    local = now.astimezone(OSLO)
    sunday = local.date() - timedelta(days=(local.weekday() + 1) % 7)
    due = datetime.combine(sunday, time(6), OSLO)
    if local < due:
        due -= timedelta(days=7)
    return due.strftime('%G-W%V'), due, due + timedelta(days=7)


@contextmanager
def worker_lock(service):
    if service.using_postgres():
        connection = service._conn()
        try:
            connection.autocommit = True
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_try_advisory_lock(%s)', (ADVISORY_LOCK,))
                locked = cursor.fetchone()[0]
            yield locked
        finally:
            connection.close()
    else:
        import fcntl
        from storage_architecture import runtime_data_path
        path = runtime_data_path('controlled_learning', 'v2_worker.lock')
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a') as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                yield True


def request_manual(service, actor):
    if not actor:
        raise PermissionError('Brukeridentitet mangler')
    now = datetime.now(timezone.utc).isoformat()

    def request(state):
        state = state or {}
        if not state.get('manual'):
            state['manual'] = {'requested_at': now, 'actor': actor}
        return state

    return service.mutate_json(STATE, request, default={})['manual']


def evaluation_inputs(service):
    datasets = service.read_json(INPUTS, {})
    if not isinstance(datasets, dict):
        return {}
    return {parameter: key for parameter, key in datasets.items()
            if parameter in PARAMETERS and isinstance(key, str) and key.startswith(ROOT + 'evidence/')}


def production_profile(service):
    from app_version import AUTONOMY_STRATEGY_VERSION_ID
    from services.production_routing import strategy_settings
    from runtime_identity import current_runtime_identity
    # strategy_settings resolves the authoritative signed fallback without running
    # load_parameters' historical migration (which can write production settings).
    stored = service.read_json('autonomous_portfolio/parameters.json', None)
    if not stored and service.using_postgres() and os.getenv('APP_ENVIRONMENT') == 'production':
        from services.production_restart import has_selection
        if not has_selection('autonomy', storage=service):
            raise ValueError('Gjeldende produksjonskonfigurasjon kan ikke bekreftes')
    config = strategy_settings('autonomy', storage=service, require_stored=False)
    identity = current_runtime_identity()
    return config, AUTONOMY_STRATEGY_VERSION_ID + ':' + identity['commit']


def dataset_key(data):
    return ROOT + 'evidence/' + checksum(data) + '.json'


def register_evidence(service, parameter, receipt, *, expected=None):
    with worker_lock(service) as acquired:
        if not acquired:
            raise RuntimeError('Arbeideren er aktiv. Prøv publisering etter kjøringen.')
        return register_evidence_locked(service, parameter, receipt, expected=expected)


def register_evidence_locked(service, parameter, receipt, *, expected=None):
    """Publish a compact receipt under the caller's learning lock."""
    key = dataset_key(receipt)
    def update(index):
        index = index or {}
        if index.get(parameter) == key:
            return index
        if index.get(parameter) != expected:
            raise ValueError('Datagrunnlaget ble endret. Les gjeldende revisjon og prøv igjen.')
        return {**index, parameter: key}
    import json
    size = len(json.dumps(receipt, ensure_ascii=False).encode())
    if parameter not in PARAMETERS or size > 2 * 1024**2:
        raise ValueError('Ugyldig eller for stort evidensdokument')
    if service.using_postgres():
        connection = service._conn()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '3s'")
                cursor.execute('SELECT coalesce(sum(octet_length(payload)), 0) FROM app_kv_store WHERE name LIKE %s',
                               (ROOT + 'evidence/%',))
                if cursor.fetchone()[0] + size > MAX_EVIDENCE_BYTES:
                    raise ValueError('Evidensarkivet nådde lagringsbudsjettet')
        finally:
            connection.close()
        service.write_json_documents({}, immutable={key: receipt}, mutate={INPUTS: update})
    else:
        service.write_json_immutable(key, receipt)
        service.mutate_json(INPUTS, update, default={})
    return key

def assess(parameter, config, strategy_id, key, receipt, now, *, history=None, campaign=None):
    spec = PARAMETERS[parameter]
    values = spec.candidates(config[parameter])
    result = {'parameter': parameter, 'label': spec.label, 'before': config[parameter],
              'test_values': values, 'required': spec.required, 'strategy_id': strategy_id,
              'config_sha256': checksum(config), 'tested_at': now.isoformat(),
              'method': 'NOK-ledger, blokkoppsampling og låst fremovertest'}
    if not key or not receipt or strategy_id.endswith(':ukjent'):
        return {**result, 'status': 'MANGLER DATAGRUNNLAG',
                'reason': 'Importer en kildeverifisert point-in-time pakke med NOK-kostnader og komplett markedskalender.'}
    if (not values or key != dataset_key(receipt) or receipt.get('contract') != CONTRACT
            or receipt.get('strategy_id') != strategy_id
            or receipt.get('config_sha256') != checksum(config)
            or receipt.get('parameter') != parameter or receipt.get('values') != values):
        return {**result, 'status': 'MANGLER DATAGRUNNLAG',
                'reason': 'Importert evidens må samsvare med gjeldende produksjonsversjon, konfigurasjon og tillatte testverdier.'}
    qualification = dict(strategy_id=strategy_id, config_sha256=checksum(config), now=now)
    if receipt.get('history_key'):
        if (not history or dataset_key(history) != receipt['history_key']
                or history.get('parameter') != parameter or history.get('config_sha256') != checksum(config)
                or history.get('strategy_id') != strategy_id):
            return {**result, 'status': 'MANGLER DATAGRUNNLAG',
                    'reason': 'Historisk bevisreferanse kan ikke verifiseres.'}
        from learning_source_replay import journal_shadow_matches
        if not journal_shadow_matches(receipt, history, campaign):
            return {**result, 'status': 'MANGLER DATAGRUNNLAG',
                    'reason': 'Skyggetesten krever de låste handelsdagene fra den verifiserte NOK-journalen.'}
        shadow_start = receipt['shadow_frozen_at']
        if any(at(row['observed_at']) <= at(shadow_start) for row in receipt['shadow_rows']):
            return {**result, 'status': 'MANGLER DATAGRUNNLAG',
                    'reason': 'Skyggeøktene ble observert før fremoverplanen ble låst.'}
        raw_rows = [*history['rows'], *receipt['shadow_rows']]
    else:
        history = receipt
        raw_rows = receipt['rows']
    rows, issues = qualify(raw_rows, **qualification)
    neighbors, neighbor_issues = qualify(history['sensitivity'], **qualification)
    qualified = {'qualified_sessions': len(rows), 'input_sessions': len(raw_rows),
                 'quality_issues': issues, 'sensitivity_quality_issues': neighbor_issues}
    combined = {**result, **qualified, 'evidence_key': key, 'after': values[0]}
    if issues or neighbor_issues:
        return {**combined, 'status': 'MANGLER DATAGRUNNLAG',
                'reason': 'Korriger avviste økter i kildepakken for å unngå selektiv eksklusjon.'}
    return {**combined, **evaluate(rows, neighbors, frozen_at=at(history['frozen_at']), now=now)}


def _state_update(service, **updates):
    return service.mutate_json(STATE, lambda state: {**(state or {}), **updates}, default={})


def database_measure(service):
    if not service.using_postgres():
        return {}
    connection = service._conn()
    try:
        connection.set_session(readonly=True)
        with connection.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '2s'")
            cursor.execute('SELECT pg_database_size(current_database())')
            size = cursor.fetchone()[0]
            cursor.execute("SELECT count(*), coalesce(sum(pg_column_size(payload)),0) FROM app_kv_store WHERE name LIKE %s", (ROOT + '%',))
            count, stored = cursor.fetchone()
        capacity = int(os.getenv('DATABASE_CAPACITY_BYTES', 5 * 1024**3))
        return {'database_bytes': size, 'capacity_bytes': capacity, 'learning_rows': count,
                'learning_stored_bytes': stored}
    finally:
        connection.close()


def _next_rows(strategy_id):
    return {name: {'parameter': name, 'label': label, 'required': required,
                   'reason': 'Ingen versjonert adapter som kan gjenskape parameterens effekt.',
                   'strategy_id': strategy_id, 'status': 'MANGLER DATAGRUNNLAG'}
            for name, (label, required) in UPSTREAM.items()}


def run(service, *, now=None, deadline=45):
    """Call inside worker_lock. Each completed parameter is checkpointed separately."""
    now = now or datetime.now(timezone.utc)
    started, cpu = monotonic(), process_time()
    state = service.read_json(STATE, {}) or {}
    week, due, next_due = scheduled_slot(now)
    checkpoint = state.get('job') or {}
    last = state.get('last_weekly') or {}
    if checkpoint.get('status') == 'RUNNING' and checkpoint.get('kind') == 'WEEKLY' and checkpoint['id'] != week:
        _state_update(service, job={**checkpoint, 'status': 'EXPIRED'})
        checkpoint = {}
    if checkpoint.get('status') == 'RUNNING' and not checkpoint.get('datasets'):
        _state_update(service, job={**checkpoint, 'status': 'WAITING_FOR_EVIDENCE'})
        checkpoint = {}
    if checkpoint.get('status') != 'RUNNING':
        settings = service.read_json('controlled_learning/state.json', {}) or {}
        manual = state.get('manual')
        automated = (settings.get('enabled', True) and settings.get('automatic_evaluation', True)
                     and not settings.get('emergency_stop', False))
        weekly_due = automated and last.get('id') != week and now <= due + CATCHUP
        if settings.get('emergency_stop') or (not weekly_due and not manual):
            return {'status': 'NOT_DUE', 'next_due': next_due.isoformat()}
        datasets = evaluation_inputs(service)
        if not datasets:
            return {'status': 'WAITING_FOR_EVIDENCE', 'next_due': next_due.isoformat()}
        config, strategy = production_profile(service)
        checkpoint = {'id': week if weekly_due else 'MANUAL-' + manual['requested_at'],
                      'kind': 'WEEKLY' if weekly_due else 'MANUAL', 'status': 'RUNNING',
                      'started_at': now.isoformat(), 'config': config, 'strategy_id': strategy,
                      'datasets': datasets, 'rows': {},
                      'next_due': next_due.isoformat()}
        _state_update(service, job=checkpoint)
    config, strategy = (checkpoint['config'], checkpoint['strategy_id']) if checkpoint['started_at'] == now.isoformat() else production_profile(service)
    settings = service.read_json('controlled_learning/state.json', {}) or {}
    if settings.get('emergency_stop') or (checkpoint['kind'] == 'WEEKLY'
            and (not settings.get('enabled', True) or not settings.get('automatic_evaluation', True))):
        return {'status': 'PAUSED'}
    if config != checkpoint['config'] or strategy != checkpoint['strategy_id']:
        _state_update(service, job={**checkpoint, 'status': 'STALE_PROFILE'})
        return {'status': 'STALE_PROFILE'}
    config_sha256 = checksum(config)
    from learning_source_intake import active_campaign
    campaign = active_campaign(service)
    for parameter in PARAMETERS:
        if parameter in checkpoint['rows'] or not checkpoint['datasets'].get(parameter):
            continue
        if monotonic() - started >= deadline:
            return {'status': 'CHECKPOINTED', 'completed': len(checkpoint['rows'])}
        key = checkpoint['datasets'].get(parameter)
        prior = (state.get('latest') or {}).get('rows', {}).get(parameter, {})
        reusable = (key and key == prior.get('evidence_key') and prior.get('strategy_id') == strategy
                    and prior.get('config_sha256') == config_sha256
                    and prior.get('status') not in {'KLAR FOR BRUKERVURDERING', 'LOVENDE – KREVER MER TESTING'})
        if reusable:
            row = prior
        else:
            receipt = service.read_json(key) if key and key.startswith(ROOT + 'evidence/') else None
            history_key = (receipt or {}).get('history_key')
            history = service.read_json(history_key) if history_key and history_key.startswith(ROOT + 'evidence/') else None
            row = assess(parameter, config, strategy, key, receipt, now, history=history, campaign=campaign)
        checkpoint['rows'][parameter] = row
        _state_update(service, job=checkpoint)

    inspected = checkpoint['rows']
    governance = (service.read_json('autonomous_portfolio/parameters.json', {}) or {}).get('_governance') or {}
    decided = [row for row in governance.get('proposals', []) if row.get('source') == 'LEARNING_2_EVIDENCE']
    approvals = sum(row.get('status') in {'APPLIED', 'ROLLED_BACK'} for row in decided)
    rejected = sum(row['status'].startswith('AVVIST') for row in inspected.values())
    completed = sum(bool(row.get('periods')) for row in inspected.values())
    proposals = sum(row['status'] == 'KLAR FOR BRUKERVURDERING' for row in inspected.values())
    qualified = sum(row.get('qualified_sessions', 0) for row in inspected.values())
    input_sessions = sum(row.get('input_sessions', 0) for row in inspected.values())
    previous_database = state.get('database') or {}
    try:
        database = database_measure(service)
    except Exception as exc:
        database = {'state': type(exc).__name__}
    if 'database_bytes' in database and 'database_bytes' in previous_database:
        elapsed = now - at(previous_database['measured_at'])
        if elapsed >= timedelta(days=1):
            change = database['database_bytes'] - previous_database['database_bytes']
            # Scale bytes by a ratio of durations without growing a timedelta.
            microsecond = timedelta(microseconds=1)
            window_us = timedelta(days=30) // microsecond
            projected = abs(change) * window_us // (elapsed // microsecond)
            database['projected_30_day_growth_bytes'] = projected if change >= 0 else -projected
    if database:
        database['measured_at'] = now.isoformat()
    from learning_operational_metrics import realized_change, required_delivery
    try:
        report_delivery = required_delivery(service, now)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        report_delivery = {'status': type(exc).__name__}
    try:
        realized = realized_change(service, governance.get('history', []), now)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        realized = {'status': type(exc).__name__}
    checkpoint.update(status='COMPLETED', completed_at=now.isoformat(), database=database,
                      rows={**inspected, **_next_rows(strategy)}, completed_comparisons=completed,
                      proposals=proposals, approvals=approvals, rejected=rejected,
                      report_delivery=report_delivery, realized=realized,
                      qualified_sessions=qualified, input_sessions=input_sessions,
                      resources={'last_attempt_wall_seconds': round(monotonic()-started, 3),
                                 'last_attempt_cpu_seconds': round(process_time()-cpu, 3),
                                 'process_peak_rss_kib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss})
    if checkpoint['kind'] == 'WEEKLY':
        report_key = ROOT + 'runs/' + week + '.json'
        checkpoint = service.write_json_immutable(report_key, checkpoint)
    if checkpoint['kind'] == 'WEEKLY':
        month_key = ROOT + 'monthly/' + now.strftime('%Y-%m') + '.json'
        monthly = service.mutate_json(month_key, lambda current: {**(current or {}), week: {
            'comparisons': completed, 'proposals': proposals, 'rejected': rejected, 'approvals_to_date': approvals,
            'action': 'Prioriter manglende kildegrunnlag før flere forsøk.' if not completed
            else 'Følg opp testresultatene og mål effekt etter eventuelle godkjenninger.'}}, default={})
    def finish(current):
        final = {**current, 'job': checkpoint, 'latest': checkpoint}
        if database:
            final['database'] = database
        if checkpoint['kind'] == 'WEEKLY':
            final['last_weekly'] = {'id': week, 'key': report_key}
            final['monthly'] = {'period': now.strftime('%Y-%m'), 'weeks': monthly}
        elif (current.get('manual') or {}).get('requested_at') == checkpoint['id'].removeprefix('MANUAL-'):
            final.pop('manual')
        return final
    service.mutate_json(STATE, finish, default={})
    return {'status': 'COMPLETED', 'id': checkpoint['id'], 'proposals': proposals}
