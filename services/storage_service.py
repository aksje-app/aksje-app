"""Central persistence adapter for AI Aksje Analyzer.

v19.2.0 contract
----------------
* PostgreSQL is the authoritative production backend.
* Local JSON/JSONL is an explicit development, test or emergency fallback.
* A failed database write may never silently create a second production truth
  when local fallback is disabled.
* Local document replacement is atomic and event streams are path-locked.

The public read_json/write_json/append_jsonl/read_jsonl API remains compatible
with earlier releases while repositories provide the preferred application API.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from storage_architecture import get_runtime_paths
from utils import _now_iso
from services.restart_payload_codec import RestartPayloadError,decode_document
from services import compact_history_codec, storage_references

try:
    import psycopg2  # type: ignore
except Exception:  # pragma: no cover - optional runtime dependency
    psycopg2 = None  # type: ignore

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
STORAGE_SCHEMA_VERSION = "2.0"
_VALID_MODES = {"auto", "postgres", "local"}
_LOCAL_LOCKS: dict[str, threading.RLock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()
# A diagnostic log threshold must never disable the safe database transport.
_RESTART_COPY_MIN_BYTES = 1024**2


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return bool(default)
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _safe_name(name: str) -> str:
    """Keep keys portable for Postgres rows and local fallback files."""
    clean = str(name or "").strip().replace("\\", "/").lstrip("/")
    parts: list[str] = []
    for part in clean.split("/"):
        if not part or part in {".", ".."}:
            continue
        safe = "".join(ch for ch in part if ch.isalnum() or ch in ".-_ ")[:128]
        if safe:
            parts.append(safe)
    return "/".join(parts) or "default.json"


def _path_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _LOCAL_LOCKS_GUARD:
        return _LOCAL_LOCKS.setdefault(key, threading.RLock())


class StorageUnavailableError(RuntimeError):
    """Raised when persistent storage is required but unavailable."""


class OversizedJsonReadError(RuntimeError):
    """Raised before a scheduler process deserializes a known legacy monolith."""


_LEGACY_MONOLITH_KEYS = {
    "repositories/activation_analyses.json",
    "repositories/market_snapshots.json",
    "repositories/strategy_decisions.json",
    "repositories/strategy_runs.json",
    "repositories/strategy_orders.json",
    "repositories/strategy_fills.json",
    "repositories/strategy_account_snapshots.json",
}


def _rss_mb() -> float | None:
    try:
        for line in open("/proc/self/status", "r", encoding="utf-8"):
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        return None
    return None


def _scheduler_memory_safe_mode() -> bool:
    return str(os.getenv("AI_RUNTIME_ROLE", "")).strip().lower() == "scheduler"


def _large_json_threshold_bytes() -> int:
    raw = os.getenv("SCHEDULER_LARGE_JSON_WARN_MB", "20") or "20"
    try:
        mb = max(1.0, float(raw))
    except Exception:
        mb = 20.0
    return int(mb * 1024 * 1024)


def _restart_bundle(name: str) -> bool:
    return name.startswith('simulation_restarts/') and name.endswith('/bundle.json')


def _load_json_document(name,raw, *, storage=None, connection=None, read_only_snapshot=False):
    try:value=json.loads(raw)
    except (ValueError,UnicodeError) as exc:
        if _restart_bundle(name):raise RestartPayloadError('Invalid restart JSON document') from exc
        raise
    if _restart_bundle(name):
        if isinstance(value,dict) and value.get('__restart_storage__')=='ARCHIVED_EVENT_PAYLOADS_V2':
            from services.restart_payload_archive import make_loader
            loader = (make_loader(storage, connection=connection, lock_rows=False) if read_only_snapshot
                      else make_loader(storage, connection=connection))
            return decode_document(value, payload_loader=loader)
        return decode_document(value)
    if compact_history_codec.can_decode(name):
        unpacked = compact_history_codec.decode(value)
        if unpacked is not None:
            value = json.loads(unpacked)
    if storage_references.can_contain_references(name) and storage_references.has_references(value):
        return storage_references.resolve_references(
            value, lambda keys: storage._load_reference_targets(keys, connection=connection)
        )
    return value


def _rollback_preserving_error(conn):
    try:conn.rollback()
    except Exception:
        logging.warning('Rollback failed; preserving the original database operation error',exc_info=True)


@dataclass(frozen=True)
class StorageHealth:
    backend: str
    persistent: bool
    database_url_configured: bool
    psycopg2_available: bool
    local_base_dir: str
    ok: bool
    message: str
    checked_at: str
    mode: str = "auto"
    local_fallback_allowed: bool = True
    schema_version: str = STORAGE_SCHEMA_VERSION

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class StorageService:
    """Document and event storage with explicit Postgres-first policy.

    Return values preserve the legacy contract:
    * write_json/append_jsonl/replace_jsonl return True when Postgres was used.
    * return False when an explicitly allowed local fallback was used.
    """

    def __init__(
        self,
        base_dir: str | Path | None = None,
        database_url: Optional[str] = None,
        *,
        mode: str | None = None,
        allow_local_fallback: bool | None = None,
        initialize_schema: bool = True,
    ):
        self.base_dir = Path(base_dir) if base_dir is not None else get_runtime_paths().services
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.database_url = (database_url if database_url is not None else DATABASE_URL).strip()
        selected_mode = str(mode or os.getenv("STORAGE_MODE", "auto")).strip().lower()
        self.mode = selected_mode if selected_mode in _VALID_MODES else "auto"
        default_fallback = self.mode != "postgres"
        self.allow_local_fallback = (
            _env_bool("ALLOW_LOCAL_STORAGE_FALLBACK", default_fallback)
            if allow_local_fallback is None else bool(allow_local_fallback)
        )
        self._db_initialized = not initialize_schema

    def using_postgres(self) -> bool:
        return self.mode != "local" and bool(self.database_url) and psycopg2 is not None

    def backend(self) -> str:
        if self.using_postgres():
            return "postgres"
        return "local_json_fallback" if self.allow_local_fallback or self.mode == "local" else "unavailable"

    def is_persistent(self) -> bool:
        return self.using_postgres()

    def _local_allowed(self) -> bool:
        return self.mode == "local" or self.allow_local_fallback

    def _require_local_allowed(self, operation: str) -> None:
        if not self._local_allowed():
            raise StorageUnavailableError(
                f"{operation}: PostgreSQL er ikke tilgjengelig og lokal fallback er deaktivert. "
                "Sett DATABASE_URL eller bruk STORAGE_MODE=local kun for utvikling/test."
            )

    def _conn(self):
        if not self.using_postgres():
            raise StorageUnavailableError("Postgres storage er ikke konfigurert eller psycopg2 mangler")
        timeout = max(2, min(30, int(os.getenv("DATABASE_CONNECT_TIMEOUT_SECONDS", "8") or 8)))
        return psycopg2.connect(self.database_url, connect_timeout=timeout)  # type: ignore[union-attr]

    def _load_reference_targets(self, keys, *, connection=None):
        def decode(key, raw):
            value = json.loads(raw)
            if compact_history_codec.can_decode(key):
                unpacked = compact_history_codec.decode(value)
                if unpacked is not None:
                    value = json.loads(unpacked)
            return value
        if connection is not None:
            with connection.cursor() as cur:
                cur.execute("SELECT name,payload FROM app_kv_store WHERE name=ANY(%s)", (keys,))
                return {key: decode(key, raw) for key, raw in cur}
        if not self.using_postgres():
            values = {}
            for key in keys:
                path = self.base_dir / key
                if path.is_file():
                    values[key] = decode(key, path.read_text(encoding="utf-8"))
            return values
        conn = self._conn()
        try:
            conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
            return self._load_reference_targets(keys, connection=conn)
        finally:
            conn.close()

    def retired_report_run_keys(self, keys):
        if not keys or not storage_references.authoritative_postgres(self):
            return set()
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                markers = {storage_references.retired_report_run_key(key): key for key in keys}
                cur.execute("SELECT name FROM app_kv_store WHERE name=ANY(%s)", (list(markers),))
                return {markers[row[0]] for row in cur.fetchall()}
        finally:
            conn.close()

    def write_json_immutable(self, name: str, data: Any, *, attempts: int = 3) -> Any:
        """Atomically create one immutable document or return its stored value.

        This removes the vulnerable read-then-write gap used by canonical
        report results. PostgreSQL is retried only for transient availability;
        a caller still validates content identity and fails on a real conflict.
        """
        name = _safe_name(name)
        payload = data if _restart_bundle(name) and self.using_postgres() and not isinstance(data,str) else json.dumps(data, ensure_ascii=_restart_bundle(name), default=str)
        attempts = max(1, min(5, int(attempts or 1)))
        if self.using_postgres():
            if not self.allow_local_fallback and isinstance(payload, str):
                payload = compact_history_codec.encode_write(name, payload)
            last_error: Exception | None = None
            for attempt in range(1, attempts + 1):
                try:
                    self.init_db(); conn = self._conn()
                    try:
                        has_shared_reader = storage_references.can_contain_references(name)
                        cur = conn.cursor()
                        from services import canonical_report_storage
                        if canonical_report_storage.is_result_name(name):
                            self._lock_shared_keys(cur, {name})
                            if canonical_report_storage.enabled(self):
                                value = canonical_report_storage.write_immutable_result(self, conn, cur, name, data)
                                conn.commit()
                                return value
                        if name.startswith(storage_references.REPORT_RUN_PREFIXES):
                            self._lock_shared_keys(cur, {name})
                            cur.execute("SELECT 1 FROM app_kv_store WHERE name=%s",
                                        (storage_references.retired_report_run_key(name),))
                            if cur.fetchone():
                                return None
                        if _restart_bundle(name):
                            from services.large_json_write import write_restart_payload
                            write_restart_payload(cur,name,payload,immutable=True)
                        else:
                            cur.execute(
                                """INSERT INTO app_kv_store (name, payload, updated_at)
                                   VALUES (%s, %s, NOW()::TEXT)
                                   ON CONFLICT (name) DO NOTHING""",
                                (name, payload),
                            )
                        cur.execute("SELECT payload FROM app_kv_store WHERE name=%s FOR SHARE", (name,))
                        row = cur.fetchone()
                        if not row:
                            raise StorageUnavailableError(f"immutable_json({name}) mangler etter transaksjon")
                        if has_shared_reader:
                            value = _load_json_document(name, row[0], storage=self, connection=conn)
                        conn.commit()
                        return value if has_shared_reader else _load_json_document(name, row[0], storage=self)
                    except Exception:
                        _rollback_preserving_error(conn)
                        raise
                    finally:
                        conn.close()
                except RestartPayloadError as exc:
                    raise StorageUnavailableError(f'immutable_json({name}) invalid restart storage encoding') from exc
                except storage_references.StorageReferenceError:
                    raise
                except Exception as exc:
                    last_error = exc
                    logging.warning("Postgres immutable_json forsøk %s/%s feilet for %s: %s", attempt, attempts, name, exc)
                    if attempt < attempts:
                        time.sleep(0.25 * (2 ** (attempt - 1)))
            if not self._local_allowed():
                raise StorageUnavailableError(f"immutable_json({name}) feilet etter {attempts} forsøk") from last_error
        self._require_local_allowed("immutable_json")
        path = self.base_dir / name
        with _path_lock(path):
            if path.exists():
                return _load_json_document(name,path.read_text(encoding="utf-8"),storage=self)
            raw = json.dumps(data, ensure_ascii=False, indent=2, default=str)
            self._atomic_write_text(path, raw)
            if storage_references.can_contain_references(name) and storage_references.has_references(data):
                return _load_json_document(name, raw, storage=self)
            return data

    def init_db(self) -> bool:
        if not self.using_postgres():
            return False
        if self._db_initialized:
            return True
        conn = self._conn()
        try:
            cur = conn.cursor()
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS app_kv_store (
                    name TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT NOW()::TEXT
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS app_jsonl_store (
                    id BIGSERIAL PRIMARY KEY,
                    name TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT NOW()::TEXT
                );
                """
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_app_jsonl_store_name_id ON app_jsonl_store(name, id DESC);")
            conn.commit()
            self._db_initialized = True
            return True
        finally:
            conn.close()

    def health(self) -> StorageHealth:
        configured = bool(self.database_url)
        if self.mode == "local":
            return StorageHealth(
                backend="local_json_fallback", persistent=False,
                database_url_configured=configured, psycopg2_available=psycopg2 is not None,
                local_base_dir=str(self.base_dir), ok=True,
                message="Lokal lagringsmodus er eksplisitt aktivert for utvikling/test.",
                checked_at=_now_iso(), mode=self.mode,
                local_fallback_allowed=True,
            )
        if not self.using_postgres():
            allowed = self._local_allowed()
            reason = "DATABASE_URL mangler" if not configured else "psycopg2 mangler"
            return StorageHealth(
                backend="local_json_fallback" if allowed else "unavailable",
                persistent=False, database_url_configured=configured,
                psycopg2_available=psycopg2 is not None,
                local_base_dir=str(self.base_dir), ok=allowed,
                message=(
                    f"{reason}; lokal fallback er aktiv. Kun egnet for utvikling/test."
                    if allowed else
                    f"{reason}; permanent lagring er påkrevd og lokal fallback er deaktivert."
                ),
                checked_at=_now_iso(), mode=self.mode,
                local_fallback_allowed=allowed,
            )
        try:
            self.init_db()
            conn = self._conn()
            try:
                cur = conn.cursor(); cur.execute("SELECT 1"); cur.fetchone()
            finally:
                conn.close()
            return StorageHealth(
                backend="postgres", persistent=True, database_url_configured=True,
                psycopg2_available=True, local_base_dir=str(self.base_dir), ok=True,
                message="PostgreSQL er aktiv som autoritativ permanent lagring.",
                checked_at=_now_iso(), mode=self.mode,
                local_fallback_allowed=self._local_allowed(),
            )
        except Exception as exc:  # pragma: no cover - external DB
            allowed = self._local_allowed()
            return StorageHealth(
                backend="local_json_fallback" if allowed else "unavailable",
                persistent=False, database_url_configured=True,
                psycopg2_available=psycopg2 is not None,
                local_base_dir=str(self.base_dir), ok=allowed,
                message=(
                    f"PostgreSQL feilet; lokal fallback er tillatt: {exc}"
                    if allowed else f"PostgreSQL feilet og fallback er deaktivert: {exc}"
                ),
                checked_at=_now_iso(), mode=self.mode,
                local_fallback_allowed=allowed,
            )

    def status_dict(self) -> Dict[str, Any]:
        return self.health().to_dict()

    def _atomic_write_text(self, path: Path, content: str) -> None:
        with _path_lock(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
            temp = Path(raw)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(content); handle.flush(); os.fsync(handle.fileno())
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)

    def json_fingerprint(self, name: str) -> str | None:
        """Fingerprint a stored JSON document without returning its payload.

        PostgreSQL computes MD5 server-side, avoiding another 90+ MB JSON
        transfer and Python object tree. Local mode hashes the file bytes.
        This is a change-detection token, not an authentication signature.
        """
        import hashlib
        name = _safe_name(name)
        if self.using_postgres():
            self.init_db()
            conn = self._conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT md5(payload) FROM app_kv_store WHERE name=%s", (name,))
                    row = cur.fetchone()
                    return str(row[0]) if row and row[0] is not None else None
            finally:
                conn.close()
        self._require_local_allowed("json_fingerprint")
        path = self.base_dir / name
        if not path.exists():
            return None
        digest = hashlib.md5()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def json_row_versions(self, names: Iterable[str]) -> dict[str, tuple[str, str]]:
        """Fresh MVCC identities, without detoasting or parsing JSON payloads.

        Used only to invalidate run-scoped read models. Transactional writes
        must still lock/read/validate the authoritative document themselves.
        """
        if not self.using_postgres():
            raise StorageUnavailableError('Row versions require PostgreSQL')
        self.init_db()
        conn = self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute('SELECT name, xmin::text, ctid::text FROM app_kv_store WHERE name = ANY(%s)',
                            ([_safe_name(name) for name in names],))
                return {row[0]: (row[1], row[2]) for row in cur.fetchall()}
        finally:
            conn.close()

    @contextmanager
    def restart_bundle_snapshot(self, name):
        """Read a journal and its archived events in one consistent read-only transaction."""
        name = _safe_name(name)
        if not _restart_bundle(name):
            raise ValueError('A restart bundle key is required')
        if not self.using_postgres():
            yield self.read_json(name, None)
            return
        self.init_db()
        conn = self._conn()
        try:
            conn.set_session(isolation_level='REPEATABLE READ', readonly=True)
            with conn.cursor() as cur:
                cur.execute('SELECT payload, octet_length(payload) FROM app_kv_store WHERE name=%s', (name,))
                row = cur.fetchone()
            if not row:
                yield None
                return
            from services.restart_io_metrics import record
            record(name, 'read', row[1])
            bundle = _load_json_document(name, row[0], storage=self, connection=conn, read_only_snapshot=True)
            del row
            yield bundle
        finally:
            conn.close()

    def read_json(self, name: str, default: Any = None) -> Any:
        # Retrying a read cannot replay a trade or an uncertain write/commit.
        # Stay in the current report invocation through short PG recovery.
        for attempt in range(5):
            try:
                return self._read_json_once(name, default)
            except StorageUnavailableError as exc:
                cause = exc.__cause__
                transient = psycopg2 is not None and isinstance(cause, psycopg2.OperationalError)
                code = getattr(cause, 'pgcode', None)
                if not transient or (code and not (code.startswith('08') or code in {'57P01','57P02','57P03'})) or attempt == 4:
                    raise
                logging.warning('Postgres read recovery key=%s attempt=%s/5 delay_seconds=%s', name, attempt + 1, 2 ** attempt)
                time.sleep(2 ** attempt)

    def _read_json_once(self, name: str, default: Any = None) -> Any:
        name = _safe_name(name)
        if self.using_postgres():
            try:
                self.init_db(); conn = self._conn()
                has_shared_reader = storage_references.can_contain_references(name)
                try:
                    if has_shared_reader:
                        conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
                    with conn.cursor() as cur:
                        cur.execute("SELECT octet_length(payload) FROM app_kv_store WHERE name=%s", (name,))
                        size_row = cur.fetchone()
                        payload_bytes = int(size_row[0]) if size_row and size_row[0] is not None else 0
                        if payload_bytes >= _large_json_threshold_bytes():
                            logging.warning(
                                "LARGE_JSON_READ key=%s payload_mb=%.1f rss_mb=%s role=%s",
                                name, payload_bytes / (1024.0 * 1024.0), _rss_mb(), os.getenv("AI_RUNTIME_ROLE", ""),
                            )
                        if _scheduler_memory_safe_mode() and name in _LEGACY_MONOLITH_KEYS and payload_bytes >= _large_json_threshold_bytes():
                            raise OversizedJsonReadError(
                                f"Scheduler blocked legacy monolith read: {name} ({payload_bytes / (1024.0 * 1024.0):.1f} MB). Use bounded/indexed repository access."
                            )
                        cur.execute("SELECT payload FROM app_kv_store WHERE name=%s", (name,)); row = cur.fetchone()
                    # Both alias and target must use the same database snapshot.
                    if row and has_shared_reader:
                        value = _load_json_document(name, row[0], storage=self, connection=conn)
                finally:
                    conn.close()
                if not row:
                    value = default
                elif not has_shared_reader:
                    value = _load_json_document(name, row[0], storage=self)
                if row:
                    from services.restart_io_metrics import record
                    record(name, 'read', payload_bytes)
                if payload_bytes >= _large_json_threshold_bytes():
                    logging.warning(
                        "LARGE_JSON_READ_DONE key=%s payload_mb=%.1f rss_mb=%s",
                        name, payload_bytes / (1024.0 * 1024.0), _rss_mb(),
                    )
                return value
            except (OversizedJsonReadError, storage_references.StorageReferenceError):
                raise
            except RestartPayloadError as exc:
                raise StorageUnavailableError(f'read_json({name}) invalid restart storage encoding') from exc
            except Exception as exc:
                logging.warning("Postgres read_json feilet for %s: %s", name, exc)
                if not self._local_allowed():
                    raise StorageUnavailableError(f"read_json({name}) feilet") from exc
        self._require_local_allowed("read_json")
        path = self.base_dir / name
        if not path.exists():
            return default
        try:
            raw = path.read_text(encoding="utf-8")
            value = _load_json_document(name,raw,storage=self)
            from services.restart_io_metrics import record
            record(name, 'read', raw=raw)
            return value
        except (RestartPayloadError, storage_references.StorageReferenceError):
            raise
        except Exception as exc:
            logging.warning("Ugyldig lokal JSON %s: %s", path, exc)
            return default

    def _array_query_source(self, name, connection, cursor):
        """Keep legacy arrays server-side and resolve shared arrays in the same snapshot."""
        if name == "market_intelligence/report_archive.json" or name.startswith("investment_pipeline/proposals/"):
            connection.set_session(isolation_level="REPEATABLE READ", readonly=True)
            marker = f'{{"{storage_references.REFERENCE}":'
            cursor.execute(
                """SELECT payload FROM app_kv_store WHERE name=%s
                   AND CASE WHEN pg_column_size(payload)<1024 THEN left(payload,%s)=%s ELSE false END""",
                (name, len(marker), marker),
            )
            row = cursor.fetchone()
            if row:
                value = _load_json_document(name, row[0], storage=self, connection=connection)
                if not isinstance(value, list):
                    raise storage_references.StorageReferenceError(f"resolved JSON array expected for {name}")
                # Reuse PostgreSQL's comparison, null and ordering semantics
                # for a resolved projection and for a legacy array.
                return "(SELECT %s::jsonb AS payload) AS array_document", json.dumps(value, ensure_ascii=False)
        return "(SELECT payload::jsonb FROM app_kv_store WHERE name=%s) AS array_document", name

    def read_json_array_slice(self, name: str, limit: int = 500) -> list[dict[str, Any]]:
        """Read a bounded prefix of a legacy JSON array without transferring the whole payload."""
        name = _safe_name(name); limit = max(0, min(int(limit), 5000))
        if limit <= 0: return []
        if self.using_postgres():
            try:
                self.init_db(); conn = self._conn()
                try:
                    cur = conn.cursor()
                    source, parameter = self._array_query_source(name, conn, cur)
                    cur.execute(f"""SELECT elem::text FROM {source},
                                      LATERAL jsonb_array_elements(payload) WITH ORDINALITY AS x(elem, ord)
                                      ORDER BY ord LIMIT %s""", (parameter, limit))
                    rows = cur.fetchall()
                finally:
                    conn.close()
                out=[]
                for row in rows:
                    val=json.loads(row[0])
                    if isinstance(val, dict): out.append(val)
                return out
            except storage_references.StorageReferenceError:
                raise
            except Exception as exc:
                logging.warning("Postgres bounded JSON read feilet for %s: %s", name, exc)
                if not self._local_allowed(): raise StorageUnavailableError(f"read_json_array_slice({name}) feilet") from exc
        self._require_local_allowed("read_json_array_slice")
        value=self.read_json(name, [])
        return [dict(x) for x in value[:limit] if isinstance(x, dict)] if isinstance(value, list) else []

    def read_json_array_item(self, name: str, id_field: str, record_id: Any, default: Any = None) -> Any:
        """Find one row in a legacy JSON array server-side to avoid multi-hundred-MB Python allocations."""
        name = _safe_name(name); wanted=str(record_id)
        if self.using_postgres():
            try:
                self.init_db(); conn=self._conn()
                try:
                    cur=conn.cursor()
                    source, parameter = self._array_query_source(name, conn, cur)
                    cur.execute(f"""SELECT elem::text FROM {source},
                                      LATERAL jsonb_array_elements(payload) AS x(elem)
                                      WHERE elem ->> %s = %s LIMIT 1""", (parameter, str(id_field), wanted))
                    row=cur.fetchone()
                finally:
                    conn.close()
                return default if not row else json.loads(row[0])
            except storage_references.StorageReferenceError:
                raise
            except Exception as exc:
                logging.warning("Postgres bounded JSON item read feilet for %s: %s", name, exc)
                if not self._local_allowed(): raise StorageUnavailableError(f"read_json_array_item({name}) feilet") from exc
        self._require_local_allowed("read_json_array_item")
        path = self.base_dir / name
        if path.exists():
            return next((dict(x) for x in self._iter_local_json_array(path)
                         if isinstance(x, dict) and str(x.get(id_field) or "") == wanted), default)
        return default

    def read_json_array_page(
        self, name: str, *, limit: int = 100, offset: int = 0,
        order_field: str = "created_at", id_field: str = "analysis_id",
        exclude_ids: Iterable[str] = (),
    ) -> list[dict[str, Any]]:
        """Return one ordered legacy page; PostgreSQL keeps the monolith server-side."""
        name = _safe_name(name)
        limit = max(0, min(int(limit), 500))
        offset = max(0, int(offset))
        excluded = [str(value) for value in exclude_ids]
        if not limit:
            return []
        if self.using_postgres():
            try:
                self.init_db()
                conn = self._conn()
                try:
                    cur = conn.cursor()
                    source, parameter = self._array_query_source(name, conn, cur)
                    # Field names and excluded IDs are bound values, never SQL fragments.
                    cur.execute(f"""SELECT elem::text FROM {source},
                        LATERAL jsonb_array_elements(payload)
                        WITH ORDINALITY AS x(elem, ord)
                        WHERE jsonb_typeof(elem)='object'
                        AND NOT (COALESCE(elem ->> %s, '') = ANY(%s::text[]))
                        ORDER BY COALESCE(elem ->> %s, '') DESC, ord
                        LIMIT %s OFFSET %s""",
                        (parameter, id_field, excluded, order_field, limit, offset))
                    rows = cur.fetchall()
                finally:
                    conn.close()
                return [json.loads(row[0]) for row in rows]
            except storage_references.StorageReferenceError:
                raise
            except Exception as exc:
                logging.warning("Postgres JSON page read feilet for %s: %s", name, exc)
                if not self._local_allowed():
                    raise StorageUnavailableError(f"read_json_array_page({name}) feilet") from exc
        self._require_local_allowed("read_json_array_page")
        path = self.base_dir / name
        if not path.exists():
            return []
        # Development fallback also avoids decoding the entire collection.
        # Sort compact metadata, then read only the selected full records.
        excluded_set = set(excluded)
        entries = [(str(row.get(order_field) or ""), ordinal)
                   for ordinal, row in enumerate(self._iter_local_json_array(path))
                   if isinstance(row, dict) and str(row.get(id_field) or "") not in excluded_set]
        entries.sort(key=lambda entry: entry[0], reverse=True)
        ordinals = [entry[1] for entry in entries[offset:offset + limit]]
        selected = set(ordinals)
        rows = {ordinal: row for ordinal, row in enumerate(self._iter_local_json_array(path))
                if ordinal in selected}
        return [rows[ordinal] for ordinal in ordinals]

    @staticmethod
    def _iter_local_json_array(path: Path, *, strict: bool = False):
        """Decode at most one array element plus a 64 KiB input buffer at a time."""
        decoder = json.JSONDecoder()
        with path.open(encoding="utf-8") as handle:
            buffer = ""
            eof = False
            def fill():
                nonlocal buffer, eof
                chunk = handle.read(65536)
                buffer += chunk
                eof = not chunk
            fill()
            buffer = buffer.lstrip()
            while not buffer and not eof:
                fill()
                buffer = buffer.lstrip()
            if not buffer.startswith("["):
                raise ValueError(f"Expected JSON array: {path}")
            buffer = buffer[1:]
            first = True
            while True:
                buffer = buffer.lstrip()
                while not buffer and not eof:
                    fill()
                    buffer = buffer.lstrip()
                if buffer.startswith("]"):
                    if strict:
                        if buffer[1:].strip():
                            raise ValueError(f"Trailing data after JSON array: {path}")
                        while not eof:
                            buffer = ""
                            fill()
                            if buffer.strip():
                                raise ValueError(f"Trailing data after JSON array: {path}")
                    return
                if not first:
                    if not buffer.startswith(","):
                        raise ValueError(f"Invalid JSON array separator: {path}")
                    buffer = buffer[1:].lstrip()
                while True:
                    try:
                        buffer = buffer.lstrip()
                        value, end = decoder.raw_decode(buffer)
                        # A primitive number might end at the current chunk boundary.
                        if end == len(buffer) and not eof:
                            fill()
                            continue
                        break
                    except json.JSONDecodeError:
                        if eof:
                            raise
                        fill()
                buffer = buffer[end:]
                first = False
                yield value

    def write_json(self, name: str, data: Any) -> bool:
        name = _safe_name(name)
        payload = data if _restart_bundle(name) and self.using_postgres() and not isinstance(data,str) else json.dumps(data, ensure_ascii=_restart_bundle(name), default=str)
        if self.using_postgres():
            try:
                dependent_aliases = storage_references.dependent_aliases(name)
                if dependent_aliases and storage_references.authoritative_postgres(self):
                    return self.write_json_aliases(name, data, aliases={}, preserve_aliases=dependent_aliases)
                self.init_db(); conn = self._conn()
                try:
                    cur = conn.cursor()
                    if _restart_bundle(name):
                        from services.large_json_write import write_restart_payload
                        write_restart_payload(cur, name, payload, skip_unchanged=True)
                    else:
                        cur.execute(
                            """INSERT INTO app_kv_store (name, payload, updated_at)
                               VALUES (%s, %s, NOW()::TEXT)
                               ON CONFLICT (name) DO UPDATE SET payload=EXCLUDED.payload, updated_at=EXCLUDED.updated_at
                               WHERE app_kv_store.payload IS DISTINCT FROM EXCLUDED.payload""",
                            (name, payload),
                        )
                    conn.commit()
                finally:
                    conn.close()
                return True
            except RestartPayloadError as exc:
                raise StorageUnavailableError(f'write_json({name}) invalid restart storage encoding') from exc
            except Exception as exc:
                logging.warning("Postgres write_json feilet for %s: %s", name, exc)
                if not self._local_allowed():
                    raise StorageUnavailableError(f"write_json({name}) feilet") from exc
        self._require_local_allowed("write_json")
        self._atomic_write_text(self.base_dir / name, json.dumps(data, ensure_ascii=False, indent=2, default=str))
        return False

    @staticmethod
    def _write_shared_rows(cursor, documents, *, immutable=False):
        from psycopg2.extras import execute_values

        if documents:
            on_conflict = "DO NOTHING" if immutable else (
                "DO UPDATE SET payload=EXCLUDED.payload, updated_at=EXCLUDED.updated_at "
                "WHERE app_kv_store.payload IS DISTINCT FROM EXCLUDED.payload"
            )
            rows = [(key, json.dumps(documents[key], ensure_ascii=False, default=str)) for key in sorted(documents)]
            returning = " RETURNING name" if immutable else ""
            inserted = execute_values(
                cursor,
                "INSERT INTO app_kv_store (name, payload, updated_at) VALUES %s "
                f"ON CONFLICT (name) {on_conflict}{returning}",
                rows,
                template="(%s, %s, NOW()::TEXT)",
                page_size=100,
                fetch=immutable,
            )
            return {row[0] for row in inserted} if immutable else set()
        return set()

    @staticmethod
    def _lock_shared_keys(cursor, names):
        for key in sorted(names):
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (key,))

    @staticmethod
    def _locked_aliases(cursor, target, names):
        if not names:
            return
        marker = f'{{"{storage_references.REFERENCE}":'
        cursor.execute(
            """SELECT name,payload FROM app_kv_store
               WHERE name=ANY(%s) AND CASE WHEN pg_column_size(payload)<1024
                   THEN left(payload,%s)=%s ELSE false END
               ORDER BY name FOR UPDATE""",
            (sorted(names), len(marker), marker),
        )
        for key, raw in cursor.fetchall():
            info = storage_references.reference_info(json.loads(raw))
            if info is not None and info[0] == target:
                yield key, raw, info

    def write_json_aliases(self, name, data, *, aliases, preserve_aliases=()):
        """Publish a document and its projections together, preserving earlier unpaired projections."""
        names = set(aliases).union(preserve_aliases, storage_references.dependent_aliases(name))
        if name in names or not all(storage_references.can_contain_references(key) for key in names):
            raise storage_references.StorageReferenceError("invalid alias document key")
        values = {alias: storage_references.reference(name, data if field is None else data[field], field)
                  for alias, field in aliases.items()}
        self._require_shared_document_keys({name, *names})
        self.init_db()
        conn = self._conn()
        try:
            with conn, conn.cursor() as cursor:
                self._lock_shared_keys(cursor, {name, *names})
                if name.startswith(storage_references.REPORT_RUN_PREFIXES):
                    cursor.execute("SELECT 1 FROM app_kv_store WHERE name=%s",
                                   (storage_references.retired_report_run_key(name),))
                    if cursor.fetchone():
                        return True
                for key, raw, (_, expected, field) in self._locked_aliases(cursor, name, names.difference(aliases)):
                    if field is not None and (not isinstance(data, dict) or field not in data):
                        values[key] = _load_json_document(key, raw, storage=self, connection=conn)
                    elif storage_references.content_hash(data if field is None else data[field]) != expected:
                        values[key] = _load_json_document(key, raw, storage=self, connection=conn)
                from services.canonical_report_storage import encode_delivery
                stored = encode_delivery(self, conn, cursor, name, data)
                self._write_shared_rows(cursor, {name: stored, **values})
            return True
        finally:
            conn.close()

    def _require_shared_document_keys(self, keys):
        if not storage_references.authoritative_postgres(self):
            raise StorageUnavailableError("Shared document writes require authoritative PostgreSQL")
        if any(key != _safe_name(key) or _restart_bundle(key) for key in keys):
            raise storage_references.StorageReferenceError("invalid shared document key")

    def write_json_documents(self, documents, *, immutable=None, mutate=None):
        """Write full documents, immutable versions and index mutations in one transaction."""
        immutable = immutable or {}
        mutate = mutate or {}
        names = documents.keys() | immutable.keys() | mutate.keys()
        if len(names) != len(documents) + len(immutable) + len(mutate):
            raise storage_references.StorageReferenceError("overlapping document writes")
        self._require_shared_document_keys(names)
        self.init_db()
        conn = self._conn()
        try:
            with conn, conn.cursor() as cursor:
                self._lock_shared_keys(cursor, mutate)
                inserted = self._write_shared_rows(cursor, immutable, immutable=True)
                conflicts = immutable.keys() - inserted
                if conflicts:
                    # Existing content-addressed rows must agree with the new bytes.
                    cursor.execute(
                        "SELECT name,payload FROM app_kv_store WHERE name=ANY(%s) ORDER BY name FOR SHARE",
                        (sorted(conflicts),),
                    )
                    existing = cursor.fetchall()
                    if len(existing) != len(conflicts):
                        raise storage_references.StorageReferenceError("immutable target missing after write")

                    def load_many(keys):
                        return self._load_reference_targets(keys, connection=conn)

                    for key, raw in existing:
                        if raw == json.dumps(immutable[key], ensure_ascii=False, default=str):
                            continue
                        actual = _load_json_document(key, raw, storage=self, connection=conn)
                        expected = storage_references.resolve_references(immutable[key], load_many)
                        if storage_references.content_hash(actual) != storage_references.content_hash(expected):
                            raise storage_references.StorageReferenceError(f"checksum differs for immutable document {key}")
                values = dict(documents)
                if mutate:
                    cursor.execute(
                        "SELECT name,payload FROM app_kv_store WHERE name=ANY(%s) ORDER BY name FOR UPDATE",
                        (sorted(mutate),),
                    )
                    current = {
                        key: _load_json_document(key, raw, storage=self, connection=conn)
                        for key, raw in cursor.fetchall()
                    }
                    values.update({key: mutate[key](current.get(key)) for key in sorted(mutate)})
                self._write_shared_rows(cursor, values)
            return True
        finally:
            conn.close()

    def ensure_restart_encoding(self,name):
        """Lossless, idempotent storage migration; no financial callback runs."""
        from services.restart_payload_codec import enabled,PREFIX,MAX_RAW_BYTES,CHUNK_BYTES
        from services.restart_payload_archive import PREFIX as ARCHIVE_PREFIX
        import hashlib
        name=_safe_name(name)
        if not _restart_bundle(name):raise ValueError('Explicit restart bundle required')
        if not enabled():return {'state':'NOT_ENABLED','financial_state_changed':False}
        if not self.using_postgres() or self.allow_local_fallback:
            raise StorageUnavailableError('Restart encoding maintenance requires authoritative PostgreSQL')
        self.init_db();conn=self._conn()
        try:
            with conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(name,))
                cur.execute('SELECT left(payload,%s),octet_length(payload) FROM app_kv_store WHERE name=%s FOR UPDATE',(max(len(PREFIX),len(ARCHIVE_PREFIX)),name))
                row=cur.fetchone()
                if not row:return {'state':'MISSING','financial_state_changed':False}
                prefix,size=row
                if prefix.startswith((PREFIX,ARCHIVE_PREFIX)):return {'state':'ALREADY_ENCODED','stored_bytes':size,'financial_state_changed':False}
                if size<_RESTART_COPY_MIN_BYTES:return {'state':'SMALL_LEGACY','stored_bytes':size,'financial_state_changed':False}
                if size>MAX_RAW_BYTES:raise RestartPayloadError('Legacy restart exceeds the decoded-size limit')
                cur.execute('SELECT payload FROM app_kv_store WHERE name=%s',(name,));raw=cur.fetchone()[0]
            checksum=hashlib.sha256()
            for offset in range(0,len(raw),CHUNK_BYTES):checksum.update(raw[offset:offset+CHUNK_BYTES].encode('utf8'))
            with conn.cursor() as cur:
                from services.large_json_write import write_restart_payload
                write_restart_payload(cur,name,raw)
                cur.execute('SELECT octet_length(payload) FROM app_kv_store WHERE name=%s',(name,));stored_bytes=cur.fetchone()[0]
            conn.commit()
            return {'state':'ENCODED','key':name,'source_bytes':size,'stored_bytes':stored_bytes,
                    'source_sha256':checksum.hexdigest(),'financial_state_changed':False}
        except Exception:
            _rollback_preserving_error(conn)
            raise
        finally:conn.close()

    def mutate_json(self, name: str, transform, default=None, *, encode=None):
        """Serialize a read/modify/write; DB failures never fall back locally.

        The callback must be pure. Its exception aborts the transaction.
        """
        name = _safe_name(name)
        if self.using_postgres():
            self.init_db()
            conn = self._conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (name,))
                    cur.execute("SELECT payload FROM app_kv_store WHERE name=%s FOR UPDATE", (name,))
                    row = cur.fetchone()
                # The transaction/advisory/row locks survive cursor closure.
                # Free the native result before decoding, as for public reads.
                current = _load_json_document(name,row[0],storage=self,connection=conn) if row else default
                if row:
                    from services.restart_io_metrics import record
                    record(name, 'locked_mutation', raw=row[0])
                exists = row is not None
                del row
                result = transform(current)
                if exists and encode is not None and result is current:
                    conn.commit()
                    return result
                with conn.cursor() as cur:
                    stream_restart=_restart_bundle(name)
                    stored = result if encode is None else encode(result)
                    payload=stored if stream_restart and not isinstance(stored,str) else json.dumps(stored, ensure_ascii=stream_restart, default=str)
                    if stream_restart:
                        from services.large_json_write import write_restart_payload
                        write_restart_payload(cur, name, payload)
                    else:
                        if not self.allow_local_fallback:
                            payload = compact_history_codec.encode_write(name, payload)
                        cur.execute(
                            """INSERT INTO app_kv_store (name, payload, updated_at)
                            VALUES (%s, %s, NOW()::TEXT) ON CONFLICT (name)
                            DO UPDATE SET payload=EXCLUDED.payload, updated_at=EXCLUDED.updated_at""",
                            (name, payload))
                conn.commit()
                return result
            except Exception:
                _rollback_preserving_error(conn)
                raise
            finally:
                conn.close()
        self._require_local_allowed("mutate_json")
        path = self.base_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        # flock also serializes separate UI/worker processes on Linux.
        import fcntl
        with _path_lock(path), path.with_suffix(path.suffix + ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                raw = path.read_text() if path.exists() else None
                current = _load_json_document(name,raw,storage=self) if raw is not None else default
                if raw is not None:
                    from services.restart_io_metrics import record
                    record(name, 'locked_mutation', raw=raw)
                exists = raw is not None
                del raw
                result = transform(current)
                if not exists or encode is None or result is not current:
                    stored = result if encode is None else encode(result)
                    self._atomic_write_text(path, json.dumps(stored, ensure_ascii=_restart_bundle(name), indent=2, default=str))
                return result
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def delete_json(self, name: str) -> bool:
        name = _safe_name(name)
        used_postgres = False
        if self.using_postgres():
            self.init_db(); conn = self._conn()
            try:
                with conn, conn.cursor() as cur:
                    names = storage_references.dependent_aliases(name)
                    if names:
                        self._lock_shared_keys(cur, {name, *names})
                        materialized = {
                            key: _load_json_document(key, raw, storage=self, connection=conn)
                            for key, raw, _ in self._locked_aliases(cur, name, names)
                        }
                        self._write_shared_rows(cur, materialized)
                    cur.execute("DELETE FROM app_kv_store WHERE name=%s", (name,))
                used_postgres = True
            finally:
                conn.close()
        path = self.base_dir / name
        if path.exists() and self._local_allowed():
            path.unlink()
        elif not used_postgres:
            self._require_local_allowed("delete_json")
        return used_postgres

    def append_jsonl(self, name: str, row: Dict[str, Any]) -> bool:
        name = _safe_name(name)
        payload = json.dumps(dict(row), ensure_ascii=False, default=str)
        if self.using_postgres():
            try:
                self.init_db(); conn = self._conn()
                try:
                    cur = conn.cursor(); cur.execute(
                        "INSERT INTO app_jsonl_store (name, payload, created_at) VALUES (%s, %s, NOW()::TEXT)",
                        (name, payload),
                    ); conn.commit()
                finally:
                    conn.close()
                return True
            except Exception as exc:
                logging.warning("Postgres append_jsonl feilet for %s: %s", name, exc)
                if not self._local_allowed():
                    raise StorageUnavailableError(f"append_jsonl({name}) feilet") from exc
        self._require_local_allowed("append_jsonl")
        path = self.base_dir / name
        with _path_lock(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(payload + "\n")
        return False

    def read_jsonl(self, name: str, limit: int = 500) -> List[Dict[str, Any]]:
        name = _safe_name(name); limit = max(0, int(limit))
        if self.using_postgres():
            try:
                self.init_db(); conn = self._conn()
                try:
                    cur = conn.cursor(); cur.execute(
                        "SELECT payload FROM app_jsonl_store WHERE name=%s ORDER BY id DESC LIMIT %s", (name, limit)
                    ); raw = cur.fetchall()
                finally:
                    conn.close()
                rows = [json.loads(item[0]) for item in raw]
                return [dict(x) for x in reversed(rows) if isinstance(x, dict)]
            except Exception as exc:
                logging.warning("Postgres read_jsonl feilet for %s: %s", name, exc)
                if not self._local_allowed():
                    raise StorageUnavailableError(f"read_jsonl({name}) feilet") from exc
        self._require_local_allowed("read_jsonl")
        path = self.base_dir / name
        if not path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines()[-limit if limit else None:]:
            try:
                decoded = json.loads(line)
                if isinstance(decoded, dict): out.append(dict(decoded))
            except Exception as exc:
                logging.warning("Ugyldig JSONL-rad i %s: %s", path, exc)
        return out

    def replace_jsonl(self, name: str, rows: Iterable[Dict[str, Any]]) -> bool:
        name = _safe_name(name); materialized = [dict(row) for row in rows]
        if self.using_postgres():
            try:
                self.init_db(); conn = self._conn()
                try:
                    cur = conn.cursor(); cur.execute("DELETE FROM app_jsonl_store WHERE name=%s", (name,))
                    for row in materialized:
                        cur.execute(
                            "INSERT INTO app_jsonl_store (name, payload, created_at) VALUES (%s, %s, NOW()::TEXT)",
                            (name, json.dumps(row, ensure_ascii=False, default=str)),
                        )
                    conn.commit()
                finally:
                    conn.close()
                return True
            except Exception as exc:
                logging.warning("Postgres replace_jsonl feilet for %s: %s", name, exc)
                if not self._local_allowed():
                    raise StorageUnavailableError(f"replace_jsonl({name}) feilet") from exc
        self._require_local_allowed("replace_jsonl")
        content = "".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in materialized)
        self._atomic_write_text(self.base_dir / name, content)
        return False

    def list_json_names(self) -> list[str]:
        names: set[str] = set()
        if self.using_postgres():
            self.init_db(); conn = self._conn()
            try:
                cur = conn.cursor(); cur.execute("SELECT name FROM app_kv_store ORDER BY name"); names.update(str(x[0]) for x in cur.fetchall())
            finally:
                conn.close()
        if self._local_allowed() and self.base_dir.exists():
            names.update(
                p.relative_to(self.base_dir).as_posix() for p in self.base_dir.rglob("*")
                if p.is_file() and p.suffix.lower() == ".json"
            )
        return sorted(names)

    def list_jsonl_names(self) -> list[str]:
        names: set[str] = set()
        if self.using_postgres():
            self.init_db(); conn = self._conn()
            try:
                cur = conn.cursor(); cur.execute("SELECT DISTINCT name FROM app_jsonl_store ORDER BY name"); names.update(str(x[0]) for x in cur.fetchall())
            finally:
                conn.close()
        if self._local_allowed() and self.base_dir.exists():
            names.update(
                p.relative_to(self.base_dir).as_posix() for p in self.base_dir.rglob("*.jsonl") if p.is_file()
            )
        return sorted(names)

    def storage_usage_report(self) -> Dict[str, Any]:
        """Small, read-only capacity report without loading stored payloads."""
        if self.using_postgres():
            self.init_db(); conn = self._conn()
            try:
                cur = conn.cursor()
                cur.execute(
                    """SELECT COUNT(*), COALESCE(SUM(octet_length(payload)), 0),
                              pg_total_relation_size('app_kv_store')
                       FROM app_kv_store"""
                )
                kv_count, kv_payload, kv_relation = cur.fetchone()
                cur.execute(
                    """SELECT COUNT(*), COALESCE(SUM(octet_length(payload)), 0),
                              pg_total_relation_size('app_jsonl_store')
                       FROM app_jsonl_store"""
                )
                event_count, event_payload, event_relation = cur.fetchone()
                cur.execute("SELECT pg_database_size(current_database())")
                database_bytes = int(cur.fetchone()[0] or 0)
                cur.execute(
                    """SELECT split_part(name, '/', 1) AS namespace,
                              COUNT(*), COALESCE(SUM(octet_length(payload)), 0)
                       FROM app_kv_store GROUP BY 1 ORDER BY 3 DESC LIMIT 20"""
                )
                namespaces = [
                    {"namespace": str(row[0] or "root"), "rows": int(row[1] or 0),
                     "payload_bytes": int(row[2] or 0)} for row in cur.fetchall()
                ]
                cur.execute(
                    """SELECT name, octet_length(payload) FROM app_kv_store
                       ORDER BY octet_length(payload) DESC LIMIT 20"""
                )
                largest = [{"name": str(row[0]), "payload_bytes": int(row[1] or 0)} for row in cur.fetchall()]
                # Read-only diagnosis: separate legacy aggregate documents from
                # individually persisted strategy records. Never delete either
                # representation without verifying references and audit history.
                cur.execute(
                    """SELECT split_part(name, '/', 2) AS collection,
                              COUNT(*), COALESCE(SUM(octet_length(payload)), 0)
                       FROM app_kv_store WHERE name LIKE 'repositories/%'
                       GROUP BY 1 ORDER BY 3 DESC LIMIT 20"""
                )
                repository_collections = [
                    {"collection": str(row[0] or "root"), "rows": int(row[1] or 0),
                     "payload_bytes": int(row[2] or 0)} for row in cur.fetchall()
                ]
                cur.execute(
                    """SELECT relname, pg_total_relation_size(relid),
                              pg_relation_size(relid),
                              pg_indexes_size(relid), n_live_tup, n_dead_tup
                       FROM pg_stat_user_tables
                       WHERE relname IN ('app_kv_store', 'app_jsonl_store')"""
                )
                relation_health = [
                    {"table": str(row[0]), "total_bytes": int(row[1] or 0),
                     "heap_bytes": int(row[2] or 0), "index_bytes": int(row[3] or 0),
                     "estimated_live_rows": int(row[4] or 0),
                     "estimated_dead_rows": int(row[5] or 0)} for row in cur.fetchall()
                ]
                capacity_bytes = max(1, int(os.getenv("DATABASE_CAPACITY_BYTES", str(5 * 1024**3)) or 5 * 1024**3))
                capacity_pct = round(database_bytes * 100.0 / capacity_bytes, 2)
                return {
                    "backend": "postgres", "database_bytes": database_bytes,
                    "usage_scope": "current_database_relations", "provider_disk_usage_measured": False,
                    "usage_note": "Databasestørrelse inkluderer tabeller og indekser. Render diskbruk inkluderer også øvrige databasefiler; WAL er ikke målt her.",
                    "capacity_bytes": capacity_bytes, "capacity_pct": capacity_pct,
                    "capacity_state": "CRITICAL" if capacity_pct >= 85 else "WARNING" if capacity_pct >= 70 else "OK",
                    "kv_rows": int(kv_count or 0), "kv_payload_bytes": int(kv_payload or 0),
                    "kv_relation_bytes": int(kv_relation or 0),
                    "event_rows": int(event_count or 0), "event_payload_bytes": int(event_payload or 0),
                    "event_relation_bytes": int(event_relation or 0),
                    "kv_namespaces": namespaces, "largest_kv_documents": largest,
                    "repository_collections": repository_collections,
                    "relation_health": relation_health,
                }
            finally:
                conn.close()
        self._require_local_allowed("storage_usage_report")
        files = [path for path in self.base_dir.rglob("*") if path.is_file()]
        return {
            "backend": "local_json_fallback",
            "database_bytes": sum(path.stat().st_size for path in files),
            "file_count": len(files),
        }


_default_storage = StorageService()


def get_storage_service(base_dir: str | Path | None = None) -> StorageService:
    if base_dir is not None:
        return StorageService(base_dir=base_dir)
    return _default_storage


def get_storage_status() -> Dict[str, Any]:
    return get_storage_service().status_dict()


def storage_status_label() -> str:
    health = get_storage_service().health()
    if health.persistent and health.ok:
        return "Storage: PostgreSQL aktiv ✅"
    if health.ok:
        return "Storage: lokal utviklingsfallback ⚠️"
    return "Storage: permanent lagring utilgjengelig ❌"
