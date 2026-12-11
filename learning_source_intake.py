"""Content-addressed input admission and exact Autonomy journal matching."""
from datetime import date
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


def verify_forward_journal(service, row, config):
    from services.production_restart import selected

    chosen = selected('autonomy', storage=service, require_running=False)
    if chosen is None:
        raise ValueError('Ingen autoritativ NOK-journal er valgt')
    bundle = chosen['bundle']
    journal = bundle['accounts']['autonomy']['events']
    session = date.fromisoformat(row['session'])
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
    cycles = row['cycles']
    if len(receipts) != len(cycles):
        raise ValueError('Kildepakken dekker ikke alle de ordinære NOK-kjøringene i økten')
    for event, cycle in zip(receipts, cycles):
        receipt = event['payload']
        request = receipt['request']
        if (not (receipt.get('result') or {}).get('execution_integrity', {}).get('ok')
                or digest(request) != receipt['request_sha256'] or request['settings'] != config
                or at(request['at']) != at(cycle['decision_at'])):
            raise ValueError('Beslutningstid, konfigurasjon eller kontrollsum avviker fra NOK-journalen')
        evidence, original = _execution_inputs(request)
        established = {candidate['ticker']: candidate['decision_input_at'] for candidate in original
                       if 'decision_input_at' in candidate}
        if any(candidate['ticker'] in established and candidate['decision_input_at'] != established[candidate['ticker']]
               for candidate in cycle['candidates']):
            raise ValueError('Tidsstemplet beslutningsgrunnlag avviker fra NOK-journalen')
        original = [{k: v for k, v in candidate.items() if k != 'decision_input_at'} for candidate in original]
        supplied = [{k: v for k, v in candidate.items() if k != 'decision_input_at'} for candidate in cycle['candidates']]
        if checksum(evidence) != checksum(cycle['quotes']) or checksum(original) != checksum(supplied):
            raise ValueError('Kandidater eller utførelsesdata avviker fra NOK-journalen')
    references = []
    for event in receipts:
        reference = {'sequence': event['sequence'], 'sha256': event['hash']}
        if isinstance(event['payload'], LazyPayload):
            reference.update(payload=dict(event['payload'].reference), previous_hash=event['previous_hash'])
        references.append(reference)
    return {'period_id': bundle['period_id'], 'events': references}


def _execution_inputs(request):
    evidence = {ticker: dict(quote, adjustment='raw') for ticker, quote in request['evidence'].items()}
    original = request['strategy_input']
    if isinstance(original, dict):
        if original.get('evidence_blocks'):
            raise ValueError('NOK-journalen har blokkerte kandidater i økten')
        original = original['candidates']
    return evidence, original


def _forward_document(row, journal):
    if not journal['events'] or not all('payload' in event for event in journal['events']):
        return {**row, 'journal': journal}
    # Keep only reviewed supplemental data. The archived settlement request
    # already contains the complete, immutable candidates and quotes.
    cycles = []
    for cycle in row['cycles']:
        compact = {key: value for key, value in cycle.items() if key not in {'quotes', 'candidates'}}
        compact['decision_inputs_at'] = {candidate['ticker']: candidate['decision_input_at']
                                         for candidate in cycle['candidates']}
        cycles.append(compact)
    return {**row, 'cycles': cycles, 'journal': journal, 'cycle_sha256': checksum(row['cycles'])}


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
        stamps = cycle['decision_inputs_at']
        cycles.append({
            **{key: value for key, value in cycle.items() if key != 'decision_inputs_at'},
            'quotes': quotes, 'candidates': [{**candidate, 'decision_input_at': stamps[candidate['ticker']]}
                                             for candidate in candidates],
        })
    if checksum(cycles) != row['cycle_sha256']:
        raise ValueError('Gjenopprettet beslutningsbane avviker fra det gjennomgåtte kildemanifestet')
    return {**row, 'cycles': cycles}


def stage_forward(service, row, *, now):
    """Publish one matured session after binding it to the authoritative ledger."""
    config, strategy = production_profile(service)
    campaign = active_campaign(service)
    if not campaign or campaign['strategy_id'] != strategy or campaign['config_sha256'] != checksum(config):
        raise ValueError('Ingen aktiv kildeplan for gjeldende produksjonsprofil')
    if date.fromisoformat(row['session']) >= now.date():
        raise ValueError('Vent til hele UTC-handelsdagen er ferdig før journalbinding')
    if at(row['observed_at']) <= at(campaign['started_at']):
        raise ValueError('Skyggeøkten må være observert etter registrering av kildeplanen')
    if {venue for cycle in row['cycles'] for venue in cycle['venues'].values()} - set(campaign['markets']):
        raise ValueError('Skyggeøkten ligger utenfor kildeplanens markeder')
    validate_sessions([row], now=now)
    journal = verify_forward_journal(service, row, config)
    document = _forward_document(row, journal)
    key = _key(document)
    with worker_lock(service) as acquired:
        if not acquired:
            raise RuntimeError('Læringsarbeideren er aktiv')
        index = service.read_json(INDEX)
        current = index['campaign']
        if current['id'] != campaign['id']:
            raise ValueError('Kildeplanen er endret under journalverifisering')
        forward = current['forward']
        if forward.get(row['session']) == key:
            return key
        if row['session'] in forward or len(forward) >= MAX_FORWARD:
            raise ValueError('Skyggeøkten er allerede låst eller lagerbudsjettet er nådd')
        _publish(service, index, {**current, 'forward': {**forward, row['session']: key}}, [document])
    return key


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
