"""Bounded availability audit of archived point-in-time staging inputs."""
from datetime import datetime, timezone

from learning_experiments import FRAME_KEY
from learning_runtime import INDEX, load_frame
from services.storage_service import get_storage_service
from staged_entry_sector_research import can_use_historical_snapshot

KEY = 'strategy_history/staged_sector_progress.json'


def _has_evidence(frame):
    return can_use_historical_snapshot({
        'as_of': frame.get('at'), 'candidates': (frame.get('pipeline') or {}).get('candidates') or []})


def run_once(*, service=None, limit=2):
    service = service or get_storage_service()
    previous = service.read_json(KEY, {}) or {}
    stamp = service.json_fingerprint(FRAME_KEY)
    legacy = previous.get('legacy')
    legacy_changed = legacy is None or legacy.get('fingerprint') != stamp
    if legacy_changed:
        frames = service.read_json(FRAME_KEY, []) or []
        legacy = {'fingerprint': stamp,
                  'runs': [frame['run_id'] for frame in frames if frame.get('run_id')],
                  'total': len(frames), 'eligible': sum(_has_evidence(frame) for frame in frames)}
    index = service.read_json(INDEX, {}) or {}
    recent = [row for row in index.get('records', [])
              if row.get('engine') == 'SUPER_PORTFOLIO' and row.get('status') == 'READY'][-240:]
    stored = {} if legacy_changed else previous.get('archive') or {}
    archived = {row['sha256']: stored[row['sha256']] for row in recent if row['sha256'] in stored}
    pending = [row for row in recent if row['sha256'] not in archived]
    for record in pending[:max(1, min(limit, 4))]:
        try:
            frame = load_frame(record)
            if frame.get('run_id') in legacy['runs']:
                status = 'LEGACY'
            else:
                status = 'ELIGIBLE' if _has_evidence(frame) else 'MISSING_AS_OF'
        except (TypeError, ValueError, KeyError, OSError):
            status = 'UNREADABLE'
        archived[record['sha256']] = status
    if legacy == previous.get('legacy') and archived == stored:
        return previous
    eligible = legacy['eligible'] + sum(value == 'ELIGIBLE' for value in archived.values())
    missing = legacy['total'] - legacy['eligible'] + sum(value == 'MISSING_AS_OF' for value in archived.values())
    unreadable = sum(value == 'UNREADABLE' for value in archived.values())
    state = {'status': 'READY_FOR_REPLAY' if eligible >= 15 else 'WAITING_FOR_POINT_IN_TIME_SIGNALS',
             'eligible': eligible, 'missing_as_of': missing, 'total': eligible + missing + unreadable,
             'unreadable': unreadable, 'pending': len(recent) - len(archived),
             'legacy': legacy, 'archive': archived, 'trials_completed': 0, 'production_changed': False,
             'note': 'Historical purchase signals and sector/industry as-of classifications required.',
             'updated_at': datetime.now(timezone.utc).isoformat()}
    service.write_json(KEY, state)
    return state
