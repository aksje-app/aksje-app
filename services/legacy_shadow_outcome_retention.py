"""One-time retirement of derived results from the pre-November Shadow method."""

from contextlib import closing
from datetime import datetime, timezone
import json

from services.learning_outcome_integrity import MAX_BYTES, SOURCE, STATUS as QUARANTINED


RECEIPT = 'maintenance/legacy_shadow_outcome_retirement_v2.json'
LEGACY_END = datetime(2026, 11, 9, tzinfo=timezone.utc)


def _is_legacy_reference(row):
    # The original registration used LOW-. The corrected method introduced LOW2-.
    if (not str(row.get('observation_id') or '').startswith('LOW-')
            or row.get('measurement_policy') is not None
            or row.get('status') == QUARANTINED or row.get('outcome_quarantine')
            or not isinstance(row.get('decision_snapshot'), dict)):
        return False
    try:
        registered = datetime.fromisoformat(row['registered_at'])
        return registered.utcoffset() is not None and registered < LEGACY_END
    except (KeyError, TypeError, ValueError):
        return False


def retire(storage, *, now=None):
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError('Legacy Shadow cleanup requires authoritative PostgreSQL')
    now = now or datetime.now(timezone.utc)
    with closing(storage._conn()) as conn, conn, conn.cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='10s'")
        storage._lock_shared_keys(cur, {SOURCE, RECEIPT})
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (RECEIPT,))
        prior = cur.fetchone()
        if prior:
            return {**json.loads(prior[0]), 'state': 'ALREADY_COMPLETED'}
        cur.execute('SELECT pg_database_size(current_database())')
        physical_before, = cur.fetchone()
        cur.execute('SELECT octet_length(payload), pg_column_size(payload) FROM app_kv_store WHERE name=%s FOR UPDATE', (SOURCE,))
        size = cur.fetchone()
        if not size:
            return {'state': 'SOURCE_MISSING'}
        if size[0] > MAX_BYTES:
            raise ValueError('Legacy Shadow source exceeds maintenance limit')
        cur.execute('SELECT payload FROM app_kv_store WHERE name=%s', (SOURCE,))
        rows = json.loads(cur.fetchone()[0])
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError('Invalid Shadow observation source')
        observations = daily_marks = horizon_measurements = 0
        document_after = size[0]
        stored_after = size[1]
        for row in rows:
            if not _is_legacy_reference(row):
                continue
            marks = row.get('daily_marks')
            horizons = row.get('horizon_measurements')
            if (not isinstance(marks, list) and marks is not None
                    or not isinstance(horizons, dict) and horizons is not None):
                raise ValueError('Invalid legacy outcome container')
            if not marks and not horizons:
                continue
            daily_marks += len(marks or [])
            horizon_measurements += len(horizons or {})
            observations += 1
            row.update(daily_marks=[], horizon_measurements={})
        if observations:
            cleaned = json.dumps(rows, ensure_ascii=False, separators=(',', ':'))
            cur.execute('UPDATE app_kv_store SET payload=%s, updated_at=now()::text WHERE name=%s', (cleaned, SOURCE))
            cur.execute('SELECT payload=%s, octet_length(payload), pg_column_size(payload) FROM app_kv_store WHERE name=%s',
                        (cleaned, SOURCE))
            verified, document_after, stored_after = cur.fetchone()
            if not verified:
                raise ValueError('Legacy Shadow read-back did not match')
        cur.execute('SELECT pg_database_size(current_database())')
        physical_after, = cur.fetchone()
        result = {'state': 'COMPLETED', 'at': now.isoformat(), 'observations': observations,
                  'deleted_daily_marks': daily_marks, 'deleted_horizon_measurements': horizon_measurements,
                  'document_bytes_before': size[0], 'document_bytes_after': document_after,
                  'stored_value_bytes_before': size[1], 'stored_value_bytes_after': stored_after,
                  'database_bytes_before': physical_before, 'database_bytes_after': physical_after}
        cur.execute('INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,now()::text)',
                    (RECEIPT, json.dumps(result)))
        return result
