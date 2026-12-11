"""Lossless wire encoding for large report and NOK companion documents."""

import base64
import gzip
from hashlib import sha256
import io
import json
import os
import re

MARKER = '__compact_history_gzip_v1__'
MAX_RAW = 24 * 1024**2
MIN_RAW = 128 * 1024
MAX_PACKED = 12 * 1024**2
SCOPES = (
    'autonomi_core/learning_reporting/results/',
    'autonomous_portfolio/nok_preparation/',
    'autonomous_portfolio/nok_learning_receipts/',
)
_DOCUMENT = re.compile(r'[A-Za-z0-9_.-]+\.json')


class CompactHistoryError(ValueError):
    """Persisted compact history failed integrity validation."""


def eligible(name):
    return any(name.startswith(prefix) and _DOCUMENT.fullmatch(name[len(prefix):]) for prefix in SCOPES)


def can_decode(name):
    return eligible(name) or bool(re.fullmatch(r'storage_shared/v1/[0-9a-f]{64}\.json', name))


def writer_enabled():
    return os.getenv('STORAGE_COMPACT_HISTORY_ENABLED', '').lower() in {'1', 'true'}


def encode(raw):
    value = raw.encode('utf-8')
    if not MIN_RAW <= len(value) <= MAX_RAW:
        return raw
    packed = gzip.compress(value, compresslevel=1, mtime=0)
    if len(packed) > MAX_PACKED:
        return raw
    envelope = json.dumps({MARKER: {
        'bytes': len(value), 'sha256': sha256(value).hexdigest(),
        'gzip': base64.b64encode(packed).decode('ascii'),
    }}, separators=(',', ':'))
    return envelope if len(envelope) <= len(value) * 0.75 else raw


def encode_write(name, raw):
    if writer_enabled() and eligible(name):
        return encode(raw)
    return raw


def decode(value, *, limit=MAX_RAW):
    if not isinstance(value, dict) or set(value) != {MARKER}:
        return None
    try:
        info = value[MARKER]
        size = info['bytes']
        if type(size) is not int or not MIN_RAW <= size <= min(limit, MAX_RAW):
            raise CompactHistoryError('Invalid decoded history size')
        data = info['gzip']
        if not isinstance(data, str) or len(data) > 4 * ((MAX_PACKED + 2) // 3):
            raise CompactHistoryError('Invalid encoded history size')
        packed = base64.b64decode(data, validate=True)
        if len(packed) > MAX_PACKED:
            raise CompactHistoryError('Encoded history exceeds limit')
        with gzip.GzipFile(fileobj=io.BytesIO(packed)) as stream:
            raw = stream.read(size + 1)
        if len(raw) != size or sha256(raw).hexdigest() != info['sha256']:
            raise CompactHistoryError('Compact history checksum mismatch')
        return raw.decode('utf-8')
    except (KeyError, TypeError, ValueError, OSError, EOFError) as exc:
        if isinstance(exc, CompactHistoryError):
            raise
        raise CompactHistoryError('Invalid compact history payload') from exc
