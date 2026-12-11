"""Learning 2.0 on the existing Autonomy learning route."""
from datetime import datetime, timezone

from learning_parameter_registry import PARAMETERS, UPSTREAM
from learning_weekly_runtime import ROOT, STATE, production_profile, request_manual, scheduled_slot, shadow_mode


def render_learning_control_center(namespace='learning', *, service=None):
    import streamlit as st
    from autonomy_parameter_governance import KEY, META, decide_learning_evidence, render_decisions
    from mobile_file_delivery import render_mobile_file_delivery
    from public_report_store import load_public_pdf
    from report_delivery import public_report_url
    from services.storage_service import get_storage_service

    service = service or get_storage_service()
    st.subheader('Learning 2.0')
    shadow = shadow_mode()
    if shadow:
        st.caption('Shadow Mode · observasjon og evaluering · parameteraktivering sperret')
    state = service.read_json(STATE, {}) or {}
    job, latest = state.get('job') or {}, state.get('latest') or {}
    results = latest.get('rows') or {}
    try:
        config, _ = production_profile(service)
    except ValueError as exc:
        st.warning(str(exc))
        config = {}
    profiles = service.read_json(KEY, {}) or {}
    decisions = (profiles.get(META) or {}).get('proposals', [])
    settings = service.read_json('controlled_learning/state.json', {}) or {}
    now = datetime.now(timezone.utc)
    _, due, next_due = scheduled_slot(now)
    upcoming = due if due == now else next_due
    st.caption(f'Sist fullført {latest.get("completed_at") or "venter"} · Neste planlagte {upcoming.isoformat(timespec="minutes")}')
    st.caption(f'Arbeidsstatus {job.get("status", "IKKE TESTET")} · Worker {state.get("worker_exit", "venter")}')
    st.write(f'{latest.get("completed_comparisons", 0)} fullførte sammenligninger · '
             f'{latest.get("proposals", 0)} vurderingsklare forslag · '
             f'{latest.get("qualified_sessions", 0)}/{latest.get("input_sessions", 0)} kvalifiserte parvise økter')
    if job.get('status') == 'RUNNING':
        st.progress(min(1.0, len(job['rows']) / len(PARAMETERS)), text='Ukentlig eller manuell parameterkjøring')
    if settings.get('emergency_stop'):
        st.warning('Læring er pauset av nødstopp.')
    user = st.session_state.get('auth_user') or {}
    actor = str(user.get('username') or user.get('email') or user.get('id') or '')
    if actor:
        with st.expander('Planlegging og nødstopp'):
            with st.form(f'{namespace}_preferences'):
                automatic = st.checkbox('Ukentlig evaluering aktivert',
                                        value=bool(settings.get('enabled', True) and settings.get('automatic_evaluation', True)))
                emergency = st.checkbox('Stans læring', value=bool(settings.get('emergency_stop', False)))
                if st.form_submit_button('Lagre læringsinnstillinger'):
                    def update(current):
                        return {**(current or {}), 'enabled': automatic, 'automatic_evaluation': automatic,
                                'emergency_stop': emergency, 'learning_2_settings_actor': actor,
                                'learning_2_settings_at': now.isoformat()}
                    service.mutate_json('controlled_learning/state.json', update, default={})
                    st.rerun()
    manual = state.get('manual') or {}
    if manual:
        st.caption(f'Manuell kjøring bestilt {manual["requested_at"]}.')
    if st.button('Bestill manuell evaluering', key=f'{namespace}_manual',
                 disabled=not actor or bool(manual) or bool(settings.get('emergency_stop'))):
        request_manual(service, actor)
        st.rerun()

    def decision_for(row):
        ev = row.get('evidence_key')
        return next((item for item in reversed(decisions) if ev and (item.get('evidence') or {}).get('key') == ev), {})

    for name, spec in PARAMETERS.items():
        row = results.get(name, {})
        status = row.get('status', 'IKKE TESTET')
        resolved = decision_for(row)
        status = {'APPLIED': 'IMPLEMENTERT', 'REJECTED': 'AVVIST AV OPERATØR',
                  'DEFERRED': 'UTSATT', 'ROLLED_BACK': 'TILBAKERULLERT'}.get(resolved.get('status'), status)
        with st.expander(f'{spec.label} · {status}'):
            st.write(f'Produksjonsverdi {config.get(name, "mangler")} · Testområde {spec.candidates(config.get(name)) or "ingen tillatt variant"}')
            st.caption(spec.required)
            if row:
                st.write(row['reason'])
                st.caption(f'Sist vurdert {row.get("tested_at", "venter")} · Neste relevante test ved oppdatert kvalifisert grunnlag')
                if row.get('quality_issues'):
                    st.json(row['quality_issues'], expanded=False)
                if row.get('periods'):
                    st.markdown('**Champion / Challenger**')
                    for period, comparison in {**row['periods'], **({'Skygge': row['shadow']} if row.get('shadow') else {})}.items():
                        champion, challenger = comparison['champion'], comparison['challenger']
                        st.write(f'{period} · {comparison["start"]} til {comparison["end"]} · {comparison["sessions"]} økter')
                        st.write(f'Nettoavkastning {champion["return_pct"]:.2f}% / {challenger["return_pct"]:.2f}% · '
                                 f'Verdifall {champion["max_drawdown_pct"]:.2f}% / {challenger["max_drawdown_pct"]:.2f}%')
                    st.json(row, expanded=False)
            if (row.get('status') == 'KLAR FOR BRUKERVURDERING' and actor
                    and resolved.get('status') in {None, 'DEFERRED'} and not settings.get('emergency_stop')):
                confirmed = st.checkbox(f'Bekreft {row["before"]} → {row["after"]}', key=f'{namespace}_{name}_confirm')
                actions = [('Godkjenn', 'APPROVE'), ('Avvis', 'REJECT'), ('Utsett', 'DEFER')]
                for label, action in actions:
                    if action == 'APPROVE' and shadow:
                        continue
                    if st.button(label, key=f'{namespace}_{name}_{action}', disabled=action == 'APPROVE' and not confirmed):
                        try:
                            decide_learning_evidence(name, row['evidence_key'], action, actor=actor, confirmed=confirmed)
                            st.rerun()
                        except (ValueError, PermissionError, RuntimeError) as exc:
                            st.error(str(exc))
    from learning_prospective import STATUS as PROSPECTIVE
    collection = service.read_json(PROSPECTIVE, {}) or {}
    if shadow or collection:
        with st.expander('Prospektiv innsamling'):
            st.write(f'{collection.get("observed", 0)} observerte dager · '
                     f'{collection.get("gaps", 0)} ufullstendige dager · {collection.get("bytes", 0)} byte')
            if collection.get('started_at'):
                st.caption(f'Innsamling startet {collection["started_at"]} · Neste dato {collection["next_day"]}')
            for reason in (collection.get('last') or {}).get('issues', []):
                st.write(reason.replace('_', ' ').capitalize())
            if collection.get('last_status'):
                st.warning(collection['last_status']['status'].replace('_', ' ').capitalize())
            st.caption('Gjennomgått kildekvalifisering og låst validering rapporteres separat.')
    from learning_source_intake import QUEUE_STATUS
    from learning_source_replay import JOURNAL_STATUS, SUMMARY
    intake = service.read_json(SUMMARY, {}) or {}
    journal = service.read_json(JOURNAL_STATUS, {}) or {}
    queue = service.read_json(QUEUE_STATUS, {}) or {}
    if intake or journal or queue:
        with st.expander('Kildegrunnlag og løpende skyggetesting'):
            if journal.get('last_decision_at'):
                st.caption(f'Siste journalførte beslutning {journal["last_decision_at"]}')
            if intake.get('parameter'):
                st.caption(f'{intake["parameter"]} · {intake["status"]}')
            for name, pending in intake.get('waiting', {}).items():
                st.write(f'{PARAMETERS[name].label} · {pending["received"]} av 40 økter · '
                         f'Neste manglende handelsdag {pending["next_missing"]}')
            if queue:
                st.caption(f'{queue["pending"]} kildedager venter på journalverifisering')
                for day, reason in queue['blocked'].items():
                    st.write(f'{day} · {reason}')
            for batch, reason in intake.get('blocked', {}).items():
                st.write(f'{batch} · {reason}')
    with st.expander('Parametere som trenger nye datakilder'):
        for label, missing in UPSTREAM.values():
            st.write(f'{label} · {missing}.')
    with st.expander('Nytte, ressurs- og databasebruk'):
        st.json({key: value for key, value in {'resources': latest.get('resources'), 'database': state.get('database'),
                                              'monthly': state.get('monthly'),
                                              'report_delivery': latest.get('report_delivery'),
                                              'realized': latest.get('realized')}.items() if value}, expanded=False)
        st.caption('Realisert effekt etter godkjent endring krever oppfølgingsmåling.')
    with st.expander('Eksisterende parameterstyring og tilbakeføring'):
        render_decisions(st, namespace=f'{namespace}_legacy')
        from autonomy_parameter_governance import render_history
        render_history(st)
    week = (state.get('last_weekly') or {}).get('id')
    if week:
        report = service.read_json(ROOT + 'delivery/' + week + '.json', {}) or {}
        token = report.get('public_report_token')
        document = load_public_pdf(token) if token else None
        if document:
            render_mobile_file_delivery(st, url=public_report_url(report) or f'/?public_report_token={token}',
                                        filename=report['public_pdf_name'], label='Åpne ukentlig Learning 2.0-rapport',
                                        mime='application/pdf', data=bytes(document['data']), key=f'{namespace}_report')
            st.caption(f'Pushover {report["state"]}')
