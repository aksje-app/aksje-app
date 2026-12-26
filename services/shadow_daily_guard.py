"""Continuous daily read-only Shadow / learning watchdog with Pushover receipts."""
from __future__ import annotations
from datetime import datetime, date, timezone, timedelta, time
from zoneinfo import ZoneInfo
from durable_runtime import read_events, read_json, write_json
from local_time import pushover_time
from services.learning_independent_verification import KEY as INDEPENDENT_CHECK
from services.learning_measurement_audit import HORIZONS, KEY as MEASUREMENT_AUDIT
from storage_architecture import runtime_data_path

START = date(2026, 10, 17)
LEDGER = "controlled_learning/daily_shadow_receipts.json"
LEDGER_PATH = runtime_data_path("controlled_learning", "daily_shadow_receipts.json")


def _activity_floor(now, schedules):
    """Keep the 24h check, extending only over a verified scheduled pause.

    An hour after a scheduled start allows the normal job to complete. Unknown
    schedules fail closed to the existing 24-hour rule. A pause cannot hide a
    missing run on the last expected workday.
    """
    normal = now - timedelta(days=1)
    expected_days = []
    for job in schedules:
        if not isinstance(job, dict) or job.get('enabled') is not True:
            continue
        try:
            tz = ZoneInfo(job.get('timezone_name') or 'Europe/Oslo')
            local = now.astimezone(tz)
            weekdays = set(job.get('weekdays') or [])
            for offset in range(8):
                day = local.date() - timedelta(days=offset)
                if day.weekday() not in weekdays or (day.weekday() >= 5 and not job.get('allow_weekends')):
                    continue
                passed = False
                for slot in job.get('schedules') or []:
                    hour, minute = map(int, str(slot).split(':'))
                    start = datetime.combine(day, time(hour, minute), tzinfo=tz)
                    passed |= start + timedelta(hours=1) <= local
                if passed:
                    expected_days.append(datetime.combine(day, time(), tzinfo=tz).astimezone(timezone.utc))
                    break
        except (ValueError, TypeError, KeyError):
            continue
    return min(normal, max(expected_days)) if expected_days else normal


def _latest_check(key, now):
    state = read_json(key, runtime_data_path(*key.split('/')), {})
    latest = state.get('latest') if isinstance(state, dict) else None
    if not isinstance(latest, dict):
        return {}
    try:
        checked_at = datetime.fromisoformat(latest['checked_at'])
        fresh = timedelta() <= now - checked_at <= timedelta(days=4)
    except (KeyError, ValueError, TypeError):
        return {}
    return {**latest, 'fresh': fresh}


def evaluate(now=None):
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/Fortaleza")).date()
    audit = read_events("controlled_learning/outcome_audit.jsonl",
                        runtime_data_path("controlled_learning", "outcome_audit.jsonl"), limit=400)
    timed = []
    for row in audit:
        try:
            at = datetime.fromisoformat(str(row.get("at") or "").replace("Z", "+00:00"))
            if at.tzinfo is not None and at <= now:
                timed.append((at, row))
        except (TypeError, ValueError):
            continue
    window = [r for at, r in timed if at >= now - timedelta(days=1)]
    registered = [r for r in window if r.get("event") == "OBSERVATIONS_REGISTERED"]
    evaluated = [r for r in window if r.get("event") == "OUTCOMES_EVALUATED"]
    # Read the canonical job document directly; do not invoke load_jobs(),
    # repair configuration or change the operator's weekend choices here.
    registry = read_json('autonomi_core/configuration_registry.json',
                         runtime_data_path('autonomi_core', 'configuration_registry.json'), {})
    node = registry
    for key in ('values', 'runtime', 'scheduler'):
        node = node.get(key) if isinstance(node, dict) else None
    jobs = node.get('jobs', []) if isinstance(node, dict) else []
    jobs = [r for r in jobs if isinstance(r, dict) and str(r.get('job_id') or '').startswith('MI-REQUIRED-')] if isinstance(jobs, list) else []
    registration_floor = _activity_floor(now, jobs)
    evaluation_floor = _activity_floor(now, [dict(enabled=True, weekdays=list(range(5)),
        schedules=['06:30'], allow_weekends=False, timezone_name='Europe/Oslo')])
    expected_registered = [r for at, r in timed if at >= registration_floor and r.get('event') == 'OBSERVATIONS_REGISTERED']
    expected_evaluated = [r for at, r in timed if at >= evaluation_floor and r.get('event') == 'OUTCOMES_EVALUATED']
    acceptance = read_json("controlled_learning/acceptance_latest.json",
                           runtime_data_path("controlled_learning", "acceptance_latest.json"), {})
    acceptance = acceptance if isinstance(acceptance, dict) else {}
    from services.learning_progress import snapshot
    progress = snapshot(lambda key: read_json(key, runtime_data_path(*key.split('/')), {}),
                        now=now, acceptance=acceptance)
    failures = []
    closed_collector = progress.get('closed_position_collector') or {}
    closed_results = progress.get('closed_position_results') or {}
    if closed_collector.get('status') == 'FAILED':
        failures.append('Resultatmåling for lukkede læringshandler har feilet')
    if closed_results.get('unmeasured',0) and not closed_results.get('pending_after_batch',0):
        failures.append('Lukkede læringshandler mangler verifiserbare indekskurser')
    if progress.get('archive_status') == 'STORAGE_BUDGET_REACHED':
        failures.append('Historikkarkivet er fullt; nye læringsrammer blir avvist')
    elif progress.get('archive_bytes') is not None and progress.get('archive_remaining_bytes',0) < 16*1024**2:
        failures.append('Læringsarkivet har under 16 MiB ledig; kapasitetstiltak kreves')
    for name, stream in progress.get('replay_streams', {}).items():
        try:
            last = datetime.fromisoformat(str(stream.get('last_at') or '').replace('Z', '+00:00'))
            if (now - last).total_seconds() > 72 * 3600:
                failures.append(name + ': ingen nye historikkrammer siste 72 t')
        except (TypeError, ValueError):
            if stream.get('frames'): failures.append(name + ': ugyldig siste datatidspunkt')
    if (progress.get('weekly_report') or {}).get('status') == 'PUSHOVER_FAILED':
        failures.append('Ukentlig læringsrapport er laget, men ikke levert på Pushover')
    if acceptance and not progress['acceptance_fresh']:
        failures.append('Aksept-/kvalitetsrapport mangler gyldig oppdatering siste 48 t')
    if not expected_registered: failures.append("Ingen observasjonsregistrering siden siste planlagte kjøredag" if registration_floor < now-timedelta(days=1) else "Ingen observasjonsregistrering siste 24 t")
    if not expected_evaluated: failures.append("Ingen utfallsevaluering siden siste planlagte kjøredag" if evaluation_floor < now-timedelta(days=1) else "Ingen utfallsevaluering siste 24 t")
    if not acceptance: failures.append("Ingen aksept-/kvalitetsrapport")
    latest = max(expected_evaluated, key=lambda r: str(r.get("at") or ""), default={})
    production_changed = any(r.get("production_changed") is True for r in window)
    if production_changed: failures.append("Uventet endring i produksjon registrert")
    measurement_audit = _latest_check(MEASUREMENT_AUDIT, now)
    from services.oslo_entry_timing import KEY as ENTRY_TIMING, summarize as summarize_entry_timing

    entry_timing = read_json(ENTRY_TIMING, runtime_data_path(*ENTRY_TIMING.split('/')), {})
    ready = (acceptance.get('strategy_readiness') == 'VALIDATED' and measurement_audit.get('fresh')
             and measurement_audit.get('status') == 'BESTÅTT')
    status = 'RØD' if failures else 'GRØNN' if ready else 'GUL'
    return {"date": today.isoformat(), "status": status, "failures": failures,
            "registrations": len(registered), "evaluations": len(evaluated),
            "new_observations": sum(int(r.get('created') or 0) for r in registered),
            "new_measurements": sum(int(r.get('updated') or 0) for r in evaluated),
            "active": latest.get("active"), "matured": latest.get("matured"),
            "scheduled_pause": registration_floor < now-timedelta(days=1) or evaluation_floor < now-timedelta(days=1),
            "registration_window_start": registration_floor.isoformat(),
            "evaluation_window_start": evaluation_floor.isoformat(),
            "last_registration_at": max((str(r.get('at') or '') for r in expected_registered), default=None),
            "last_evaluation_at": latest.get('at'),
            "strategy_readiness": acceptance.get("strategy_readiness", "UKJENT"),
            "production_changed": production_changed, "learning_progress": progress,
            "measurement_audit": measurement_audit,
            "oslo_entry_timing": summarize_entry_timing(entry_timing, now=now) if entry_timing else {},
            "independent_check": _latest_check(INDEPENDENT_CHECK, now)}


def _measurement_summary(audit):
    if not audit:
        return ['Datakontroll · venter på første kontroll.']
    checked_on = pushover_time(audit['checked_at'], date_only=True)
    if not audit['fresh']:
        return [f'Datakontroll · utdatert. Sist kontrollert {checked_on}.']
    status = {'UFULLSTENDIG': 'ufullstendig', 'AVVIK': 'avvik funnet', 'BESTÅTT': 'bestått',
              'INGEN_MÅLINGER': 'ingen målinger', 'KONTROLL_FEILET': 'kontrollen feilet'}
    lines = [f"Datakontroll {checked_on} · {status.get(audit.get('status'), 'ukjent status')}"]
    if not audit.get('horizons'):
        return lines
    horizons = audit['horizons'].values()
    checked = sum(row.get('checked', 0) for row in horizons)
    missing = sum(row.get('missing', 0) for row in horizons)
    errors = sum(audit.get('errors', {}).values())
    lines.append(f'{checked} målinger etterprøvd · {missing} forfalte mangler · {errors} avvik funnet.')
    coverage = audit.get('coverage', {})
    gaps = [f'{coverage[key]} {label}' for key, label in (
        ('missing_source_labels', 'mangler full instrumentmerking'),
        ('missing_benchmark', 'mangler sammenlignbar indeks')) if coverage.get(key)]
    if gaps:
        lines.append(' · '.join(gaps) + '.')
    pairs = audit.get('checked_pairs_20d', 0)
    lines.append(f'20 børsdager · {pairs} dokumenterte kontrollpar.' +
                 (' For tidlig å vurdere aksjeutvalget.' if not pairs else ''))
    if audit.get('registered_parameter_inputs') == 0:
        lines.append('Parametertesting · venter på registrerte datakilder.')
    return lines


def _pair_summary(check):
    if not check:
        return []
    if not check['fresh']:
        return ['Uavhengig parkontroll · siste kontroll er utdatert.']
    if check.get('status') == 'VERIFICATION_FAILED':
        return ['Uavhengig parkontroll · kontrollen feilet.']
    count = check.get('prospective_pairs', 0)
    mature = check.get('prospective_20d_pairs', 0)
    lines = [f'Framoverskuende test · {count} koblede par · {mature} med to 20-dagersmålinger.']
    evidence = check.get('evidence') or {}
    if evidence.get('mode') == 'PROSPECTIVE' and evidence.get('horizon_days') == 20:
        if check.get('status') == 'PROSPECTIVE_PAIR_GROSS_VERIFIED':
            def signed(value):
                return f'{float(value):+.2f}'.replace('.', ',')

            candidate, control = evidence['instruments']
            lines.append(f"Verifisert 20-dagerspar · {candidate['ticker']} {signed(candidate['external_prices']['return_pct'])} % · "
                         f"kontroll {control['ticker']} {signed(control['external_prices']['return_pct'])} % · "
                         f"forskjell {signed(evidence['independent_pair_difference_pp'])} pp brutto.")
            return lines
        lines.append('20-dagerskontrollen fant avvik eller manglet kildebevis. Se detaljer i Learning 2.0.')
        return lines
    progress = check.get('prospective_20d_progress') or []
    next_pair = next((pair for pair in progress if pair.get('status') == 'WAITING_FOR_20D_CLOSE'), None)
    if any(pair.get('status') == 'OVERDUE_20D_READING' for pair in progress):
        lines.append('Minst ett par har passert 20 børsdager og mangler en forfalt måling.')
    elif mature and check.get('status') == 'INDEPENDENT_SOURCE_UNAVAILABLE':
        lines.append('Uavhengig kilde mangler kurser for å bekrefte 20-dagersmålingene.')
    elif mature:
        lines.append('20-dagersmålinger er lagret og venter på bekreftelse fra uavhengig kilde.')
    elif next_pair:
        due = date.fromisoformat(next_pair['outcome_date']).strftime('%d.%m.%Y')
        lines.append(f"Registrering før børsåpning bekreftet for {next_pair['candidate']} og "
                     f"{next_pair['control']}. Planlagt 20. børsdag {due}.")
    elif count:
        lines.append('Registrering før børsåpning er ennå ikke bekreftet. Se detaljer i Learning 2.0.')
    return lines


def _message(report):
    failures = report['failures']
    if failures:
        operations = f'Drift · {failures[0]}'
        if len(failures) > 1:
            operations += f' (+{len(failures) - 1} andre avvik)'
    elif report.get('scheduled_pause'):
        operations = 'Drift · planlagt pause. Siste kjøredag kontrollert.'
    else:
        operations = 'Drift · ingen manglende kjøringer.'
    progress = report.get('learning_progress') or {}
    measured = {row['horizon_days']: row.get('measured_count', 0)
                for row in progress.get('measured_shadow_horizons', [])}
    counts = '/'.join(str(measured.get(day, 0)) for day in HORIZONS)
    activity = (f"Siste 24 timer · Nye observasjoner {report.get('new_observations', '–')} · "
                f"Nye målinger {report.get('new_measurements', '–')}.")
    timing = report.get('oslo_entry_timing') or {}
    entry_lines = []
    if timing:
        entry_lines.append(f"Inngangstest Oslo · {timing['verified']}/{timing['registered']} verifisert · "
                           f"{timing['due_without_result']} forfalt uten resultat.")
        if timing['missing_preopen_plan']:
            entry_lines.append(f"{timing['missing_preopen_plan']} manglet prisgrense ved åpning.")
        if (timing.get('last_capture') or {}).get('status') == 'BLOCKED_REPORT_DATA':
            entry_lines.append('Siste Oslo-rapport manglet godkjent kandidat- eller markedsgrunnlag.')
        if timing['verified']:
            difference = f"{timing['difference_pp']:+.2f}".replace('.', ',')
            entry_lines.append(f"Venteregel {difference} pp mot neste åpning etter modellkostnader · "
                               f"Tapte oppganger {timing['missed_gains']}.")
    return '\n'.join([operations, '', *_measurement_summary(report.get('measurement_audit')),
                      *_pair_summary(report.get('independent_check')), *entry_lines, '', activity,
                      f'Målt etter 1/5/20/60 børsdager · {counts}.', '',
                      'Detaljer i Learning 2.0 → Datakontroll for Shadow-målinger.'])


def send_daily_if_due(*, now=None, repair_id=None):
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/Fortaleza")).date()
    if today < START:
        return {"status": "OUTSIDE_MONITORING_WINDOW"}
    if now.astimezone(ZoneInfo("America/Fortaleza")).hour < 8:
        return {"status": "NOT_DUE_YET", "date": today.isoformat()}
    ledger = read_json(LEDGER, LEDGER_PATH, {})
    ledger = dict(ledger) if isinstance(ledger, dict) else {}
    # Explicit operator recovery can deliver corrected evidence once without
    # deleting/replacing the daily message the user already received.
    if repair_id is not None:
        if not isinstance(repair_id,str) or not repair_id.isalnum() or len(repair_id)>64:
            raise ValueError('A bounded alphanumeric repair ID is required')
    receipt_key = today.isoformat() + (':repair:'+repair_id if repair_id else '')
    prior = ledger.get(receipt_key, {})
    if isinstance(prior, dict) and prior.get("sent") is True:
        return {"status": "ALREADY_SENT", "date": today.isoformat()}
    report = evaluate(now)
    from notifier import send_pushover_alert, normalize_notification_result
    text = _message(report)
    try:
        ok, detail = normalize_notification_result(send_pushover_alert(
            text, title=f"Shadow/læring daglig {report['status']}", relevance_event=None))
    except Exception as exc:
        ok, detail = False, type(exc).__name__
    # A deduplicated notification is NOT proof of a new Pushover delivery.
    delivery = str(detail or "")
    actual_delivery = bool(ok) and "duplicate" not in delivery.lower()
    report.update({"sent": actual_delivery, "delivery": delivery[:180],
                   "delivery_status": "SENT" if actual_delivery else
                   ("DUPLICATE_SUPPRESSED" if ok else "FAILED")})
    if repair_id:
        report['repair_id'] = repair_id
    ledger[receipt_key] = report
    write_json(LEDGER, LEDGER_PATH, ledger)
    return report
