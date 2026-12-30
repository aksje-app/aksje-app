"""Read-only reports of one explicit NOK period, never legacy balance mixing."""
from copy import deepcopy
from contextlib import nullcontext
from io import BytesIO
import json
import zipfile
from services import portfolio_accounting as ledger, simulation_restart as restart
from services.economic_opening import opening_account
from services.economic_ledger import execute, stamp
from services.economic_events import book_event
from services.economic_accounting_audit import audit, _journal_issues


def snapshot(period_id,family,*,storage=None,at=None,verified_bundle=None):
    all_accounts=restart.report(period_id,storage=storage,at=at,verified_bundle=verified_bundle,families=(family,))
    result={k:deepcopy(v) for k,v in all_accounts.items() if k!='accounts'}
    result['family']=family;result['account']=all_accounts['accounts'][family]
    period=result['account']['new_period']
    if not period or result['account']['status']=='INTEGRITY_ERROR': raise ValueError('Verified period required')
    result['nav_history']=_nav_history(period)
    return result


def _nav_history(period):
    """Replay dated NAV from an already verified account report."""
    history=[];account=opening_account(period['opening_document'])
    history.append(dict(at=account['created_at'],nav_nok=account['initial_cash'],net_return_pct=0))
    journal_issues = None
    for event in period['journal']:
        kind,payload=event['kind'],event['payload']
        if kind=='FILL': account,_=execute(account,**payload)
        elif kind=='MARK': account=ledger._marks(account,**payload)
        elif kind=='ECONOMIC_EVENT': account=book_event(account,payload)
        else: continue
        journal_issues = _append_nav(history, event, account, journal_issues)
    return history


def _append_nav(history, event, account, journal_issues):
    # MARK changes quotes without changing the transactions being reconciled.
    if journal_issues is None or event['kind'] != 'MARK':
        journal_issues = _journal_issues(account)
    at = event['payload']['at']
    checked = audit(account, at=stamp(at), _replayed_journal_issues=journal_issues)
    history.append(dict(at=at, nav_nok=checked['verified_nav'], net_return_pct=checked['verified_net_return_pct']))
    return journal_issues


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()


def _append_json_fields(member, data, *, exclude):
    for key, value in data.items():
        if key != exclude:
            member.write(b',' + _json_bytes(key) + b':')
            member.write(_json_bytes(value))


def _write_zip_tables(archive, data, tab):
    archive.writestr('manifest.json', _json_bytes(dict(period_id=data['period_id'], family=data['family'],
        read_only=True, scope='ONLY_SELECTED_DOCUMENTED_NOK_PERIOD', legacy_data_included=False, learning_reset=False)))
    for name, frame in tab.items():
        archive.writestr(name + '.csv', frame.to_csv(index=False))


def export_period_zip(period_id, family, *, storage=None, at=None):
    """Write the selected journal and NAV during the normal full bundle verification."""
    scope = restart.AccountStorage(period_id, storage)
    read_snapshot = getattr(scope.storage, 'restart_bundle_snapshot', None)
    source = read_snapshot(scope.key) if read_snapshot else nullcontext(scope.storage.read_json(scope.key, None))
    out = BytesIO()
    history = []
    journal_issues = None
    with source as bundle, zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        if not bundle:
            raise ValueError('Unknown period; no legacy fallback')
        with archive.open('nok_periode.json', 'w', force_zip64=True) as member:
            member.write(b'{"account":{"new_period":{"journal":[')

            def visit(event, account):
                nonlocal journal_issues
                if event['sequence'] == 1:
                    history.append(dict(at=account['created_at'], nav_nok=account['initial_cash'], net_return_pct=0))
                else:
                    member.write(b',')
                member.write(_json_bytes(event))
                if event['kind'] in {'FILL', 'MARK', 'ECONOMIC_EVENT'}:
                    journal_issues = _append_nav(history, event, account, journal_issues)

            report = restart.report(period_id, storage=scope.storage, at=at, verified_bundle=bundle,
                                    families=(family,), account_visitors={family: visit})
            account = report.pop('accounts')[family]
            data = dict(**report, family=family, account=account, nav_history=history)
            member.write(b']')
            _append_json_fields(member, account['new_period'], exclude='journal')
            member.write(b'}')
            _append_json_fields(member, account, exclude='new_period')
            member.write(b'}')
            _append_json_fields(member, data, exclude='account')
            member.write(b'}')
        _write_zip_tables(archive, data, tables(data))
    return out.getvalue()


def tables(data):
    import pandas as pd
    p=data['account']['new_period'];v=p['verification']
    overview=dict(periode=data['period_id'],portefolje=data['family'],status=data['account']['status'],
        startdato=p['start_at'],startkapital_nok=p['opening_nav_nok'],kontanter_nok=p['cash_nok'],
        nav_nok=v['verified_nav'],realisert_nok=p['realized_pnl_nok'],urealisert_nok=p['unrealized_pnl_nok'],
        nettoresultat_nok=p['period_net_pnl_nok'],nettoavkastning_pct=v['verified_net_return_pct'],
        kostnader_nok=sum(p['costs_nok'].values()),historikk=data['historical_results'],laering=data['prior_learning'])
    positions=[dict(ticker=t,antall=pos['quantity'],valuta=pos['currency'],kostpris_nok=pos['cost_basis_base'],
                    markedsverdi_nok=v['converted_position_values'].get(t)) for t,pos in p['positions'].items()]
    return {'Oversikt':pd.DataFrame([overview]),'Beholdning':pd.DataFrame(positions),
            'Handler':pd.DataFrame(p['trades']),'NAV':pd.DataFrame(data['nav_history'])}


def export(data,format):
    if format=='json': return json.dumps(data,ensure_ascii=False,indent=2).encode()
    tab=tables(data)
    if format=='csv': return tab['Oversikt'].to_csv(index=False).encode('utf-8-sig')
    if format=='xlsx':
        import pandas as pd
        out=BytesIO()
        with pd.ExcelWriter(out,engine='openpyxl') as writer:
            for name,frame in tab.items():
                # Evidence dicts become literal JSON, never spreadsheet formulas.
                safe=frame.map(lambda x:json.dumps(x,ensure_ascii=False) if isinstance(x,(dict,list)) else
                    ("'"+x if isinstance(x,str) and x.startswith(('=','+','-','@')) else x))
                safe.to_excel(writer,sheet_name=name,index=False)
        return out.getvalue()
    if format=='pdf':
        from reportlab.pdfgen.canvas import Canvas
        out=BytesIO();pdf=Canvas(out);y=800
        pdf.setTitle('Dokumentert NOK-periode '+data['period_id'])
        for key,value in tab['Oversikt'].iloc[0].items():
            pdf.drawString(36,y,str(key)+': '+str(value));y-=22
            if y<60: pdf.showPage();y=800
        pdf.save();return out.getvalue()
    if format=='zip':
        out=BytesIO()
        with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
            z.writestr('nok_periode.json',export(data,'json'))
            _write_zip_tables(z, data, tab)
        return out.getvalue()
    raise ValueError('Unsupported report format')
