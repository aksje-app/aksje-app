"""One decision-oriented PDF and one delivery receipt per weekly evaluation."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from secrets import token_urlsafe
from xml.sax.saxutils import escape

from learning_weekly_runtime import ROOT, STATE

ATTEMPTS = 5


def render_pdf(run):
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
    from app_version import APP_VERSION

    styles = getSampleStyleSheet()
    story = []
    def add(text, style='BodyText'):
        story.extend((Paragraph(escape(str(text)), styles[style]), Spacer(1, 5)))
    add(f'Learning 2.0 · {run["id"]}', 'Title')
    add(f'{APP_VERSION} | {run["strategy_id"]}')
    add(f'{run["completed_comparisons"]} fullførte sammenligninger · {run["proposals"]} dokumenterte forbedringsforslag')
    if not run['proposals']:
        add('Ingen dokumentert forbedring til brukervurdering denne uken.')
    add(f'Evidensavslag {run.get("rejected", 0)} · Anvendte eller tilbakeførte godkjenninger {run.get("approvals", 0)}.')
    add(f'Kvalifiserte parvise økter {run["qualified_sessions"]}/{run["input_sessions"]}.')
    for row in run['rows'].values():
        add(row['label'], 'Heading3')
        add(f'{row["status"]} · {row["reason"]}')
        if 'before' in row:
            add(f'Champion {row["before"]} · Forsøksverdier {row["test_values"]}')
        add(f'Grunnlag og neste tiltak · {row["required"]}')
        for name, comparison in {**row.get('periods', {}), **({'skygge': row['shadow']} if row.get('shadow') else {})}.items():
            base, trial = comparison['champion'], comparison['challenger']
            add(f'{name} · {comparison["start"]} til {comparison["end"]}, {comparison["sessions"]} økter. '
                f'Nettoavkastning {base["return_pct"]:.2f}% / {trial["return_pct"]:.2f}%, '
                f'verdifall {base["max_drawdown_pct"]:.2f}% / {trial["max_drawdown_pct"]:.2f}%, '
                f'nedre grense per økt {comparison["lower_bound_session_pp"]:.3f} pp.')
            add(f'Lukkede handler {base["closed_trades"]} / {trial["closed_trades"]}, '
                f'kostnader inkludert slippage {base["cost_nok"]:,.0f} / {trial["cost_nok"]:,.0f} NOK, '
                f'Sharpe {base["sharpe"] if base["sharpe"] is not None else "mangler"} / '
                f'{trial["sharpe"] if trial["sharpe"] is not None else "mangler"}.')
    add('Ressurser, database og videre oppfølging', 'Heading2')
    for resource, value in {**run['resources'], **run['database']}.items():
        add(f'{resource} · {value}')
    add(f'Neste planlagte evaluering {run["next_due"]}.')
    delivery = run.get('report_delivery') or {}
    add(f'Obligatoriske rapporter siste uke · {delivery.get("delivered_count", 0)} bekreftede leveringer · '
        f'Maksimal forsinkelse {delivery.get("maximum_minutes")} min.')
    realized = run.get('realized') or {}
    add(f'Realisert oppfølging · {realized.get("status", "venter")}')
    if 'difference_pp' in realized:
        add(f'Observert differanse {realized["difference_pp"]:+.2f} pp. {realized["basis"]}')
    output = BytesIO()
    SimpleDocTemplate(output, title=f'Learning 2.0 {run["id"]}').build(story)
    return output.getvalue()


def deliver(service, *, now=None):
    """Caller holds the learning lock. Ambiguous remote sends need reconciliation."""
    from learning_evidence import at
    from learning_observation_engine import load_weekly_reports
    from notifier import send_pushover_alert, normalize_notification_result
    from public_report_store import publish_durable_pdf, report_expired
    from report_delivery import public_report_url

    now = now or datetime.now(timezone.utc)
    pointer = (service.read_json(STATE, {}) or {}).get('last_weekly') or {}
    if not pointer:
        return {'status': 'NO_EVALUATION'}
    week = pointer['id']
    run = service.read_json(pointer['key'])
    if report_expired(run['completed_at'], now=now):
        return {'status': 'EXPIRED'}
    key = ROOT + 'delivery/' + week + '.json'
    record = service.read_json(key)
    if run.get('input_sessions') == 0 and not run.get('datasets'):
        if record and record.get('state') in {'SENT', 'ALREADY_NOTIFIED'}:
            return record
        return {'status': 'WAITING_FOR_EVIDENCE'}
    if not record:
        legacy = next((row for row in load_weekly_reports() if row.get('week_key') == week), None)
        record = {'report_id': 'L2-' + week, 'public_pdf_name': f'Learning_2_{week}.pdf',
                  'public_report_token': token_urlsafe(32), 'attempts': 0, 'state': 'PREPARED',
                  'legacy_sent': bool(legacy and (legacy.get('notification') or {}).get('sent'))}
        if record['legacy_sent']:
            record.update(state='ALREADY_NOTIFIED', public_report_token=legacy.get('public_report_token'),
                          public_pdf_name=legacy.get('public_pdf_name'))
        record = service.write_json_immutable(key, record)
    if record['state'] == 'PREPARED':
        record['created_at'] = run['completed_at']
        publish_durable_pdf(record, render_pdf(run), document_kind='learning')
        record.update(state='PUBLISHED')
        service.write_json(key, record)
    if record['state'] not in {'PUBLISHED', 'RETRY'} or record['attempts'] >= ATTEMPTS:
        return record
    if record.get('attempted_at') and now - at(record['attempted_at']) < timedelta(hours=1):
        return record
    record.update(state='SENDING', attempted_at=now.isoformat(), attempts=record['attempts'] + 1)
    service.write_json(key, record)
    try:
        sent, detail = normalize_notification_result(send_pushover_alert(
            f'{week} · {run["completed_comparisons"]} fullførte sammenligninger · '
            f'{run["proposals"]} forslag klare for vurdering.',
            title='Ukentlig Learning 2.0-rapport', url=public_report_url(record) or None,
            url_title='Åpne Learning 2.0-rapport', relevance_event={'category': 'learning_report'}))
    except Exception:
        return record
    if sent:
        record['state'] = 'SENT'
    elif detail in {'missing env', 'disabled by settings', 'relevance suppressed: in-app only'}:
        record['state'] = 'RETRY'
    else:
        record['state'] = 'DELIVERY_UNCONFIRMED'
    service.write_json(key, record)
    return record
