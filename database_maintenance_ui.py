"""Read-only production storage dashboard for System/admin."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
import re

from services.database_maintenance import dashboard_data, recent_receipts
from services.safe_database_maintenance import receipt_ok
from services.storage_service import StorageService


PRODUCTION_RESOURCE = 'dpg-dce80a6gekts73au205g-a'
# Verified against the production cutover receipts on 12 December 2026.
PRODUCTION_BEFORE_MIGRATION = 3_898_668_735
PRODUCTION_AFTER_MIGRATION = 2_514_097_855
PRODUCTION_DISK_ALLOCATION = 5_000_000_000  # Confirmed in Render on 13 December 2026.
DATABASE_SIZE_TARGET = 2_500_000_000


def _timestamp(raw):
    return datetime.fromisoformat(raw).astimezone(timezone.utc)


def _format_time(raw):
    return _timestamp(raw).strftime('%d.%m.%Y %H:%M UTC') if raw else '—'


def _size(value, *, signed=False):
    if value is None:
        return '—'
    unit, multiplier = ('GB', 10**9) if abs(value) >= 10**9 else ('MB', 10**6)
    display = (f'{value / multiplier:+.3f}' if signed else f'{value / multiplier:.3f}').replace('.', ',')
    return f'{display} {unit}'


def _next_run(now, hours, minutes):
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return next(
        candidate
        for day in (0, 1)
        for hour in hours
        for minute in minutes
        if (candidate := start + timedelta(days=day, hours=hour, minutes=minute)) > now
    )


def _job(st, name, state, now, *, next_run, max_age):
    latest, success = state.get('latest', {}), state.get('success', {})
    status = latest.get('status')
    st.markdown(f'**{name}**')
    if status == 'FAILED':
        st.error('Siste kjøring feilet')
    elif not status:
        st.info('Venter på første registrerte kjøring')
    elif not success or not timedelta(0) <= now - _timestamp(success['at']) <= max_age:
        st.warning('Ingen vellykket kjøring innen forventet tid')
    elif status.startswith('DEFERRED'):
        st.warning('Siste kjøring ble utsatt fordi databasen var opptatt')
    else:
        st.success('Siste kjøring fullførte')
    st.caption(f'Siste forsøk {_format_time(latest.get("at"))} · Siste vellykkede '
               f'{_format_time(success.get("at"))} · Neste planlagte {_format_time(next_run.isoformat())}')
    if 'scanned' in success:
        action = (
            'Tapsfri komprimering' if success['mode'] == 'apply' else 'Kontrollmodus'
        )
        st.write(f'{action} · {success["scanned"]} kontrollert · '
                 f'{success["candidates"]} kandidater · '
                 f'{success["compressed"]} komprimert · {success["passes"]} fullførte gjennomganger')
        st.caption(f'Netto reduksjon i lagrede verdier i siste batch {_size(success["native_bytes"])}.')
    elif 'records' in success:
        detail = ' · Delbatch' if success['status'] == 'CHECKPOINTED' else ''
        st.write(f'{success["records"]} diagnostikkrader behandlet · {success["archived"]} arkivert{detail}')
        st.caption(f'Logisk datamengde i siste kjøring {_size(success["logical_bytes"])}.')


def _run_history(data):
    labels = {'APPLIED': 'Komprimert', 'DRY_RUN': 'Kontrollert', 'COMPLETE': 'Fullført',
              'CHECKPOINTED': 'Delbatch fullført', 'FAILED': 'Feilet'}
    rows = []
    for job, state in (('Diagnostikk', data['diagnostics']), ('Historikk', data['compaction'])):
        for receipt in recent_receipts(state)[-12:]:
            status = receipt['status']
            result = 'Utsatt' if status.startswith('DEFERRED') else labels.get(status, status)
            seconds = receipt.get('duration')
            rows.append({
                '_at': receipt['at'], 'Tid (UTC)': _format_time(receipt['at']), 'Jobb': job,
                'Resultat': result, 'Modus': 'Utfør' if receipt.get('mode') == 'apply' else 'Kontroll',
                'Kontrollert': receipt.get('scanned', '—'), 'Behandlet': receipt.get('records', '—'),
                'Komprimert': receipt.get('compressed', '—'), 'Arkivert': receipt.get('archived', '—'),
                'Netto spart': _size(receipt.get('native_bytes')),
                'Varighet': f'{seconds:g} s' if seconds is not None else '—',
                'Feiltype': receipt.get('error') or '—',
            })
    rows.sort(key=lambda row: row['_at'], reverse=True)
    for row in rows:
        del row['_at']
    return rows


def _overview(st, current, samples, baseline, resource):
    size, growth = st.columns(2)
    size.metric('Fysisk databasestørrelse', _size(current['database_bytes']))
    growth.metric('Endring i perioden', _size(current['database_bytes'] - baseline['database_bytes'],
                                               signed=True) if baseline else '—')
    if samples:
        st.caption(f'{len(samples)} lagrede målinger · Siste {_format_time(samples[-1]["at"])} · '
                   f'Endring målt fra {_format_time(baseline["at"])}.')
        st.line_chart([{'Tid (UTC)': _timestamp(s['at']), 'Database (GB)': s['database_bytes'] / 10**9}
                       for s in [*samples, current]], x='Tid (UTC)', y='Database (GB)')
    else:
        st.info('Veksthistorikken starter ved neste diagnostikkmåling.')

    if resource == PRODUCTION_RESOURCE:
        disk, reduction = st.columns(2)
        disk.metric('Tildelt Render-disk', _size(PRODUCTION_DISK_ALLOCATION))
        reduction.metric('Målt reduksjon ved flytting', _size(
            PRODUCTION_BEFORE_MIGRATION - PRODUCTION_AFTER_MIGRATION))
        st.caption(
            f'Produksjonsmåling 12. desember 2026 · '
            f'{_size(PRODUCTION_BEFORE_MIGRATION)} → {_size(PRODUCTION_AFTER_MIGRATION)} ved flytting. '
            'Disktildelingen ble kontrollert i Render 13. desember.'
        )
        st.caption(f'Endring etter flyttingen {_size(current["database_bytes"] - PRODUCTION_AFTER_MIGRATION, signed=True)}.')
        target_difference = current['database_bytes'] - DATABASE_SIZE_TARGET
        if target_difference > 0:
            st.warning(f'{_size(target_difference)} over arbeidsmålet på 2,5 GB.')
        elif target_difference == 0:
            st.caption('Databasen er på arbeidsmålet på 2,5 GB.')
        else:
            st.caption(f'{_size(-target_difference)} under arbeidsmålet på 2,5 GB.')
    if re.fullmatch(r'dpg-[a-z0-9]+-a', resource):
        st.markdown(f'[Faktisk ledig diskplass i Render]'
                    f'(https://dashboard.render.com/d/{resource}/metrics)')
    st.caption('PostgreSQL måler databasen. Render inkluderer også WAL og systemfiler i total diskbruk.')


def _jobs(st, data, now):
    _job(st, 'Diagnostikkrydding', data['diagnostics'], now,
         next_run=_next_run(now, range(24), (11, 21, 41, 51)), max_age=timedelta(minutes=40))
    _job(st, 'Historikkomprimering', data['compaction'], now,
         next_run=_next_run(now, (4,), (17,)), max_age=timedelta(hours=26))
    reports = data.get('report_retention') or {}
    st.markdown('**Rapportopprydding etter 24 timer**')
    if reports:
        runs = reports.get('removed', {}).get('market_intelligence', 0)
        summaries = reports.get('summaries', {}).get('removed', 0)
        downloads = sum(reports.get(key, {}).get('deleted_payloads', 0) for key in ('public_reports', 'public_files'))
        st.caption(f'Siste kjøring {_format_time(reports.get("completed_at"))} · '
                   f'{runs} rapporter, {summaries} sammendrag og {downloads} nedlastinger slettet.')
    else:
        st.info('Venter på første registrerte rapportopprydding.')
    totals = data.get('diagnostic_totals', {}).get('streams', {}).values()
    if totals:
        records = format(sum(s.get('rows', 0) for s in totals), ',').replace(',', ' ')
        archives = format(sum(s.get('archived_rows', 0) for s in totals), ',').replace(',', ' ')
        st.caption(f'Diagnostikk totalt · {records} rader behandlet · {archives} arkivert · '
                   f'{_size(sum(s.get("logical_bytes", 0) for s in totals))} logiske data.')
    runs = recent_receipts(data['compaction'])
    if runs:
        compressed = sum(receipt.get('compressed', 0) for receipt in runs)
        saved = sum(receipt.get('native_bytes', 0) for receipt in runs)
        st.caption(f'Siste {len(runs)} historikkjøringer · {compressed} dokumenter komprimert · '
                   f'{_size(saved)} spart i lagrede verdier.')
    retention = data['safe_maintenance']
    st.markdown('**PostgreSQL-vedlikehold**')
    if receipt_ok(retention, now=now):
        st.success('VACUUM er bekreftet for begge lagringstabellene')
    elif retention.get('state') in {'FAILED', 'BLOCKED_DATABASE'}:
        st.error('Siste vedlikeholdskjøring kunne ikke fullføres')
    else:
        st.warning('Ingen bekreftet VACUUM-kjøring de siste 48 timene')
    if retention.get('completed_at'):
        st.caption(f'Siste registrerte kjøring {_format_time(retention["completed_at"])}.')
    st.markdown('**Kjøringshistorikk**')
    rows = _run_history(data)
    if rows:
        st.dataframe(rows, width='stretch', hide_index=True)
    else:
        st.info('Kjøringer vises her når jobbene har registrert sine første resultater.')
    st.caption('Netto spart gjelder lagrede verdier i jobben. Fysisk databaseendring vises i oversikten.')


def _tables(st, current, baseline):
    before = baseline['tables'] if baseline else {}
    details = current.get('table_details', {})
    totals = current['tables']
    biggest = sorted(
        (name for name in totals if name in before and totals[name] > before[name]),
        key=lambda name: totals[name] - before[name], reverse=True)
    if biggest:
        name = biggest[0]
        st.caption(f'Størst målt vekst · {name} {_size(totals[name] - before[name], signed=True)}.')
    st.dataframe([
        {'Tabell': name, 'Fysisk størrelse': _size(value),
         'Endring': _size(value - before[name], signed=True) if name in before else '—',
         'Indekser': _size(details.get(name, {}).get('indexes')),
         'Store verdier (TOAST)': _size(details.get(name, {}).get('toast'))}
        for name, value in totals.items()
    ], width='stretch', hide_index=True)
    st.caption('Totalen per tabell inkluderer indekser og store verdier. Endring beregnes mot perioden i oversikten.')


def render_database_maintenance(st):
    storage = StorageService(initialize_schema=False)
    now = datetime.now(timezone.utc)
    try:
        data = dashboard_data(storage, now=now)
    except Exception:
        st.error('Databasemålingene er midlertidig utilgjengelige.')
        return
    if data is None:
        st.info('Målingene er tilgjengelige når appen bruker PostgreSQL.')
        return
    current, samples = data['current'], data['samples']
    baseline = next((sample for sample in reversed(samples)
                     if _timestamp(sample['at']) <= now - timedelta(hours=24)), None)
    baseline = baseline or (samples[0] if samples else None)
    resource = (urlsplit(storage.database_url).hostname or '').split('.')[0]
    overview, jobs, tables = st.tabs(['Oversikt', 'Jobber', 'Tabeller'])
    with overview:
        _overview(st, current, samples, baseline, resource)
    with jobs:
        _jobs(st, data, now)
    with tables:
        _tables(st, current, baseline)
