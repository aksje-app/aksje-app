"""Durable runtime helpers for v18.7.7.

PostgreSQL/StorageService is authoritative when configured. Local runtime files
remain as a backwards-compatible mirror for existing exports and diagnostics.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from repositories.application import RepositoryRegistry
from services.storage_references import REPORT_RUN_PREFIXES, authoritative_postgres, references_enabled
from services.storage_service import get_storage_service



def _repositories() -> RepositoryRegistry:
    # Construct from the current storage provider so legacy tests and controlled
    # dependency injection can replace get_storage_service safely.
    return RepositoryRegistry(get_storage_service())

_LOCAL_LOCKS: dict[str, threading.RLock] = {}
_LOCAL_LOCKS_GUARD = threading.Lock()
_REFERENCE_KEYS = {
    "investment_pipeline/latest_run.json",
    "market_intelligence/latest_run.json",
    "market_intelligence/report_archive.json",
}
_REFERENCE_KEY_PREFIXES = (
    "investment_pipeline/proposals/",
    "investment_pipeline/runs/",
    "market_intelligence/runs/",
)


def _path_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _LOCAL_LOCKS_GUARD:
        return _LOCAL_LOCKS.setdefault(key, threading.RLock())


def read_json(key: str, path: Path, default: Any) -> Any:
    repository = _repositories().documents
    stored = None
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            stored = repository.read(key, default=None)
            last_error = None
            break
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(0.25 * (2 ** (attempt - 1)))
    if last_error is not None:
        raise last_error
    if stored is not None:
        # PostgreSQL is authoritative. A diagnostic mirror must never make a
        # successful database read fail or interrupt an analysis callback.
        mirror_json(path, stored)
        return stored
    try:
        local = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default
    if (
        (key in _REFERENCE_KEYS or key.startswith(_REFERENCE_KEY_PREFIXES))
        and authoritative_postgres(repository.storage)
    ):
        # A concurrent publication can succeed between the miss and recovery.
        # Recover a local value only if the database row is still absent.
        stored = repository.storage.write_json_immutable(key, local)
        if stored is None and key.startswith(REPORT_RUN_PREFIXES):
            return default
        mirror_json(path, stored)
        return stored
    repository.write(key, local)
    return local


def write_json(key: str, path: Path, value: Any) -> None:
    repository = _repositories().documents
    persisted = False
    last_error: Exception | None = None
    for attempt in range(1, 4):
        try:
            persisted = repository.write(key, value)
            last_error = None
            break
        except Exception as exc:
            last_error = exc
            if attempt < 3:
                time.sleep(0.25 * (2 ** (attempt - 1)))
    if last_error is not None:
        raise last_error
    try:
        _write_local(path, value)
    except OSError:
        if not persisted:
            raise


def write_json_with_references(
    key: str,
    path: Path,
    value: Any,
    *,
    aliases: Mapping[str, tuple[Path, str | None]] | None = None,
    preserve_aliases: tuple[str, ...] = (),
) -> bool:
    """Write an authoritative JSON value and keep existing local mirrors readable."""
    storage = get_storage_service()
    if not authoritative_postgres(storage) or (aliases and not references_enabled(storage)):
        return False
    alias_paths = aliases or {}
    storage.write_json_aliases(
        key, value,
        aliases={name: field for name, (_, field) in alias_paths.items()},
        preserve_aliases=preserve_aliases,
    )
    mirror_json(path, value)
    for alias_path, field in alias_paths.values():
        mirror_json(alias_path, value if field is None else value[field])
    return True


def mirror_json(path: Path, value: Any) -> None:
    """Refresh a diagnostic mirror after an authoritative operation succeeds."""
    try:
        _write_local(path, value)
    except OSError:
        pass


def write_immutable_json(key: str, path: Path, value: Any, *, attempts: int = 3) -> Any:
    """Persist or read one immutable value through one authoritative operation."""
    storage = get_storage_service()
    stored = storage.write_json_immutable(key, value, attempts=attempts)
    try:
        _write_local(path, stored)
    except OSError:
        # Local mirror is diagnostic only when PostgreSQL succeeded.
        if not storage.using_postgres():
            raise
    return stored


def append_event(key: str, path: Path, row: Mapping[str, Any]) -> None:
    payload = dict(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
    _repositories().events.append(key, payload)


def read_events(key: str, path: Path, limit: int = 500) -> list[dict[str, Any]]:
    repository = _repositories().events
    rows = list(repository.list(key, limit=limit) or [])
    if rows:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row, ensure_ascii=False, default=str) + "\n" for row in rows), encoding="utf-8")
        return rows
    from services.diagnostic_retention import STREAMS
    if key in STREAMS and authoritative_postgres(repository.storage):
        return []
    if not path.exists():
        return []
    local: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
        try:
            value = json.loads(line)
            if isinstance(value, Mapping):
                local.append(dict(value))
        except Exception:
            continue
    for row in local:
        _repositories().events.append(key, row)
    return local


def _write_local(path: Path, value: Any) -> None:
    """Atomically update one mirror using a unique temp file and path lock."""
    path = Path(path)
    with _path_lock(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        tmp = Path(raw_tmp)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(value, handle, ensure_ascii=False, indent=2, default=str)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
