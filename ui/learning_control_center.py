"""Learning 2.0 on the existing Autonomy learning route."""
from datetime import datetime, timedelta, timezone

from learning_parameter_registry import PARAMETERS, UPSTREAM
from learning_weekly_runtime import CATCHUP, ROOT, STATE, evaluation_inputs, production_profile, request_manual, scheduled_slot, shadow_mode
from local_time import display_time, display_timezone_name


def render_learning_control_center(namespace='learning', *, service=None):
    import streamlit as st
    from autonomy_parameter_governance import KEY, META, decide_learning_evidence, render_decisions
    from learning_source_intake import QUEUE_STATUS, active_campaign
    from learning_source_replay import JOURNAL_STATUS, SUMMARY
    from mobile_file_delivery import render_mobile_file_delivery
    from public_report_store import load_public_pdf
    from report_delivery import public_report_url
    from services.storage_service import get_storage_service
    from services.learning_measurement_audit import KEY as AUDIT, HORIZONS
    from services.learning_independent_verification import KEY as PRICE_AUDIT
    from services.oslo_entry_timing import KEY as ENTRY_TIMING, summarize as summarize_entry_timing
    from services.learning_position_outcomes import stamp
    from settings_store import load_settings

    service = service or get_storage_service()
    st.subheader('Learning 2.0')
    shadow = shadow_mode()
    if shadow:
        st.caption('Skyggemodus · parametere kan ikke aktiveres her')
    state = service.read_json(STATE, {}) or {}
    job, latest = state.get('job') or {}, state.get('latest') or {}
    has_evidence = bool(evaluation_inputs(service) or (job.get('status') == 'RUNNING' and job.get('datasets')))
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
    zone = display_timezone_name(load_settings(), streamlit_module=st)

    def date_label(value):
        if not isinstance(value, (datetime, str)) or (isinstance(value, str) and not value.strip()):
            return "Ukjent"
        try:
            return display_time(value, zone, include_seconds=False)
        except (TypeError, ValueError, OverflowError):
            return "Ukjent"

    campaign = active_campaign(service)
    last_weekly = state.get('last_weekly') or {}
    week, due, next_due = scheduled_slot(now)
    automatic_enabled = bool(settings.get('enabled', True) and settings.get('automatic_evaluation', True))
    job_status = job.get('status')
    worker_status = state.get('worker_exit')

    if settings.get('emergency_stop'):
        st.warning('Læring er pauset av nødstopp.')
    elif not has_evidence:
        st.info('Parametertesting venter på registrerte data for parvise sammenligninger.')
    elif job_status == 'RUNNING' and job.get('datasets'):
        datasets = job['datasets']
        st.progress(len(datasets.keys() & (job.get('rows') or {}).keys()) / len(datasets), text='Parametere gjennomgås')
    elif job_status == 'STALE_PROFILE':
        st.warning('Evalueringen ble avbrutt fordi produksjonsprofilen ble endret.')
    elif job_status == 'EXPIRED':
        st.warning('Evalueringens tidsvindu utløp før den ble ferdig.')

    empty_evaluation = latest.get('input_sessions') == 0 and not latest.get('datasets')
    if latest.get('completed_at') and not empty_evaluation:
        qualified = latest.get('qualified_sessions')
        total = latest.get('input_sessions')
        if total == 0:
            st.info('Siste evaluering fullført · ingen parvise økter å vurdere')
        elif qualified == 0 and total:
            st.info(f'Siste evaluering fullført · ingen av {total} parvise økter kvalifiserte')
        else:
            st.write('Siste evaluering fullført')
            if qualified is not None and total is not None:
                st.caption(f'{qualified} av {total} parvise økter kvalifiserte')
        st.caption(f'Sist fullført {date_label(latest["completed_at"])}')
        comparisons, proposals = latest.get('completed_comparisons'), latest.get('proposals')
        if comparisons is not None and proposals is not None:
            st.write(f'{comparisons} fullførte sammenligninger · {proposals} vurderingsklare forslag')
    elif has_evidence:
        st.info('Ingen fullført evaluering er registrert ennå.')

    if not campaign:
        st.caption('Kildeinntaket har ingen aktiv kildekampanje for historisk sammenligning og skyggetest.')
    audit = service.read_json(AUDIT, {}) or {}
    quality = audit.get('latest') or {}
    with st.expander('Inngangstest Oslo'):
        timing_state = service.read_json(ENTRY_TIMING)
        timing = summarize_entry_timing(timing_state, now=now)
        st.caption('Samme kjøpsklare signaler. Neste åpning sammenlignes med en prisgrense på '
                   'tidligere 20-dagerstopp pluss 1,5 ATR. Venteregelen får tre åpninger. Begge måles til samme 20. børsdag.')
        st.write(f"{timing['registered']} registrert · {timing['waiting']} venter på 20. børsdag · "
                 f"{timing['verified']} verifisert · {timing['due_without_result']} forfalt uten verifisert resultat")
        if timing['registered']:
            st.caption(f"{timing['prepared']} med prisgrense lagret før åpning · "
                       f"{timing['missing_preopen_plan']} manglet prisgrense da børsen åpnet.")
        capture = timing['last_capture']
        if capture and capture['status'] == 'BLOCKED_REPORT_DATA':
            st.warning(f"Siste Oslo-rapport {capture['report_id']} manglet godkjent kandidat- eller markedsgrunnlag.")
        elif capture:
            st.caption(f"Siste Oslo-rapport {capture['report_id']} · {capture['eligible']} kvalifiserte kjøpssignaler · "
                       f"{capture['registered']} lagt til · {capture['overlapping']} hadde allerede en åpen måleperiode.")
            if capture['excluded_listing'] or capture['excluded_evidence'] or capture['late'] or capture['capacity']:
                st.caption(f"Utenfor forsøket · {capture['excluded_listing']} med annet eller ukjent børssegment · "
                           f"{capture['excluded_evidence']} med manglende signalkvittering · "
                           f"{capture['late']} for sent registrert · {capture['capacity']} ved kapasitetsgrensen.")
        else:
            st.caption('Venter på første ordinære Oslo-rapport.')
        probe = timing['source_probe'] or {}
        if probe.get('status') == 'VERIFIED':
            st.caption(f"Kildeprøven kontrollerte {probe['complete_bars']} historiske kursdager, sist {probe['last_bar']}.")
        elif probe:
            st.warning(f"Kildeprøven mangler verifisering ({probe['reason']}).")
        if timing['next_maturity']:
            st.caption(f"Neste måling kan tidligst kontrolleres {date_label(timing['next_maturity'])}.")
        if timing['problems']:
            labels = {'INDEPENDENT_ENDPOINT_PRICE_DISAGREEMENT': 'Uenighet mellom kurskildene ved inngang eller utgang',
                      'INDEPENDENT_TOTAL_RETURN_DISAGREEMENT': 'Uenighet mellom kildenes avkastning',
                      'NORDIC_SESSION_GAP': 'Den primære kurskilden mangler børsdager',
                      'INDEPENDENT_SESSIONS_MISSING': 'Den andre kurskilden mangler børsdager',
                      'UNQUALIFIED_COST_CONTRACT': 'Mangler godkjent kostnadsmodell fra før inngang',
                      'LIMIT_NOT_FROZEN_BEFORE_OPEN': 'Prisgrensen ble ikke lagret før åpning',
                      'PREOPEN_PRICE_BASIS_REVISED': 'Kursgrunnlaget har endret seg siden prisgrensen ble lagret',
                      'SIGNAL_RECEIPT_CHANGED': 'Den opprinnelige signalkvitteringen avviker',
                      'NORDIC_PROVIDER_UNAVAILABLE': 'Den primære kurskilden er utilgjengelig'}
            for code, count in timing['problems'].items():
                st.write(f"{count} · {labels.get(code, code)}")
        if timing.get('candidate_to_signal_count'):
            st.caption(f"Median fra først registrert kandidat til kjøpsklart signal · "
                       f"{timing['candidate_to_signal_hours']:.1f} timer for {timing['candidate_to_signal_count']} kandidater.")
        if timing['verified']:
            st.write(f"Gjennomsnitt etter modellkostnader · neste åpning {timing['baseline_net_pct']:.2f} % · "
                     f"venteregel {timing['limit_net_pct']:.2f} % · forskjell {timing['difference_pp']:+.2f} pp.")
            st.caption(f"Største fall fra dagsslutt · neste åpning {timing['baseline_drawdown_pct']:.2f} % · "
                       f"venteregel {timing['limit_drawdown_pct']:.2f} %. "
                       f"{timing['changed_entries']} endrede innganger · {timing['missed_gains']} tapte oppganger · "
                       f"{timing['avoided_losses']} unngåtte tap · {timing['verified_entry_dates']} ulike inngangsdatoer.")
            st.caption('Foreløpige forsøksresultater for hver enkelt mulighet. Skjermbildet gir ingen handelsfullmakt.')
            measured = [row for row in timing_state['opportunities'].values() if row.get('result')]
            st.dataframe([{'Aksje': row['ticker'], '20. børsdag': row['result']['outcome_date'],
                           'Neste åpning (%)': row['result']['baseline']['net_pct'],
                           'Venteregel (%)': row['result']['limit_rule']['net_pct']}
                          for row in sorted(measured, key=lambda item: item['ready_at'], reverse=True)[:10]],
                         hide_index=True, width='stretch')
    with st.expander('Datakontroll for Shadow-målinger'):
        if quality:
            st.write(f'{quality["status"]} · {date_label(quality.get("checked_at"))} · commit {quality.get("commit", "ukjent")[:8]}')
            if now - stamp(quality['checked_at']) > timedelta(days=4):
                st.warning('Siste datakontroll er over fire dager gammel.')
            if quality.get('horizons'):
                st.table([{'Handelsdager': days, 'Forventet': row.get('due', 0), 'Lagret': row.get('stored', 0),
                           'Kontrollert': row.get('checked', 0), 'Mangler': row.get('missing', 0)}
                          for days in HORIZONS for row in [quality['horizons'][str(days)]]])
                st.caption(f'Kontrollerte 20-dagerspar med benchmark: {quality.get("checked_pairs_20d", 0)}.')
            for reason, count in quality.get('errors', {}).items():
                st.write(f'{count} · {reason}')
            st.caption('Kontrollen bruker lagrede kildepriser og børskalender. Den kjøres mandag, onsdag og fredag.')
        else:
            st.info('Første datakontroll venter på Learning-jobben.')
        price_audit = service.read_json(PRICE_AUDIT, {}) or {}
        independent = price_audit.get('latest') or {}
        if independent:
            st.markdown('**Uavhengig priskontroll**')
            labels = {'PROSPECTIVE_PAIR_GROSS_VERIFIED': 'Registrert par kontrollert',
                      'HISTORICAL_PAIR_GROSS_VERIFIED': 'Historisk par kontrollert i ettertid',
                      'SINGLE_GROSS_VERIFIED': 'Én observasjon kontrollert',
                      'NO_MATURE_US_PAIR_OR_OBSERVATION': 'Venter på modent amerikansk utfall',
                      'NO_MATURE_PAIR_OR_OBSERVATION': 'Venter på modent utfall',
                      'PRICE_OR_RETURN_DISAGREEMENT': 'Kurs- eller avkastningsavvik',
                      'SOURCE_REPORT_MISSING': 'Mangler opprinnelig signalkvittering',
                      'EVIDENCE_MISMATCH': 'Avvik i dokumentert grunnlag',
                      'INDEPENDENT_SOURCE_UNAVAILABLE': 'Priskilden mangler nødvendige data',
                      'VERIFICATION_FAILED': 'Kontrollen feilet'}
            st.write(labels.get(independent.get('status'), 'Ukjent status'), date_label(independent.get('checked_at')))
            if 'prospective_pairs' in independent:
                st.caption(f"Registrerte par {independent['prospective_pairs']} · "
                           f"Par med 20 børsdager {independent.get('prospective_20d_pairs', independent.get('prospective_us_20d_pairs', 0))}")
            progress = independent.get('prospective_20d_progress') or []
            if progress:
                pair_status = {'WAITING_FOR_20D_CLOSE': 'Registrert før åpning, venter på 20. børsdag',
                               'READY_FOR_INDEPENDENT_CHECK': 'Begge målinger lagret',
                               'OVERDUE_20D_READING': 'Forfalt måling mangler',
                               'SOURCE_REPORT_MISSING': 'Mangler opprinnelig signalkvittering',
                               'REGISTRATION_CHECK_FAILED': 'Kunne ikke bekrefte registreringen'}
                st.table([{'Kandidat': row['candidate'], 'Kontroll': row['control'],
                           '20. børsdag': row.get('outcome_date') or '–',
                           'Status': ('Registrert etter åpning eller før signalet'
                                      if row.get('reason') == 'PAIR_NOT_REGISTERED_BEFORE_ENTRY'
                                      else pair_status.get(row['status'], row['status']))} for row in progress])
            first = (price_audit.get('first_verified_20d') or {}).get('evidence') or {}
            if first:
                selected, control = first['instruments']
                difference = f"{float(first['independent_pair_difference_pp']):+.2f}".replace('.', ',')
                st.caption(f"Første verifiserte 20-dagerspar · {selected['ticker']} og {control['ticker']} · "
                           f"{difference} pp brutto · {first['exit_date']}")
            evidence = independent.get('evidence') or {}
            if evidence.get('instruments'):
                provider = evidence.get('provider') or 'Nasdaq'
                st.caption(f"{evidence['entry_date']} → {evidence['exit_date']} · "
                           f"{evidence['horizon_days']} børsdager · brutto i {evidence.get('currency', 'USD')} · {provider}")
                st.table([{'Aksje': row['ticker'], 'Appens kursresultat (%)': row['app_return_pct'],
                           'Uavhengig kilde (%)': round(float((row.get('external_prices') or row['nasdaq'])['return_pct']), 4),
                           'Forskjell (pp)': float(row['return_difference_pp'])} for row in evidence['instruments']])
                cost_labels = {'MODEL_COSTS_VERIFIED': 'Modellkostnadene i NOK stemmer med kostnadsgrunnlaget.',
                               'MODEL_COSTS_DISAGREE': 'Modellkostnadene i NOK avviker.',
                               'NO_APPROVED_PRE_ENTRY_COST_CONTRACT': 'Mangler dokumentert kostnadsgrunnlag fra før inngang.',
                               'APP_COST_EVIDENCE_MISSING': 'Lagret måling mangler nødvendig kostnadsdokumentasjon.'}
                st.caption(cost_labels.get(evidence.get('cost_status'), 'Netto i NOK krever dokumentert valuta og kostnader.'))
    if automatic_enabled and has_evidence and not settings.get('emergency_stop'):
        if last_weekly.get('id') != week and now <= due + CATCHUP:
            st.caption(f'Ukens automatiske evalueringsvindu åpnet {date_label(due)}')
        else:
            st.caption(f'Neste ukentlige evaluering {date_label(next_due)}')
    elif not automatic_enabled and not settings.get('emergency_stop'):
        st.caption('Ukentlig evaluering er slått av.')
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
        st.caption(f'Manuell evaluering bestilt {date_label(manual.get("requested_at"))}.')
    if st.button('Bestill manuell evaluering', key=f'{namespace}_manual',
                 disabled=not actor or not has_evidence or bool(manual) or bool(settings.get('emergency_stop'))):
        request_manual(service, actor)
        st.rerun()

    report_week = last_weekly.get('id')
    if report_week:
        report = service.read_json(ROOT + 'delivery/' + report_week + '.json', {}) or {}
        token = report.get('public_report_token')
        document = load_public_pdf(token) if token else None
        if document:
            render_mobile_file_delivery(st, url=public_report_url(report) or f'/?public_report_token={token}',
                                        filename=report['public_pdf_name'], label='Åpne ukentlig Learning 2.0-rapport',
                                        mime='application/pdf', data=bytes(document['data']), key=f'{namespace}_report',
                                        show_return=False, collapse_share_link=True)
            if report.get('state') == 'SENT':
                st.caption('Ukentlig rapportvarsel sendt via Pushover.')
        else:
            st.caption('PDF for siste ukentlige evaluering er utilgjengelig.')

    def decision_for(row):
        ev = row.get('evidence_key')
        return next((item for item in reversed(decisions) if ev and (item.get('evidence') or {}).get('key') == ev), {})

    def parameter_label(name):
        row = results.get(name, {})
        status = decision_for(row).get('status')
        display = {
            'APPLIED': 'IMPLEMENTERT', 'REJECTED': 'AVVIST AV OPERATØR',
            'DEFERRED': 'UTSATT', 'ROLLED_BACK': 'TILBAKERULLERT',
        }.get(status, row.get('status', 'IKKE TESTET'))
        return f'{PARAMETERS[name].label} · {display}'

    ready = [
        name for name, row in results.items()
        if name in PARAMETERS and row.get('status') == 'KLAR FOR BRUKERVURDERING'
        and decision_for(row).get('status') in {None, 'DEFERRED'}
    ]
    with st.expander('Parameterdetaljer', expanded=bool(ready)):
        names = list(PARAMETERS)
        name = st.selectbox(
            'Parameter', names, index=names.index(ready[0]) if ready else 0,
            format_func=parameter_label, key=f'{namespace}_parameter',
        )
        spec = PARAMETERS[name]
        row = results.get(name, {})
        resolved = decision_for(row)
        st.write(f'Produksjonsverdi {config.get(name, "mangler")} · Testområde {spec.candidates(config.get(name)) or "ingen tillatt variant"}')
        st.caption(spec.required)
        if row:
            st.write(row['reason'])
            st.caption(f'Sist vurdert {date_label(row.get("tested_at"))}')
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
                st.caption(f'Innsamling startet {date_label(collection["started_at"])} · Neste innsamlingsdato {collection["next_day"]}')
            for reason in (collection.get('last') or {}).get('issues', []):
                st.write(reason.replace('_', ' ').capitalize())
            if collection.get('last_status'):
                st.warning(collection['last_status']['status'].replace('_', ' ').capitalize())
            st.caption('Gjennomgått kildekvalifisering og låst validering rapporteres separat.')
    intake = service.read_json(SUMMARY, {}) or {}
    journal = service.read_json(JOURNAL_STATUS, {}) or {}
    queue = service.read_json(QUEUE_STATUS, {}) or {}
    if intake or journal or queue:
        with st.expander('Kildegrunnlag og løpende skyggetesting'):
            if journal.get('last_decision_at'):
                st.caption(f'Siste journalførte beslutning {date_label(journal["last_decision_at"])}')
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
        st.caption(f'Teknisk arbeidsstatus {job_status or "ukjent"} · Arbeider {worker_status or "ukjent"}')
        st.json({key: value for key, value in {'resources': latest.get('resources'), 'database': state.get('database'),
                                              'monthly': state.get('monthly'),
                                              'report_delivery': latest.get('report_delivery'),
                                              'realized': latest.get('realized')}.items() if value}, expanded=False)
        st.caption('Realisert effekt etter godkjent endring krever oppfølgingsmåling.')
    with st.expander('Eksisterende parameterstyring og tilbakeføring'):
        render_decisions(st, namespace=f'{namespace}_legacy')
        from autonomy_parameter_governance import render_history
        render_history(st)
