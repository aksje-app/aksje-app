"""Read existing operational and unitized account evidence for Learning 2.0."""
from datetime import timedelta
from math import isfinite
from statistics import median

from learning_evidence import at


def required_delivery(service, now):
    cutoff = now - timedelta(days=7)
    rows = service.read_json('market_intelligence/job_history.json', []) or []
    reports = {}
    for row in rows:
        if (not str(row.get('job_id', '')).startswith('MI-REQUIRED-')
                or row.get('pushover_sent') is not True or not row.get('planned_at')
                or 'TEST' in str(row.get('trigger', '')).upper()):
            continue
        try:
            planned, finished = at(row['planned_at']), at(row['completed_at'])
        except (TypeError, AttributeError, ValueError, KeyError):
            continue
        if cutoff <= planned <= finished <= now:
            key = (row['job_id'], planned)
            delay = (finished - planned).total_seconds() / 60
            reports[key] = min(reports.get(key, delay), delay)
    delays = list(reports.values())
    return {'window_days': 7, 'delivered_count': len(delays),
            'median_minutes': round(median(delays), 2) if delays else None,
            'maximum_minutes': round(max(delays), 2) if delays else None}


def realized_change(service, changes, now):
    """Observed flow-adjusted returns around the most recent approved change."""
    from services.restart_ui_snapshot import read
    applied = [change for change in changes if change.get('status') == 'APPLIED']
    if not applied or applied[-1].get('source') != 'LEARNING_2_APPROVAL':
        return {'status': 'VENTER PÅ GODKJENT ENDRING'}
    last = applied[-1]
    try:
        projection = read('autonomy', storage=service, refresh=False)
    except ValueError:
        projection = None
    effect = {'status': 'MANGLER VERIFISERTE NAV-PUNKTER', 'change_id': last['change_id']}
    if not projection or projection.get('loading'):
        return effect
    changed = at(last['timestamp'])
    if now - at(projection['verified_at']) > timedelta(days=4):
        return effect
    daily = {}
    for point in (projection.get('data') or {}).get('nav_history', []):
        value = point.get('net_return_pct')
        if type(value) not in {int, float} or not isfinite(value) or value <= -100:
            continue
        stamp = at(point['at'])
        if stamp.date() != changed.date() and (stamp.date() not in daily or stamp > daily[stamp.date()][0]):
            daily[stamp.date()] = (stamp, 1 + value / 100)
    before = sorted(value for value in daily.values() if value[0] < changed)[-20:]
    after = sorted(value for value in daily.values() if changed < value[0] <= now)[:20]
    effect.update(before_observations=len(before), after_observations=len(after))
    if min(len(before), len(after)) < 20:
        return effect
    base, followup = (100 * (part[-1][1] / part[0][1] - 1) for part in (before, after))
    return {**effect, 'status': 'OBSERVERT NETTO NOK', 'before_return_pct': base,
            'after_return_pct': followup, 'difference_pp': followup - base,
            'before_window': [before[0][0].isoformat(), before[-1][0].isoformat()],
            'after_window': [after[0][0].isoformat(), after[-1][0].isoformat()],
            'basis': 'Ujustert før/etter-sammenligning av faktisk nettoavkastning med kapitalflytjustering.',
            'nav_source_sha256': projection['sha256']}
