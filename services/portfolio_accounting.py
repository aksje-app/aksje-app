"""Separate, approval-gated NOK periods; legacy stores are never written.

One document is the transaction boundary for approval, opening, fills, marks and
balances. The existing basis-currency engine is the only share accounting engine.
Only explicit actual-share fills may enter: legacy weights/units are not orders.
"""
from copy import deepcopy
from datetime import timedelta
import os

from services.economic_ledger import execute, reconcile, stamp, number, fx_rate
from services.economic_opening import opening_account, digest
from services.economic_accounting_audit import audit
from services.storage_service import get_storage_service

FAMILIES = {'paper': 'Paper Trading', 'autonomy': 'Autonomi', 'super_portfolio': 'Superporteføljen'}
MISSING = ['Datert kontantbeholdning i NOK med kilde',
           'Faktisk aksjeantall og instrumentvaluta per posisjon med kilde',
           'Dokumentert gjenværende historisk kostpris i NOK, inkludert kostnader',
           'Daterte åpningskurser og valutakurser med kilder',
           'Avstemming mot komplett tilgjengelig handelshistorikk og forklaring av hull',
           'Uttrykkelig godkjenning av familie, åpningsdokument og startdato']


def key(family):
    if family not in FAMILIES:
        raise ValueError('Unknown share-account family; Superfond retains its native model')
    return 'economic_accounts/' + family + '.json'


def _copy_document(doc, storage):
    if getattr(storage, '_session_journal_copy_on_write', False):
        # Only pure ledger mutations use this private transaction view. Existing
        # journal records are never edited; _append owns its new payload copy.
        return {**doc, 'events': list(doc['events'])}
    return deepcopy(doc)


def _append(doc, kind, payload):
    events = doc.setdefault('events', [])
    event = {'sequence':len(events)+1, 'kind':kind, 'payload':deepcopy(payload),
             'previous_hash':events[-1]['hash'] if events else None}
    event['hash'] = digest(event)
    events.append(event)


def _bounded_archived_digest(value):
    # The caller bounds the enclosing archived payload first. Use the same
    # canonical settings as digest with the native encoder for that record.
    from hashlib import sha256
    import json
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def _journal_events(events):
    from services.restart_payload_archive import PREFETCH_EVENTS
    from services.restart_payload_archive_values import LazyPayload

    for offset in range(0, len(events), PREFETCH_EVENTS):
        batch = events[offset:offset + PREFETCH_EVENTS]
        payloads = [event['payload'] for event in batch]
        archived = next((payload for payload in payloads if isinstance(payload, LazyPayload)), None)
        if archived is not None:
            archived.prefetch_with(payloads)
        yield from batch


def verify(doc, *, visit_event=None, visit_account_event=None):
    if not doc:
        return
    if not doc.get('events') or doc['events'][0].get('kind') != 'PREPARED':
        raise ValueError('Documented preparation event required')
    baseline = opening_account(doc['account']['opening_document'])
    if baseline['opening_balance'] != doc['account']['opening_balance']:
        raise ValueError('Opening balance does not match source document')
    if doc['opening_sha256'] != digest(doc['account']['opening_document']):
        raise ValueError('Opening document fingerprint changed')
    # Replay events with the SAME engine, including marks; hashes alone are not
    # accounting proof. This also detects missing journal rows or altered balances.
    account = baseline
    approval = None
    strategy_runs = set()
    from services.restart_payload_archive_values import LazyPayload
    previous = None
    for i, event in enumerate(_journal_events(doc['events']), 1):
        payload = event['payload']
        fingerprint = digest
        if (isinstance(payload, LazyPayload)
                and payload.reference['uncompressed_bytes'] <= 8 * 1024**2):
            fingerprint = _bounded_archived_digest
        body = {key: value for key, value in event.items() if key != 'hash'}
        if event['sequence'] != i or event['previous_hash'] != previous or fingerprint(body) != event['hash']:
            raise ValueError('Economic journal integrity failure')
        previous = event['hash']
        if event['kind'] == 'PREPARED':
            if event['sequence'] != 1 or payload['opening_sha256'] != doc['opening_sha256']:
                raise ValueError('Invalid opening event')
        elif event['kind'] == 'APPROVED':
            if approval is not None:
                raise ValueError('Duplicate activation')
            approval = payload
        elif event['kind'] == 'FILL':
            if approval is None:
                raise ValueError('Unapproved fill')
            account, _ = execute(account, **payload)
        elif event['kind'] == 'ECONOMIC_EVENT':
            if approval is None:raise ValueError('Unapproved economic event')
            from services.economic_events import book_event
            account = book_event(account, payload)
        elif event['kind'] == 'STRATEGY_RUN':
            if (approval is None or payload['family'] != doc['family']
                    or not payload.get('run_id') or payload['run_id'] in strategy_runs
                    or fingerprint(payload['request'])!=payload.get('request_sha256')
                    or payload['request']['period']!=payload['period_id']
                    or payload['request']['family']!=doc['family']
                    or payload['request']['run_id']!=payload['run_id']
                    or payload['request']['at']!=payload['at']
                    or not isinstance(payload.get('state'),dict)
                    or stamp(payload['at']) < stamp(approval['approved_at'])):
                raise ValueError('Invalid or duplicate strategy run receipt')
            strategy_runs.add(payload['run_id'])
        elif event['kind'] == 'MARK':
            if approval is None:
                raise ValueError('Unapproved mark')
            account = _marks(account, **payload)
        else:
            raise ValueError('Unknown journal event')
        if visit_event is not None:
            visit_event(event)
        if visit_account_event is not None:
            visit_account_event(event, account)
    if account != doc['account'] or reconcile(account):
        raise ValueError('Account and transaction journal disagree')
    if doc['status'] != ('ACTIVE' if approval else 'DRAFT') or doc.get('approval') != approval:
        raise ValueError('Approval does not reconcile')


def prepare(family, document, *, prepared_by, storage=None):
    """Create one immutable draft. Repeating identical input is safe; never reset."""
    if not prepared_by:
        raise ValueError('Preparation actor required')
    account = opening_account(document)
    sha = digest(document)
    def mutation(current):
        if current:
            verify(current)
            if current['opening_sha256'] != sha:
                raise ValueError('Existing accounting period cannot be overwritten')
            return current
        doc = dict(family=family, status='DRAFT', opening_sha256=sha, account=account,
                   approval=None, events=[])
        _append(doc, 'PREPARED', {'opening_sha256':sha, 'prepared_by':prepared_by})
        return doc
    return (storage or get_storage_service()).mutate_json(key(family), mutation)


def approve(family, approval, *, storage=None):
    """Operator API only. No UI/scheduler calls; production is disabled by default.

    Approval must bind the immutable opening fingerprint, exact family and start
    date. Test approval is refused outside test/development, and vice versa.
    """
    env = os.getenv('APP_ENVIRONMENT', 'production').lower()
    production = env not in {'test', 'development'}
    from services.production_restart import permitted
    controlled = hasattr(storage,'key') and permitted(storage.key.split('/')[1],family)
    if production and not controlled:
        raise ValueError('Production activation blocked: Restart activation requires explicit signed operator authorization')
    def mutation(current):
        verify(current)
        if not current:
            raise ValueError('Documented draft required')
        if (not approval.get('approved_by') or not approval.get('approval_ref')
            or approval.get('family') != family
            or approval.get('opening_sha256') != current['opening_sha256']
            or approval.get('start_at') != current['account']['created_at']
            or approval.get('scope') != ('production' if production else 'test')):
            raise ValueError('Explicit approval must bind family, opening, start, scope and actor')
        if stamp(approval['approved_at']) < stamp(approval['start_at']):
            raise ValueError('Approval predates documented opening')
        if current['status'] == 'ACTIVE':
            if current['approval'] != approval:
                raise ValueError('Already activated with a different approval')
            return current
        result = _copy_document(current, storage)
        result.update(status='ACTIVE', approval=deepcopy(approval))
        _append(result, 'APPROVED', approval)
        return result
    return (storage or get_storage_service()).mutate_json(key(family), mutation)


def _require_scope(doc):
    scope = 'test' if os.getenv('APP_ENVIRONMENT','production').lower() in {'test','development'} else 'production'
    if doc['approval']['scope'] != scope:
        raise ValueError('Approval scope differs from execution environment')


def settle(family, fill, *, storage=None):
    """Atomic actual-share execution adapter for the three portfolio families.

    No model-unit conversion, fee estimation or currency inference is permitted.
    A caller must submit an executed fill with dated FX and separated costs.
    """
    if fill.get('cost_components') is None or not fill.get('cost_source_ref'):
        raise ValueError('Separated, documented trading and FX costs required')
    def mutation(current):
        verify(current)
        if not current or current['status'] != 'ACTIVE':
            raise ValueError('Explicitly approved active NOK period required')
        _require_scope(current)
        result = _copy_document(current, storage)
        result['account'], _ = execute(current['account'], **fill)
        if result['account'] == current['account']:
            return current  # A lost acknowledgement remains retryable after later marks.
        if stamp(fill['at']) < max(stamp(current['approval']['approved_at']), stamp(current['account'].get('marked_at',current['account']['created_at']))):
            raise ValueError('Fill predates approval or current valuation')
        _append(result, 'FILL', fill)
        verify(result)
        return result
    return (storage or get_storage_service()).mutate_json(key(family), mutation)


def _marks(account, *, marks, at):
    if set(marks) != set(account['positions']):
        raise ValueError('Complete marks for all open positions required')
    if stamp(at) < max(stamp(account.get('last_economic_at',account['created_at'])),stamp(account.get('marked_at',account['created_at'])),
                       stamp(account['trades'][-1]['timestamp'] if account['trades'] else account['created_at'])):
        raise ValueError('Out-of-order valuation')
    result = deepcopy(account)
    for ticker, mark in marks.items():
        pos = result['positions'][ticker]
        if not mark.get('source') or not timedelta(0) <= stamp(at)-stamp(mark['observed_at']) <= timedelta(days=5):
            raise ValueError('Documented dated valuation required')
        fx_rate(pos['currency'], 'NOK', mark.get('fx_quote'), at=at, max_age=timedelta(days=5))
        pos.update(last_price=number(mark['price'], positive=True), price_observed_at=mark['observed_at'],
                   price_source=mark['source'], fx_quote=deepcopy(mark.get('fx_quote')))
    result['marked_at'] = at
    return result


def mark(family, marks, *, at, storage=None):
    payload = dict(marks=marks, at=at)
    def mutation(current):
        verify(current)
        if not current or current['status'] != 'ACTIVE':
            raise ValueError('Approved active NOK period required')
        _require_scope(current)
        if stamp(at) < stamp(current['approval']['approved_at']):
            raise ValueError('Mark predates approval')
        result = _copy_document(current, storage)
        result['account'] = _marks(result['account'], **payload)
        if result['account'] != current['account']:
            _append(result, 'MARK', payload)
        return result
    return (storage or get_storage_service()).mutate_json(key(family), mutation)


def report(family, *, storage=None, at=None):
    doc = (storage or get_storage_service()).read_json(key(family), None)
    result = dict(family=family, label=FAMILIES[family], status='NOT_PREPARED',
                  legacy_result_basis='HISTORISK – IKKE VERIFISERT NETTO NOK',
                  legacy_history_preserved=True, missing_opening_evidence=MISSING,
                  new_period=None)
    if not doc:
        return result
    try:
        verify(doc)
    except (ValueError, KeyError, TypeError) as exc:
        result.update(status='INTEGRITY_ERROR', issues=[str(exc)])
        return result
    return _report_verified(family, doc, at=at, result=result)


def _report_verified(family, doc, *, at=None, result=None):
    """Build a read-only report from a journal already verified by the caller."""
    if result is None:
        result = dict(family=family, label=FAMILIES[family], status=doc['status'],
                      legacy_result_basis='HISTORISK – IKKE VERIFISERT NETTO NOK',
                      legacy_history_preserved=True, missing_opening_evidence=[], new_period=None)
    account = doc['account']
    checked = audit(account, at=at)
    nav = checked['verified_nav']
    basis = sum(p['cost_basis_base'] for p in account['positions'].values())
    opening_basis = sum(p['cost_basis_base'] for p in account['opening_balance']['positions'].values())
    cost_rows = [t['cost_components'] for t in account['trades']]+[
        e['input']['cost_components'] for e in account.get('economic_events',[])]
    cost_keys = set().union(*(row.keys() for row in cost_rows)) if cost_rows else {'brokerage_nok','fx_cost_nok','other_nok'}
    costs = {k:sum(row.get(k,0) for row in cost_rows) for k in sorted(cost_keys)}
    result.update(status=doc['status'], missing_opening_evidence=[],
        new_period=dict(start_at=account['created_at'], opening_nav_nok=account['initial_cash'],
            opening_sha256=doc['opening_sha256'], approval=doc['approval'],
            cash_nok=account['cash'], positions=account['positions'], verification=checked,
            realized_pnl_nok=account['realized_pnl'],
            unrealized_pnl_nok=nav-account['cash']-basis if nav is not None else None,
            carried_opening_unrealized_nok=account['initial_cash']-account['opening_balance']['cash']-opening_basis,
            period_net_pnl_nok=nav-account['initial_cash']-sum(f['amount_nok'] for f in account.get('cash_flows',[])) if nav is not None else None,
            external_net_flows_nok=sum(f['amount_nok'] for f in account.get('cash_flows',[])),
            dividend_income_nok=account.get('dividend_income_nok',0), withholding_nok=account.get('withholding_nok',0),
            return_method=account.get('return_method','CONSTANT_CAPITAL'), economic_events=account.get('economic_events',[]),
            costs_nok=costs, cost_breakdown_complete='model_transaction_cost_nok' not in cost_keys, journal=doc['events'], trades=account['trades'],
            opening_document=account['opening_document']))
    return result


def record_event(family, event, *, storage=None):
    """One authoritative family journal for documented non-trade events."""
    from services.economic_events import book_event
    def mutation(current):
        verify(current)
        if not current or current['status']!='ACTIVE':raise ValueError('Approved active NOK period required')
        _require_scope(current)
        if stamp(event['at'])<stamp(current['approval']['approved_at']):raise ValueError('Event predates approval')
        result=deepcopy(current)
        result['account']=book_event(current['account'],event)
        if result['account']!=current['account']:_append(result,'ECONOMIC_EVENT',event)
        verify(result)
        return result
    return (storage or get_storage_service()).mutate_json(key(family),mutation)
