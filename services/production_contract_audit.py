"""Read-only acceptance of the existing NOK grants, journals and Learning 2.0.

This is an operator reader, never an activation, strategy or notification entry
point. One PostgreSQL snapshot owns every route, bundle and archived payload.
Only counts, controlled statuses and checksums leave the reader.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from time import monotonic


LEARNING_PREFIX = 'controlled_learning/v2/'
LEARNING_INDEX = LEARNING_PREFIX + 'intake.json'
LEARNING_STATE = LEARNING_PREFIX + 'state.json'
KNOWN_LEARNING_KEYS = frozenset((LEARNING_INDEX, LEARNING_STATE,
                               LEARNING_PREFIX + 'intake_journal.json',
                               LEARNING_PREFIX + 'prospective.json'))
MAX_LEARNING_METADATA_ROWS = 10000


class ReadOnlyContractStorage:
    """Minimal decoder adapter: no schema initialization or extra connections."""
    allow_local_fallback = False

    def __init__(self, connection):
        self.connection = connection
        self.raw_metadata = {}

    def using_postgres(self):
        return True

    def _conn(self):
        raise RuntimeError('Contract audit cannot open another database connection')

    def _load_reference_targets(self, keys, *, connection=None):
        from services.storage_service import StorageService
        if connection is not None and connection is not self.connection:
            raise RuntimeError('Contract audit reference left its read-only snapshot')
        return StorageService._load_reference_targets(self, keys, connection=self.connection)

    def read_json(self, name, default=None):
        from services.storage_service import _load_json_document
        with self.connection.cursor() as cursor:
            cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s', (name,))
            row = cursor.fetchone()
        if row is None:
            return default
        raw = row[0].encode('utf-8')
        self.raw_metadata[name] = {'wire_bytes': len(raw), 'raw_sha256': sha256(raw).hexdigest()}
        return _load_json_document(name, row[0], storage=self, connection=self.connection,
                                   read_only_snapshot=True)

    def __getattr__(self, name):
        if name.startswith(('write', 'mutate', 'delete', 'append', 'init_db')):
            raise RuntimeError('Contract audit does not expose storage mutations')
        raise AttributeError(name)


@contextmanager
def readonly_snapshot(storage, *, statement_timeout_seconds=30):
    """Force server-enforced READ ONLY before the first query; always roll back."""
    from services.production_restart import require_backend
    require_backend(storage)
    if type(statement_timeout_seconds) is not int or not 1 <= statement_timeout_seconds <= 600:
        raise ValueError('Bounded statement timeout required')
    connection = storage._conn()
    try:
        connection.set_session(readonly=True, isolation_level='REPEATABLE READ', autocommit=False)
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('statement_timeout',%s,true)",
                           (str(statement_timeout_seconds * 1000),))
            # Full journal validation can spend minutes on CPU between blob reads.
            cursor.execute("SELECT set_config('idle_in_transaction_session_timeout','900000',true)")
            cursor.execute('SHOW transaction_read_only')
            if cursor.fetchone()[0] != 'on':
                raise RuntimeError('Contract audit requires server-enforced read-only transactions')
        yield ReadOnlyContractStorage(connection)
    finally:
        try:
            connection.rollback()
        finally:
            connection.close()


def _learning(view, deadline, expected_hashes):
    """Hash the whole namespace, load only the two actual activation indexes."""
    from app_version import AUTONOMY_STRATEGY_VERSION_ID
    records = []
    hashes = {}
    indexes = {}
    with view.connection.cursor() as cursor:
        cursor.execute("""
            SELECT name,octet_length(payload),encode(sha256(convert_to(payload,'UTF8')),'hex'),
                   CASE WHEN name=ANY(%s) AND octet_length(payload)<=4194304 THEN payload END
            FROM app_kv_store WHERE name LIKE %s ORDER BY name LIMIT %s
        """, ([LEARNING_INDEX, LEARNING_STATE], LEARNING_PREFIX + '%', MAX_LEARNING_METADATA_ROWS + 1))
        while True:
            rows = cursor.fetchmany(100)
            if not rows:
                break
            if monotonic() > deadline or len(records) + len(rows) > MAX_LEARNING_METADATA_ROWS:
                raise TimeoutError('Learning metadata exceeded the audit budget')
            for name, size, fingerprint, raw in rows:
                hashes[name] = fingerprint
                record = {'key_sha256': sha256(name.encode()).hexdigest(),
                          'wire_bytes': size, 'raw_sha256': fingerprint}
                if name in KNOWN_LEARNING_KEYS:
                    record['name'] = name
                records.append(record)
                if name in (LEARNING_INDEX, LEARNING_STATE):
                    if raw is None:
                        raise ValueError('Learning index exceeds the audit bound')
                    value = json.loads(raw)
                    if not isinstance(value, dict):
                        raise ValueError('Learning index must be an object')
                    indexes[name] = value
    campaign = indexes.get(LEARNING_INDEX, {}).get('campaign')
    job = indexes.get(LEARNING_STATE, {}).get('job') or {}
    if campaign is not None and not isinstance(campaign, dict):
        raise ValueError('Learning campaign must be an object')
    if not isinstance(job, dict):
        raise ValueError('Learning checkpoint must be an object')
    commit = (os.getenv('RENDER_GIT_COMMIT') or os.getenv('GIT_COMMIT') or os.getenv('SOURCE_COMMIT') or '').strip()
    expected_strategy = AUTONOMY_STRATEGY_VERSION_ID + ':' + commit
    known_commit = bool(commit) and commit not in ('ukjent', 'unknown')
    strategy = (campaign or {}).get('strategy_id')
    job_strategy = job.get('strategy_id')
    return {
        'rows': len(records), 'wire_bytes': sum(row['wire_bytes'] for row in records),
        'records': records, 'campaign_index_present': LEARNING_INDEX in hashes,
        'active_campaign_present': bool(campaign),
        'campaign_strategy_id_sha256': sha256(str(strategy).encode()).hexdigest() if strategy else None,
        'campaign_strategy_matches_runtime': strategy == expected_strategy
            if isinstance(strategy, str) and known_commit else None,
        'running_checkpoint_present': job.get('status') == 'RUNNING',
        'checkpoint_strategy_matches_runtime': job_strategy == expected_strategy
            if isinstance(job_strategy, str) and known_commit else None,
        'worker_exit': 'EXITED' if indexes.get(LEARNING_STATE, {}).get('worker_exit') == 'EXITED' else 'OTHER_OR_ABSENT',
        'evidence_rows': sum(name.startswith(LEARNING_PREFIX + 'evidence/') for name in hashes),
        'source_rows': sum(name.startswith(LEARNING_PREFIX + 'sources/') for name in hashes),
        'baseline_matches': None if expected_hashes is None else hashes == expected_hashes,
    }


def audit_production_contracts(storage, *, expected_learning_hashes=None, emit=None,
                               statement_timeout_seconds=30, max_snapshot_seconds=600):
    """Verify all three existing routes without changing their RUNNING/PAUSED state.

    A shared bundle is decoded once and each family journal is replayed once.
    An optional exact Learning namespace baseline is a fail-closed preservation
    gate, not permission to relabel a campaign. Call with quiescent writers when
    exact equality is required. Exceptions become payload-free BLOCKED results.
    """
    from services import production_restart as control, simulation_restart as restart
    from services.economic_opening import digest

    if type(max_snapshot_seconds) is not int or not 1 <= max_snapshot_seconds <= 1800:
        raise ValueError('Bounded contract snapshot budget required')
    if expected_learning_hashes is not None and (not isinstance(expected_learning_hashes, dict)
            or any(not isinstance(key, str) or not key.startswith(LEARNING_PREFIX)
                   or not isinstance(value, str) or len(value) != 64
                   for key, value in expected_learning_hashes.items())):
        raise ValueError('Explicit Learning namespace checksum mapping required')
    started = monotonic()
    deadline = started + max_snapshot_seconds
    result = {'status': 'BLOCKED', 'schema': 'PRODUCTION_CONTRACT_AUDIT_V1',
              'read_only': True, 'families': [], 'bundles': []}
    stage = 'TRUST_CONFIGURATION'
    try:
        if os.getenv('APP_ENVIRONMENT') != 'production':
            raise ValueError('Production contract audit requires the existing production environment')
        installation = control.installation()
        control._certificate()
        result['installation_sha256'] = sha256(installation.encode()).hexdigest()
        # No certificate contents, filenames or environment values leave the reader.
        result['certificate_pin_verified'] = True
        stage = 'READ_ONLY_SNAPSHOT'
        with readonly_snapshot(storage, statement_timeout_seconds=statement_timeout_seconds) as view:
            with view.connection.cursor() as cursor:
                cursor.execute('SELECT transaction_timestamp()::text')
                result['snapshot_at'] = cursor.fetchone()[0]
            stage = 'LEARNING_PRESERVATION'
            result['learning2'] = _learning(view, deadline, expected_learning_hashes)
            if result['learning2']['baseline_matches'] is False:
                raise ValueError('Learning preservation baseline changed')
            if (result['learning2']['active_campaign_present']
                    and result['learning2']['campaign_strategy_matches_runtime'] is not True):
                raise ValueError('Active Learning campaign requires its reviewed runtime profile')
            if (result['learning2']['running_checkpoint_present']
                    and result['learning2']['checkpoint_strategy_matches_runtime'] is not True):
                raise ValueError('Running Learning checkpoint requires its reviewed runtime profile')
            stage = 'SELECTED_ROUTES'
            groups = {}
            for family in restart.CAPITALS:
                pointer = control._selected_pointer(family, view)
                if pointer is None:
                    raise ValueError('Every expected NOK family must retain its selected route')
                groups.setdefault(pointer['period_id'], []).append((family, pointer))
            for period, selections in groups.items():
                if monotonic() > deadline:
                    raise TimeoutError('Contract audit exceeded its snapshot budget')
                stage = 'BUNDLE_AND_JOURNAL'
                key = restart._key(period)
                bundle = view.read_json(key)
                if not isinstance(bundle, dict) or bundle.get('period_id') != period:
                    raise ValueError('Selected bundle period mismatch')
                families = tuple(family for family, _ in selections)
                # Preserve normal accounting replay and bounded archive validation.
                restart.verify_bundle(bundle, families=families)
                result['bundles'].append({'key_sha256': sha256(key.encode()).hexdigest(),
                                          **view.raw_metadata[key], 'families_verified': len(families)})
                for family, pointer in selections:
                    stage = 'SIGNED_GRANT_AND_CONTROL'
                    control._check_record(bundle, family, running=False)
                    record = bundle['production_controls'][family]
                    if record['status'] not in ('RUNNING', 'PAUSED'):
                        raise ValueError('Unknown production control status')
                    if pointer['grant_sha256'] != digest(record['grant']):
                        raise ValueError('Route authorization mismatch')
                    document = bundle['accounts'][family]
                    result['families'].append({
                        'family': family, 'status': record['status'],
                        'route_raw_sha256': view.raw_metadata[control.route_key(family)]['raw_sha256'],
                        'route_sha256': digest(pointer), 'grant_sha256': digest(record['grant']),
                        'opening_sha256': document['opening_sha256'],
                        'approval_sha256': record['approval_sha256'],
                        'event_count': len(document['events']),
                        'event_head_sha256': document['events'][-1]['hash'],
                        'control_event_count': len(record['transitions']),
                        'control_head_sha256': record['transitions'][-1]['hash'],
                        'account_sha256': digest(document['account']),
                    })
                del bundle, document, record
            if monotonic() > deadline:
                raise TimeoutError('Contract audit exceeded its snapshot budget')
            result['families'].sort(key=lambda row: row['family'])
        result['status'] = 'AUDITED'
    except Exception as exc:
        result['status'] = 'BLOCKED'
        result['failure'] = {'stage': stage, 'reason_type': type(exc).__name__}
    result['elapsed_seconds'] = round(monotonic() - started, 3)
    if emit is not None:
        emit(result)
    return result
