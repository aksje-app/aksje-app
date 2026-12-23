"""Unlisted, durable report delivery with a shared expiry and bounded cleanup."""
from __future__ import annotations

import base64
from contextlib import closing
import hashlib
import json
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, MutableMapping

from durable_runtime import read_json, write_json
from services.storage_references import authoritative_postgres
from services.storage_service import get_storage_service
from storage_architecture import runtime_data_path

INDEX_KEY = "public_reports/index.json"
INDEX_PATH = runtime_data_path("public_reports", "index.json")
MAX_REPORTS = 32
RETENTION_HOURS = 24
REPORT_LIFETIME = timedelta(hours=RETENTION_HOURS)
PUBLIC_FILES_INDEX_KEY = "public_files/index.json"
PUBLIC_FILES_INDEX_PATH = runtime_data_path("public_files", "index.json")
MAX_PUBLIC_FILES = 64
DELETE_BATCH = 100
TOKEN_PATTERN = r"[A-Za-z0-9_-]{32,128}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _document_key(token: str) -> str:
    return f"public_reports/{token}.json"


def report_time(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def report_expired(created_at: Any, *, now: datetime | None = None) -> bool:
    issued = report_time(created_at)
    return issued is not None and issued + REPORT_LIFETIME <= (now or _now())


def _link_deadline(record: Mapping) -> datetime | None:
    expires = report_time(record.get("expires_at"))
    issued = report_time(record.get("created_at"))
    if not expires:
        return None
    return min(expires, issued + REPORT_LIFETIME) if issued else expires


def _live(record, now):
    deadline = _link_deadline(record)
    return bool(deadline and deadline > now)


def _valid_token(token):
    return isinstance(token, str) and re.fullmatch(TOKEN_PATTERN, token) is not None


def _index_after_insert(current, item, limit):
    rows = current if isinstance(current, list) else []
    return [item, *(dict(row) for row in rows if isinstance(row, Mapping) and row.get("token") != item["token"])][:limit]


def _publish(index_key, index_path, limit, payload):
    prefix = index_key.rsplit("/", 1)[0]
    key = f'{prefix}/{payload["token"]}.json'
    metadata = {field: value for field, value in payload.items() if not field.endswith("_base64")}
    storage = get_storage_service()
    if authoritative_postgres(storage):
        storage.write_json_documents({key: payload}, mutate={
            index_key: lambda current: _index_after_insert(current, metadata, limit)})
    else:
        write_json(key, runtime_data_path(*key.split("/")), payload)
        current = read_json(index_key, index_path, [])
        write_json(index_key, index_path, _index_after_insert(current, metadata, limit))


def publish_durable_pdf(
    run: MutableMapping[str, Any], pdf_bytes: bytes, *,
    token_field: str = "public_report_token",
    filename_field: str = "public_pdf_name",
    document_kind: str = "main",
) -> str:
    now = _now()
    issued = report_time(run.get("created_at") or run.get("generated_at")) or now
    if report_expired(issued, now=now):
        return ""
    token = str(run.get(token_field) or "").strip()
    if not _valid_token(token):
        token = secrets.token_urlsafe(32)
        run[token_field] = token
    name = Path(str(run.get(filename_field) or "rapport.pdf")).name
    payload = {
        "token": token, "report_id": str(run.get("report_id") or run.get("run_id") or ""),
        "filename": name if name.lower().endswith(".pdf") else f"{name}.pdf",
        "created_at": issued.isoformat(timespec="seconds"),
        "expires_at": (issued + REPORT_LIFETIME).isoformat(timespec="seconds"),
        "document_kind": str(document_kind or "main"),
        "pdf_base64": base64.b64encode(bytes(pdf_bytes)).decode("ascii"),
    }
    _publish(INDEX_KEY, INDEX_PATH, MAX_REPORTS, payload)
    return token


def _load(prefix, token):
    clean = str(token or "").strip()
    if not _valid_token(clean):
        return {}
    key = _document_key(clean) if prefix == "public_reports" else f"{prefix}/{clean}.json"
    storage = get_storage_service()
    payload = (storage.read_json(key, {}) if authoritative_postgres(storage) else
               read_json(key, runtime_data_path(*key.split("/")), {}))
    if not isinstance(payload, Mapping) or payload.get("token") != clean or not _live(payload, _now()):
        return {}
    return payload


def load_public_pdf(token: str) -> dict[str, Any]:
    payload = _load("public_reports", token)
    try:
        data = base64.b64decode(str(payload.get("pdf_base64") or ""), validate=True)
    except (TypeError, ValueError):
        return {}
    return {**payload, "data": data} if data.startswith(b"%PDF-") else {}


def publish_durable_file(payload_bytes: bytes, *, filename: str, mime: str, report_id: str, created_at=None) -> str:
    allowed = {"application/json": ".json", "text/plain": ".txt", "application/zip": ".zip"}
    if mime not in allowed:
        raise ValueError("Filtypen kan ikke publiseres")
    data = bytes(payload_bytes)
    if not data or len(data) > 25 * 1024 * 1024:
        raise ValueError("Filen er tom eller overskrider 25 MB")
    token = secrets.token_urlsafe(32)
    now = _now()
    issued = report_time(created_at) or now
    if report_expired(issued, now=now):
        return ""
    name = Path(str(filename or f"nedlasting{allowed[mime]}")).name
    if not name.lower().endswith(allowed[mime]):
        name += allowed[mime]
    payload = {
        "token": token, "report_id": str(report_id or ""), "filename": name, "mime": mime,
        "created_at": issued.isoformat(timespec="seconds"),
        "expires_at": (issued + REPORT_LIFETIME).isoformat(timespec="seconds"),
        "sha256": hashlib.sha256(data).hexdigest(), "data_base64": base64.b64encode(data).decode("ascii"),
    }
    _publish(PUBLIC_FILES_INDEX_KEY, PUBLIC_FILES_INDEX_PATH, MAX_PUBLIC_FILES, payload)
    return token


def load_public_file(token: str) -> dict[str, Any]:
    payload = _load("public_files", token)
    try:
        data = base64.b64decode(str(payload.get("data_base64") or ""), validate=True)
    except (TypeError, ValueError):
        return {}
    if not data or hashlib.sha256(data).hexdigest() != payload.get("sha256"):
        return {}
    return {**payload, "data": data}


def cached_link_is_live(token: str, *, pdf: bool) -> bool:
    index_key, path = (INDEX_KEY, INDEX_PATH) if pdf else (PUBLIC_FILES_INDEX_KEY, PUBLIC_FILES_INDEX_PATH)
    storage = get_storage_service()
    rows = storage.read_json(index_key, []) if authoritative_postgres(storage) else read_json(index_key, path, [])
    now = _now()
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, Mapping) and row.get("token") == token:
            return _live(row, now)
    return bool(_load("public_reports" if pdf else "public_files", token))


def _retained_and_expired(index, prefix, now):
    rows = [row for row in index if isinstance(row, Mapping) and _valid_token(row.get("token"))] if isinstance(index, list) else []
    live = [row for row in rows if _live(row, now)]
    live_tokens = {row["token"] for row in live}
    return live, [f'{prefix}/{row["token"]}.json' for row in rows if row["token"] not in live_tokens]


def _prune_delivery(storage, index_key, now):
    prefix = index_key.rsplit("/", 1)[0]
    if not authoritative_postgres(storage):
        retained, expired = _retained_and_expired(storage.read_json(index_key, []), prefix, now)
        deleted = 0
        for key in expired:
            if storage.read_json(key, None) is not None:
                storage.delete_json(key)
                deleted += 1
        storage.write_json(index_key, retained)
        return {"deleted_payloads": deleted, "retained_links": len(retained)}

    # The publisher takes this same lock, so its payload and index cannot be
    # interleaved with deletion. Older unindexed payloads are eligible by age.
    with closing(storage._conn()) as conn, conn, conn.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL statement_timeout = '10s'")
        storage._lock_shared_keys(cursor, {index_key})
        cursor.execute("SELECT payload FROM app_kv_store WHERE name=%s FOR UPDATE", (index_key,))
        row = cursor.fetchone()
        retained, expired = _retained_and_expired(json.loads(row[0]) if row else [], prefix, now)
        live = [f'{prefix}/{item["token"]}.json' for item in retained]
        cursor.execute("""
            WITH victims AS (
                SELECT name FROM app_kv_store
                WHERE name >= %s AND name < %s AND name ~ %s
                  AND (name=ANY(%s) OR (name<>ALL(%s) AND updated_at::timestamptz <= %s))
                ORDER BY name LIMIT %s FOR UPDATE SKIP LOCKED
            )
            DELETE FROM app_kv_store AS stored USING victims WHERE stored.name=victims.name
            RETURNING stored.name, pg_column_size(stored.payload)
        """, (prefix + "/", prefix + "0", f'^{prefix}/{TOKEN_PATTERN}[.]json$', expired, live,
              now - REPORT_LIFETIME, DELETE_BATCH))
        deleted = cursor.fetchall()
        deleted_names = {name for name, _ in deleted}
        # Keep expired index metadata until the matching row has been deleted
        # or shown absent, so a locked/batched row is retried next time.
        pending = set(expired) - deleted_names
        if pending:
            cursor.execute("SELECT name FROM app_kv_store WHERE name=ANY(%s)", (list(pending),))
            remaining = {name for name, in cursor.fetchall()}
            retained += [item for item in json.loads(row[0])
                         if isinstance(item, Mapping) and f'{prefix}/{item.get("token")}.json' in remaining]
        if row:
            storage._write_shared_rows(cursor, {index_key: retained})
        return {"deleted_payloads": len(deleted), "deleted_value_bytes": sum(size for _, size in deleted),
                "retained_links": len(live), "batch_limit_reached": len(deleted) == DELETE_BATCH}


def prune_expired_public_files(*, now: datetime | None = None, storage=None) -> dict[str, int]:
    return _prune_delivery(storage or get_storage_service(), PUBLIC_FILES_INDEX_KEY, now or _now())


def prune_expired_public_reports(*, now: datetime | None = None, storage=None) -> dict[str, int]:
    return _prune_delivery(storage or get_storage_service(), INDEX_KEY, now or _now())
