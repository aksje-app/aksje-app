"""Content-addressed input admission and exact Autonomy journal matching."""
from datetime import date, timedelta
import json
from services.economic_opening import digest
from services.restart_payload_archive_values import LazyPayload

from learning_evidence import MIN_SESSIONS, at
from learning_experiments import checksum
from learning_replay_evidence import validate_sessions
from learning_weekly_runtime import ROOT, production_profile, worker_lock

INDEX = ROOT + 'intake.json'
SOURCE = ROOT + 'sources/'
MAX_BYTES = 96 * 1024**2
MAX_DOCUMENT = 4 * 1024**2
MAX_FORWARD = 240
MAX_DOCUMENTS = 1500
QUEUE = ROOT + 'forward_queue.json'
QUEUE_STATUS = ROOT + 'forward_queue_status.json'
MAX_PENDING = 16
QUEUE_LIFETIME = timedelta(days=14)


class JournalNotReady(ValueError):
    """The selected journal does not yet contain the requested trading day."""



def _key(document):
    return SOURCE + checksum(document) + '.json'


def load_source(service, key):
    if not isinstance(key, str) or not key.startswith(SOURCE):
        raise ValueError('Ugyldig kildereferanse')
    value = service.read_json(key)
    if not isinstance(value, dict) or key != _key(value):
        raise ValueError('Kildereferansen samsvarer ikke med lagret dokument')
    return value


def _publish(service, index, campaign, documents):
    new = {}
    registered = set(index.get('registered', []))
    used = index.get('used_bytes', 0)
    for document in documents:
        key = _key(document)
        if key in registered:
            continue
        size = len(json.dumps(document, ensure_ascii=False).encode())
        if size > MAX_DOCUMENT or used + size > MAX_BYTES or len(registered) >= MAX_DOCUMENTS:
            raise ValueError('Kildelagerets størrelsesgrense er nådd')
        used += size
        new[key] = document
        registered.add(key)
    updated = {'used_bytes': used, 'registered': sorted(registered), 'campaign': campaign}
    if service.using_postgres():
        service.write_json_documents({INDEX: updated}, immutable=new)
    else:
        for key, document in new.items():
            if service.write_json_immutable(key, document) != document:
                raise ValueError('Uforanderlig kildedokument er endret')
        service.write_json(INDEX, updated)


def active_campaign(service):
    return (service.read_json(INDEX, {}) or {}).get('campaign')


def market_dates(markets, start, end):
    from market_hours import MARKETS, mcal
    if mcal is None or not markets:
        raise ValueError('Verifisert børskalender er utilgjengelig')
    dates = set()
    for market in markets:
        calendar = mcal.get_calendar(MARKETS[market.upper()]['calendar'])
        dates.update(day.date().isoformat() for day in calendar.schedule(start_date=start, end_date=end).index)
    return sorted(dates)


def stage_history(service, packet, draft, *, now):
    from services.restart_trading import learning_replay_opening

    config, strategy = production_profile(service)
    fingerprint = checksum(config)
    if strategy.endswith(':ukjent') or packet['strategy_id'] != strategy or packet['config_sha256'] != fingerprint:
        raise ValueError('Kildepakken må bindes til gjeldende versjonert produksjonsprofil')
    rows = packet['sessions']
    if len(rows) != 3 * MIN_SESSIONS or packet['expected_sessions'] != [row['session'] for row in rows]:
        raise ValueError('Historisk inntak krever 120 forhåndsdefinerte handelsdager')
    validate_sessions(rows, now=now)
    learning_replay_opening(draft, rows[0]['decision_at'])
    markets = sorted({venue for row in rows for cycle in row['cycles'] for venue in cycle['venues'].values()})
    if market_dates(markets, rows[0]['session'], rows[-1]['session']) != packet['expected_sessions']:
        raise ValueError('Historikken har hull eller avvik mot børskalenderen')
    campaign = {'strategy_id': strategy, 'config_sha256': fingerprint, 'markets': markets,
                'draft': _key(draft), 'history': [_key(row) for row in rows]}
    identity = checksum(campaign)
    with worker_lock(service) as acquired:
        if not acquired:
            raise RuntimeError('Læringsarbeideren er aktiv')
        index = service.read_json(INDEX, {}) or {}
        previous = index.get('campaign') or {}
        if previous.get('id') == identity:
            return identity
        if previous.get('strategy_id') == strategy and previous.get('config_sha256') == fingerprint:
            raise ValueError('Historiske handelsdager er allerede låst for produksjonsprofilen')
        campaign.update(id=identity, started_at=now.isoformat(), forward={})
        _publish(service, index, campaign, [draft, *rows])
    return identity


def _forward_receipts(chosen, day):
    if chosen is None:
        raise JournalNotReady('Ingen autoritativ NOK-journal er valgt')
    bundle = chosen['bundle']
    journal = chosen.get('events_on_day', bundle['accounts']['autonomy']['events'])
    session = date.fromisoformat(day)
    receipts = []
    for event in journal:
        if event['kind'] not in {'STRATEGY_RUN', 'ECONOMIC_EVENT'}:
            continue
        payload = event['payload']
        # Retain only small event headers. All payloads remain in their origin journal.
        if at(payload['at']).date() != session:
            continue
        if event['kind'] == 'ECONOMIC_EVENT':
            raise ValueError('Økten inneholder en økonomisk hendelse som krever egen replay')
        receipts.append(event)
    if not receipts:
        raise JournalNotReady('Den valgte NOK-journalen har ingen kjøringer for handelsdagen')
    return bundle['period_id'], receipts


def verify_forward_journal(service, row, config, *, reviewed_sha256=None):
    from contextlib import nullcontext
    from services.production_restart import selected, selected_snapshot

    view = (selected_snapshot('autonomy', storage=service, event_day=date.fromisoformat(row['session']))
            if service is not None and service.using_postgres()
            else nullcontext(selected('autonomy', storage=service, require_running=False)))
    with view as chosen:
        return _match_forward_journal(chosen, row, config, reviewed_sha256)


def _match_forward_journal(chosen, row, config, reviewed_sha256):
    period_id, receipts = _forward_receipts(chosen, row['session'])
    cycles = row['cycles']
    if reviewed_sha256 and len(receipts) < len(cycles):
        raise JournalNotReady('Den valgte NOK-journalen mangler forventede kjøringer for handelsdagen')
    if len(receipts) != len(cycles):
        raise ValueError('Kildepakken dekker ikke alle de ordinære NOK-kjøringene i økten')
    reconstructed = []
    for event, cycle in zip(receipts, cycles):
        receipt = event['payload']
        request = receipt['request']
        if (not (receipt.get('result') or {}).get('execution_integrity', {}).get('ok')
                or digest(request) != receipt['request_sha256'] or request['settings'] != config
                or at(request['at']) != at(cycle['decision_at'])):
            raise ValueError('Beslutningstid, konfigurasjon eller kontrollsum avviker fra NOK-journalen')
        evidence, original = _execution_inputs(request)
        stamps = (cycle['decision_inputs_at'] if reviewed_sha256 else
                  {candidate['ticker']: candidate['decision_input_at'] for candidate in cycle['candidates']})
        compact = {key: value for key, value in cycle.items()
                   if key not in {'quotes', 'candidates', 'decision_inputs_at'}}
        complete = _complete_cycle(compact, stamps, evidence, original)
        if not reviewed_sha256 and checksum(complete) != checksum(cycle):
            raise ValueError('Kandidater eller utførelsesdata avviker fra NOK-journalen')
        reconstructed.append(complete)
    if reviewed_sha256 and checksum(reconstructed) != reviewed_sha256:
        raise ValueError('Beslutningsbanen avviker fra det gjennomgåtte kildemanifestet')
    references = []
    for event in receipts:
        reference = {'sequence': event['sequence'], 'sha256': event['hash']}
        if isinstance(event['payload'], LazyPayload):
            reference.update(payload=dict(event['payload'].reference), previous_hash=event['previous_hash'])
        references.append(reference)
    journal = {'period_id': period_id, 'events': references}
    if reviewed_sha256:
        return {**row, 'cycles': reconstructed}, journal
    return journal


def _execution_inputs(request):
    evidence = {ticker: dict(quote, adjustment='raw') for ticker, quote in request['evidence'].items()}
    original = request['strategy_input']
    if isinstance(original, dict):
        if original.get('evidence_blocks'):
            raise ValueError('NOK-journalen har blokkerte kandidater i økten')
        original = original['candidates']
    return evidence, original


def _complete_cycle(cycle, stamps, quotes, candidates):
    if set(stamps) != {candidate['ticker'] for candidate in candidates}:
        raise ValueError('Kandidatgrunnlaget avviker fra NOK-journalen')
    if any('decision_input_at' in candidate and candidate['decision_input_at'] != stamps[candidate['ticker']]
           for candidate in candidates):
        raise ValueError('Tidsstemplet beslutningsgrunnlag avviker fra NOK-journalen')
    return {
        **cycle, 'quotes': quotes,
        'candidates': [{**candidate, 'decision_input_at': stamps[candidate['ticker']]} for candidate in candidates],
    }


def compact_forward_row(row):
    cycles = []
    for cycle in row['cycles']:
        compact = {key: value for key, value in cycle.items() if key not in {'quotes', 'candidates'}}
        compact['decision_inputs_at'] = {candidate['ticker']: candidate['decision_input_at']
                                         for candidate in cycle['candidates']}
        cycles.append(compact)
    return {**row, 'cycles': cycles}


def _forward_document(row, journal):
    if not journal['events'] or not all('payload' in event for event in journal['events']):
        return {**row, 'journal': journal}
    # The archived request already contains complete candidates and quotes.
    return {**compact_forward_row(row), 'journal': journal, 'cycle_sha256': checksum(row['cycles'])}


def restore_forward_cycles(service, row):
    if 'cycle_sha256' not in row:
        return row
    from services.restart_payload_archive import make_loader, validate_reference

    journal = row['journal']
    if len(row['cycles']) != len(journal['events']):
        raise ValueError('Kildejournalen har et ufullstendig sett med referanser')
    load_event = make_loader(service, lock_rows=False)
    cycles = []
    for cycle, item in zip(row['cycles'], journal['events']):
        payload = load_event(validate_reference(item['payload'], journal['period_id']))
        event = {'sequence': item['sequence'], 'previous_hash': item['previous_hash'],
                 'kind': 'STRATEGY_RUN', 'payload': payload}
        if digest(event) != item['sha256']:
            raise ValueError('Kildereferansen avviker fra den verifiserte journalhendelsen')
        quotes, candidates = _execution_inputs(payload['request'])
        compact = {key: value for key, value in cycle.items() if key != 'decision_inputs_at'}
        cycles.append(_complete_cycle(compact, cycle['decision_inputs_at'], quotes, candidates))
    if checksum(cycles) != row['cycle_sha256']:
        raise ValueError('Gjenopprettet beslutningsbane avviker fra det gjennomgåtte kildemanifestet')
    return {**row, 'cycles': cycles}


def _forward_campaign(service, row, now):
    config, strategy = production_profile(service)
    campaign = active_campaign(service)
    if not campaign or campaign['strategy_id'] != strategy or campaign['config_sha256'] != checksum(config):
        raise ValueError('Ingen aktiv kildeplan for gjeldende produksjonsprofil')
    if date.fromisoformat(row['session']) >= now.date():
        raise ValueError('Vent til hele UTC-handelsdagen er ferdig før journalbinding')
    if at(row['observed_at']) <= at(campaign['started_at']):
        raise ValueError('Skyggeøkten må være observert etter registrering av kildeplanen')
    return config, campaign


def _prepare_forward(row, journal, campaign, now):
    if {venue for cycle in row['cycles'] for venue in cycle['venues'].values()} - set(campaign['markets']):
        raise ValueError('Skyggeøkten ligger utenfor kildeplanens markeder')
    validate_sessions([row], now=now)
    return _forward_document(row, journal)


def _commit_forward(service, campaign, document):
    key, day = _key(document), document['session']
    index = service.read_json(INDEX)
    current = index['campaign']
    if current['id'] != campaign['id']:
        raise ValueError('Kildeplanen er endret under journalverifisering')
    forward = current['forward']
    if forward.get(day) == key:
        return key
    if day in forward or len(forward) >= MAX_FORWARD:
        raise ValueError('Skyggeøkten er allerede låst eller lagerbudsjettet er nådd')
    _publish(service, index, {**current, 'forward': {**forward, day: key}}, [document])
    return key


def stage_forward(service, row, *, now):
    """Publish one matured session after binding it to the authoritative ledger."""
    config, campaign = _forward_campaign(service, row, now)
    document = _prepare_forward(row, verify_forward_journal(service, row, config), campaign, now)
    with worker_lock(service) as acquired:
        if not acquired:
            raise RuntimeError('Læringsarbeideren er aktiv')
        return _commit_forward(service, campaign, document)


def enqueue_forward(service, row, reviewed_sha256, *, now):
    """Queue supplemental evidence after the caller verifies the source manifest."""
    if not row['cycles'] or set(row) & {'journal', 'cycle_sha256'}:
        raise ValueError('Ugyldig supplerende kildedokument')
    if any(set(cycle) & {'quotes', 'candidates'} for cycle in row['cycles']):
        raise ValueError('Legg ved supplerende felt. Kandidater og kurser hentes fra NOK-journalen.')
    with worker_lock(service) as acquired:
        if not acquired:
            raise RuntimeError('Læringsarbeideren er aktiv')
        _, campaign = _forward_campaign(service, row, now)
        day = row['session']
        if day in campaign['forward']:
            return campaign['forward'][day]
        queue = service.read_json(QUEUE, {}) or {}
        if queue.get('campaign_id') != campaign['id']:
            queue = {'campaign_id': campaign['id']}
        pending = queue.get('days', {})
        item = {'row': row, 'reviewed_sha256': reviewed_sha256}
        identity = checksum(item)
        if pending.get(day, {}).get('id') == identity:
            return identity
        if len(pending) >= MAX_PENDING and day not in pending:
            raise ValueError('Aktiv kildekø er full')
        pending = {**pending, day: {**item, 'id': identity, 'queued_at': now.isoformat()}}
        if len(json.dumps(pending, ensure_ascii=False).encode()) > MAX_DOCUMENT:
            raise ValueError('Aktiv kildekø overskrider størrelsesbudsjettet')
        blocked = {date: reason for date, reason in queue.get('blocked', {}).items() if date != day}
        _save_queue(service, {**queue, 'days': pending}, blocked, day, 'FORWARD_SOURCE_QUEUED')
    return identity


def advance_forward_queue(service, *, now):
    """Process one reviewed day under the worker lock and bound retry lifetime."""
    queue = service.read_json(QUEUE, {}) or {}
    pending = queue.get('days') or {}
    if not pending:
        return None
    settings = service.read_json('controlled_learning/state.json', {}) or {}
    if settings.get('emergency_stop') or settings.get('enabled') is False:
        return None
    for day, item in sorted(pending.items()):
        if not item.get('retry_at') or at(item['retry_at']) <= now:
            break
    else:
        return None
    failures = dict(queue.get('blocked', {}))
    attempts = item.get('attempts', 0)
    # Persist the claim before touching the journal. A killed process leaves a
    # retryable item, with an upper bound on repeat timeouts.
    pending[day] = {**item, 'attempts': attempts + 1}
    service.write_json(QUEUE, {**queue, 'days': pending})
    try:
        config, campaign = _forward_campaign(service, item['row'], now)
        if campaign['id'] != queue['campaign_id']:
            raise ValueError('Produksjonsprofilen er endret. Kilden må knyttes til en ny kildeplan.')
        if day not in campaign['forward']:
            if attempts >= 2:
                raise ValueError('Journalverifisering ble avbrutt to ganger. Kontroller arbeiderens ressursbruk.')
            if now - at(item['queued_at']) >= QUEUE_LIFETIME:
                raise ValueError('Kildeoppføringen utløp. Kontroller journal og send ny gjennomgått kilde.')
            row, journal = verify_forward_journal(service, item['row'], config,
                                                  reviewed_sha256=item['reviewed_sha256'])
            document = _prepare_forward(row, journal, campaign, now)
            _commit_forward(service, campaign, document)
    except JournalNotReady as exc:
        pending[day] = {**item, 'retry_at': (now + timedelta(hours=6)).isoformat()}
        failures[day] = str(exc)[:200]
        status = 'WAITING_FOR_NOK_JOURNAL'
    except (ValueError, KeyError, TypeError, PermissionError) as exc:
        failures[day] = str(exc)[:200]
        pending.pop(day)
        status = 'FORWARD_SOURCE_BLOCKED'
    else:
        pending.pop(day)
        failures.pop(day, None)
        status = 'FORWARD_SOURCE_PUBLISHED'
    _save_queue(service, {**queue, 'days': pending}, failures, day, status)
    return status


def _save_queue(service, queue, failures, day, status):
    summary = {'blocked': dict(sorted(failures.items())[-MAX_PENDING:]), 'pending': len(queue['days']),
               'last': {'status': status, 'session': day}}
    queue = {**queue, 'blocked': summary['blocked']}
    if service.using_postgres():
        service.write_json_documents({QUEUE: queue, QUEUE_STATUS: summary})
    else:
        service.write_json(QUEUE, queue)
        service.write_json(QUEUE_STATUS, summary)


def journal_readiness(service):
    """Use the verified production read model without transferring journal payloads."""
    from services.restart_ui_snapshot import read
    view = read('autonomy', storage=service, refresh=False)
    if not view or view.get('loading'):
        return {'status': 'WAITING_FOR_VERIFIED_NOK_JOURNAL'}
    latest = view.get('latest_run') or {}
    return {'status': 'OBSERVED_NOK_JOURNAL', 'last_decision_at': latest.get('at'),
            'source_event_count': view['source_event_count'],
            'source_event_sha256': view['source_event_hash'],
            'verified_at': view['verified_at']}
