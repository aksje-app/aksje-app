"""One-time evacuation of the 47 universe frames verified off Render."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from learning_runtime import INDEX, PREFIX
from learning_experiments import checksum
from services.storage_service import get_storage_service

ENABLED = "UNIVERSE_COLD_ARCHIVE_20261130_ENABLED"
RECEIPT = "maintenance/universe_cold_archive_20261130.json"
CUTOFF = datetime(2026, 11, 15, tzinfo=timezone.utc)
ARCHIVE_SHA256 = "d7c5061dfaa6c2b9ff1a40931de50470b0e6de6e0315be16680db69daa0eaa66"
MANIFEST_SHA256 = "d0ce6e5a4d5f4611a6bf3c32277df8946ef97795704e649046feaaab6bc7f525"
HASH_PATTERN = re.compile(r"[a-f0-9]{64}")
KEY_PATTERN = re.compile(re.escape(PREFIX) + r"[a-f0-9]{64}\.json")


def apply_archive(storage, records, *, expected_db):
    if not storage.using_postgres() or storage.allow_local_fallback:
        raise ValueError("Authoritative PostgreSQL is required")
    by_key = {r["key"]: r for r in records}
    if not 0 < len(records) <= 47 or len(by_key) != len(records) or any(
        not KEY_PATTERN.fullmatch(r["key"]) or not HASH_PATTERN.fullmatch(r["sha256"])
        or not HASH_PATTERN.fullmatch(r["raw_sha256"]) or type(r["bytes"]) is not int
        or not 0 < r["bytes"] <= 12 * 1024**2 or datetime.fromisoformat(r["at"]) >= CUTOFF
        for r in records
    ):
        raise ValueError("Invalid universe archive selector")
    keys = sorted(by_key)
    identity = checksum(records)
    conn = storage._conn()
    try:
        with conn, conn.cursor() as cur:
            cur.execute("SELECT current_database()")
            if cur.fetchone()[0] != expected_db:
                raise ValueError("Unexpected PostgreSQL database")
            cur.execute("SET LOCAL lock_timeout = '3s'")
            cur.execute("SET LOCAL statement_timeout = '45s'")
            storage._lock_shared_keys(cur, [INDEX, RECEIPT, *keys])

            cur.execute("SELECT payload FROM app_kv_store WHERE name=%s FOR UPDATE", (RECEIPT,))
            existing = cur.fetchone()
            if existing:
                receipt = json.loads(existing[0])
                if receipt.get("manifest_sha256") != identity:
                    raise ValueError("Different universe archive already applied")
                return receipt

            cur.execute("SELECT payload FROM app_kv_store WHERE name=%s FOR UPDATE", (INDEX,))
            row = cur.fetchone()
            if not row:
                raise ValueError("Universe archive index missing")
            index = json.loads(row[0])
            selected = [r for r in index["records"] if r["key"] in by_key]
            if len(selected) != len(keys) or len({r["key"] for r in selected}) != len(keys):
                raise ValueError("Universe archive index membership changed")
            if any(r["status"] != "READY" or r["engine"] != "AUTONOMY_UNIVERSE" or
                   any(r[field] != by_key[r["key"]][field] for field in ("sha256", "at", "bytes"))
                   for r in selected):
                raise ValueError("Universe archive index evidence changed")

            cur.execute("""SELECT name, octet_length(payload),
                               encode(sha256(convert_to(payload,'UTF8')),'hex')
                           FROM app_kv_store WHERE name=ANY(%s) ORDER BY name FOR UPDATE""", (keys,))
            found = cur.fetchall()
            if len(found) != len(keys) or any((size, digest) !=
                    (by_key[key]["bytes"], by_key[key]["raw_sha256"]) for key, size, digest in found):
                raise ValueError("Universe archive payload changed")

            released = sum(r["bytes"] for r in selected)
            kept = [r for r in index["records"] if r["key"] not in by_key]
            if index["bytes"] != released + sum(r["bytes"] for r in kept):
                raise ValueError("Universe archive index byte accounting changed")
            index.update(records=kept, bytes=index["bytes"] - released)
            receipt = {"status": "COMPLETED", "removed": len(keys), "released_bytes": released,
                       "manifest_sha256": identity, "external_archive_sha256": ARCHIVE_SHA256,
                       "completed_at": datetime.now(timezone.utc).isoformat()}
            cur.execute("DELETE FROM app_kv_store WHERE name=ANY(%s)", (keys,))
            if cur.rowcount != len(keys):
                raise ValueError("Unexpected universe archive deletion count")
            storage._write_shared_rows(cur, {INDEX: index, RECEIPT: receipt})
            return receipt
    finally:
        conn.close()


def run_scheduled():
    if os.getenv(ENABLED) != "true":
        return {"status": "DISABLED"}
    path = Path(__file__).with_name("universe_cold_archive_20261130.json")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("Universe archive manifest checksum mismatch")
    records = json.loads(raw)
    if len(records) != 47 or sum(r["bytes"] for r in records) != 81_764_751:
        raise ValueError("Unexpected verified universe archive")
    return apply_archive(get_storage_service(), records, expected_db="aksje_paper_db")
