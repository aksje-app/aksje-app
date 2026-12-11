"""Share immutable canonical analysis fields with their mutable delivery view."""
from hashlib import sha256
import json
import os
import re

from services import compact_history_codec as codec
from services import storage_references as refs

PREFIX = codec.SCOPES[0]
DELIVERY_PREFIX = 'market_intelligence/runs/'
_NAME = re.compile(r'[A-Za-z0-9_.-]+\.json')
_FIELD = re.compile(r'[A-Za-z0-9_-]{1,80}')
MIN_FIELD_BYTES = 1024
# The bounded SQL retention inventory reads these fields without materialising
# a complete analysis. Keep its delivery state inline in the wrapper document.
RETENTION_INLINE_FIELDS = frozenset({
    'run_id', 'created_at', 'report_status', 'final_release_gate', 'persistence',
    'analysis_aborted', 'test_run', 'trigger', 'report_revision',
})


def enabled(storage):
    return (os.getenv('STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED', '').strip().lower()
            in {'1', 'true', 'yes', 'on'} and refs.authoritative_postgres(storage))


def is_result_name(name):
    return isinstance(name, str) and name.startswith(PREFIX) and bool(_NAME.fullmatch(name[len(PREFIX):]))


def is_delivery_name(name):
    return isinstance(name, str) and name.startswith(DELIVERY_PREFIX) and bool(_NAME.fullmatch(name[len(DELIVERY_PREFIX):]))


def wire(value):
    return json.dumps(value, ensure_ascii=False, default=str)


def canonical_hash(payload):
    return sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), default=str).encode()).hexdigest()


def validate_record(name, record):
    if (not isinstance(record, dict) or not isinstance(record.get('payload'), dict)
            or name != PREFIX + str(record.get('result_id')) + '.json'
            or not isinstance(record.get('run_id'), str)
            or record['payload'].get('run_id') != record['run_id']
            or canonical_hash(record['payload']) != record.get('content_hash')):
        raise refs.StorageReferenceError('Invalid canonical analysis identity or checksum')


def encoded_result(record):
    target = refs.version_key(record['payload'])
    return refs.referenced_fields(record, {'payload': refs.reference(target, record['payload'])}), target


def write_immutable_result(storage, conn, cursor, name, record):
    """Create source and reference atomically, or reuse the earlier result.

    The savepoint also removes a newly staged source if a concurrent legacy
    writer wins the immutable result insert. A conflicting retry creates no
    orphan source version.
    """
    from services.storage_service import _load_json_document

    validate_record(name, record)
    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s FOR SHARE', (name,))
    existing = cursor.fetchone()
    if existing is not None:
        return _load_json_document(name, existing[0], storage=storage, connection=conn)
    encoded, target = encoded_result(record)
    cursor.execute('SAVEPOINT canonical_shared_result')
    target_wire = wire(record['payload'])
    if codec.writer_enabled():
        target_wire = codec.encode(target_wire)
    cursor.execute("""INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
        ON CONFLICT(name) DO NOTHING RETURNING name""", (target, target_wire))
    if cursor.fetchone() is None:
        cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s FOR SHARE', (target,))
        row = cursor.fetchone()
        actual = _load_json_document(target, row[0], storage=storage, connection=conn) if row else None
        if refs.content_hash(actual) != refs.content_hash(record['payload']):
            raise refs.StorageReferenceError('Canonical shared source checksum differs')
    cursor.execute("""INSERT INTO app_kv_store(name,payload,updated_at) VALUES (%s,%s,NOW()::text)
        ON CONFLICT(name) DO NOTHING RETURNING payload""", (name, wire(encoded)))
    row = cursor.fetchone()
    if row is None:
        cursor.execute('ROLLBACK TO SAVEPOINT canonical_shared_result')
        cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s FOR SHARE', (name,))
        row = cursor.fetchone()
        if row is None:
            raise refs.StorageReferenceError('Canonical result disappeared after publication')
    cursor.execute('RELEASE SAVEPOINT canonical_shared_result')
    return _load_json_document(name, row[0], storage=storage, connection=conn)


def encode_delivery(storage, conn, cursor, name, delivery):
    """Share only equal large fields; every changed delivery field stays inline."""
    from services.storage_service import _load_json_document

    if (not enabled(storage) or not name.startswith(DELIVERY_PREFIX)
            or not isinstance(delivery, dict) or refs.has_references(delivery)):
        return delivery
    run_id = delivery.get('run_id')
    if not isinstance(run_id, str) or name != DELIVERY_PREFIX + run_id + '.json':
        return delivery
    identity = delivery.get('canonical_result')
    result_id = identity.get('result_id') if isinstance(identity, dict) else 'RESULT-' + run_id
    source_key = PREFIX + str(result_id) + '.json'
    if not is_result_name(source_key):
        return delivery
    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s FOR SHARE', (source_key,))
    row = cursor.fetchone()
    if row is None:
        return delivery
    record = _load_json_document(source_key, row[0], storage=storage, connection=conn)
    validate_record(source_key, record)
    if record['run_id'] != run_id:
        raise refs.StorageReferenceError('Delivery and canonical run identities differ')
    # Only a canonical result already published in shared form may be reused.
    # Historical conversion runs separately with its own approved manifest.
    encoded = json.loads(row[0])
    unpacked = codec.decode(encoded)
    if unpacked is not None:
        encoded = json.loads(unpacked)
    if not isinstance(encoded, dict) or refs.FIELDS not in encoded:
        return delivery
    source = encoded[refs.FIELDS].get('fields', {}).get('payload')
    info = refs.reference_info(source)
    if info is None or info[2] is not None or info[0] != refs.version_key(record['payload']):
        raise refs.StorageReferenceError('Canonical payload reference is invalid')
    cursor.execute('SELECT payload FROM app_kv_store WHERE name=%s FOR SHARE', (info[0],))
    target_row = cursor.fetchone()
    if target_row is None:
        raise refs.StorageReferenceError('Canonical shared source is missing')
    target_value = _load_json_document(info[0], target_row[0], storage=storage, connection=conn)
    if refs.content_hash(target_value) != refs.content_hash(record['payload']):
        raise refs.StorageReferenceError('Canonical shared source changed during delivery')
    fields = matching_fields(delivery, record['payload'], info[0])
    return refs.referenced_fields(delivery, fields) if fields else delivery


def matching_fields(delivery, payload, target, *, exact_wire=False):
    fields = {}
    for field, value in delivery.items():
        if (not isinstance(field, str) or field in RETENTION_INLINE_FIELDS
                or field not in payload or not _FIELD.fullmatch(field)):
            continue
        raw = wire(value)
        if len(raw.encode()) < MIN_FIELD_BYTES:
            continue
        equal = raw == wire(payload[field]) if exact_wire else refs.content_hash(value) == refs.content_hash(payload[field])
        if equal:
            fields[field] = refs.reference(target, value, field)
    return fields
