"""Read-only production storage dashboard for System/admin."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
import re

from services.database_maintenance import dashboard_data
from services.safe_database_maintenance import receipt_ok
from services.storage_service import StorageService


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
        st.warning('Siste kjøring ble utsatt')
    else:
        st.success('Siste kjøring fullførte')
    st.caption(f'Siste forsøk {_format_time(latest.get("at"))} · Siste vellykkede '
               f'{_format_time(success.get("at"))} · Neste planlagte {_format_time(next_run.isoformat())}')
    if 'scanned' in success:
        action = (
            'Tapsfri komprimering' if success['mode'] == 'apply' else 'Kontrollmodus'
        )
        st.write(f'{action} · {success["scanned"]} kontrollert · '
                 f'{success["compressed"]} komprimert · {success["passes"]} fullførte gjennomganger')
        st.caption(f'Netto reduksjon i lagrede verdier i siste batch {_size(success["native_bytes"])}.')
    elif 'records' in success:
        detail = ' · Delbatch' if success['status'] == 'CHECKPOINTED' else ''
        st.write(f'{success["records"]} diagnostikkrader behandlet · {success["archived"]} arkivert{detail}')
        st.caption(f'Logisk datamengde i siste kjøring {_size(success["logical_bytes"])}.')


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

    current = data['current']
    samples = data['samples']
    previous = samples[-1] if samples else None
    baseline = next((sample for sample in reversed(samples)
                     if _timestamp(sample['at']) <= now - timedelta(hours=24)), None)
    baseline = baseline or (samples[0] if samples else None)
    size, growth = st.columns(2)
    size.metric('Fysisk databasestørrelse', _size(current['database_bytes']))
    growth.metric('Endring i perioden', _size(current['database_bytes'] - baseline['database_bytes'],
                                               signed=True) if baseline else '—')
    if previous:
        st.caption(f'Siste historiske måling {_format_time(previous["at"])}.')
    if baseline:
        st.caption(f'Vekst sammenlignes med målingen {_format_time(baseline["at"])}.')
    if samples:
        st.line_chart([{'Tid (UTC)': _timestamp(s['at']), 'Database (GB)': s['database_bytes'] / 10**9}
                       for s in [*samples, current]], x='Tid (UTC)', y='Database (GB)')

    host = urlsplit(storage.database_url).hostname or ''
    resource = host.split('.')[0]
    if re.fullmatch(r'dpg-[a-z0-9]+-a', resource):
        st.markdown(f'[Ledig diskplass og total diskbruk i Render]'
                    f'(https://dashboard.render.com/d/{resource}/metrics)')
    st.caption('Fysisk databasestørrelse måles i PostgreSQL. Render viser også diskbruk fra WAL og systemfiler.')

    st.markdown('**Fysisk plassbruk per tabell**')
    before = baseline['tables'] if baseline else {}
    tables = [
        {'Tabell': name, 'Fysisk størrelse': _size(value),
         'Endring': _size(value - before[name], signed=True) if name in before else '—'}
        for name, value in current['tables'].items()
    ]
    st.dataframe(tables, width='stretch', hide_index=True)

    _job(st, 'Diagnostikkrydding', data['diagnostics'], now,
         next_run=_next_run(now, range(24), (11, 21, 41, 51)), max_age=timedelta(minutes=40))
    _job(st, 'Historikkomprimering', data['compaction'], now,
         next_run=_next_run(now, (4,), (17,)), max_age=timedelta(hours=26))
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
    st.caption('Reduksjon i lagrede verdier vises per jobb. Endring i fysisk størrelse måles separat i grafen.')
