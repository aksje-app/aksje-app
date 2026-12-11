"""Canonical repository registry for v19.2.0.

The registry owns permanent application domains while exact-key document and
event adapters keep legacy modules operational during the staged migration.
"""
from __future__ import annotations

import hashlib
from typing import Any, Iterable, Mapping

from repositories.base import (
    DocumentRepository,
    EventRepository,
    JsonRepository,
    LegacyDocumentRepository,
    LegacyEventRepository,
)
from services.storage_references import authoritative_postgres, strategy_references_enabled
from services.storage_service import StorageService, get_storage_service


class ReportRepository(JsonRepository):
    ARCHIVE_MIRROR_KEY = "market_intelligence/report_archive.json"

    def __init__(self, storage=None):
        super().__init__("reports", storage=storage, id_field="run_id")

    def read_collection(self) -> list[dict[str, Any]] | None:
        """Distinguish a missing archive from a repository saved as empty."""
        rows = self.storage.read_json(self.key, None)
        if not isinstance(rows, list):
            return None
        rows = [dict(row) for row in rows if isinstance(row, Mapping)]
        from services.report_run_retention import enabled

        if enabled() and authoritative_postgres(self.storage):
            by_key = {f"market_intelligence/runs/{row['run_id']}.json": row for row in rows if row.get("run_id")}
            for key in self.storage.retired_report_run_keys(by_key):
                by_key[key]["run_details_retired"] = True
        return rows

    def recover_collection(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Promote legacy data without overwriting a concurrently saved archive."""
        stored = self.storage.write_json_immutable(self.key, rows)
        if not isinstance(stored, list):
            raise ValueError("Stored report archive must be a list")
        return [dict(row) for row in stored if isinstance(row, Mapping)]

    def mutate_live_archive(self, run_id: str, transform) -> bool:
        from services.storage_references import retired_report_run_key
        from services.storage_service import _load_json_document

        run_key = f"market_intelligence/runs/{run_id}.json"
        conn = self.storage._conn()
        try:
            with conn, conn.cursor() as cur:
                self.storage._lock_shared_keys(cur, {run_key, self.key, self.ARCHIVE_MIRROR_KEY})
                cur.execute("SELECT 1 FROM app_kv_store WHERE name=%s", (retired_report_run_key(run_key),))
                if cur.fetchone():
                    return False
                cur.execute("SELECT payload FROM app_kv_store WHERE name=%s FOR UPDATE", (self.key,))
                row = cur.fetchone()
                archive = _load_json_document(self.key, row[0], storage=self.storage, connection=conn) if row else []
                updated = transform(archive)
                if updated is None:
                    return False
                mirror = updated
                if references_enabled(self.storage):
                    from services.storage_references import reference

                    mirror = reference(self.key, updated)
                self.storage._write_shared_rows(cur, {self.key: updated, self.ARCHIVE_MIRROR_KEY: mirror})
                return True
        finally:
            conn.close()

    def replace_all(self, rows: Iterable[Mapping[str, Any]]) -> bool:
        if not authoritative_postgres(self.storage):
            return super().replace_all(rows)
        payload = [dict(row) for row in rows]
        aliases = {self.ARCHIVE_MIRROR_KEY: None} if references_enabled(self.storage) else {}
        return self.storage.write_json_aliases(
            self.key, payload, aliases=aliases, preserve_aliases=(self.ARCHIVE_MIRROR_KEY,),
        )


class PortfolioRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("portfolios", storage=storage, id_field="portfolio_id")
class TradeRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("trades", storage=storage, id_field="trade_id")
class TaskRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("tasks", storage=storage, id_field="task_id")
class ApprovalRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("approvals", storage=storage, id_field="approval_id")
class SourceHealthRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("source_health", storage=storage, id_field="source_id")
class SchedulerRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("scheduler_jobs", storage=storage, id_field="job_id")
class RunTraceRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("run_traces", storage=storage, id_field="trace_id")
class ConfigurationRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("configurations", storage=storage, id_field="config_id")
class LearningRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("learning_records", storage=storage, id_field="learning_id")
class ModelStateRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("model_state", storage=storage, id_field="model_id")
class NotificationRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("notifications", storage=storage, id_field="notification_id")
class StrategyVersionRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_versions", storage=storage, id_field="version_id")
class MarketSnapshotRepository(JsonRepository):
    """Immutable per-snapshot storage with a lightweight discovery index.

    Older releases stored every full snapshot in one JSON array. An upsert had
    to deserialize and serialize the complete, ever-growing history and caused
    a transient multi-GiB allocation. New snapshots are independent documents;
    the legacy collection remains readable and is never deleted automatically.
    """

    INDEX_KEY = "repositories/market_snapshots_index.json"
    ITEM_PREFIX = "repositories/market_snapshots/items"
    INDEX_LIMIT = 5000
    LEGACY_READ_LIMIT = 500

    def __init__(self, storage=None):
        super().__init__("market_snapshots", storage=storage, id_field="snapshot_id")

    @classmethod
    def _item_key(cls, snapshot_id: str) -> str:
        digest = hashlib.sha256(str(snapshot_id).encode("utf-8")).hexdigest()
        return f"{cls.ITEM_PREFIX}/{digest}.json"

    @staticmethod
    def _index_entry(row: Mapping[str, Any], item_key: str) -> dict[str, Any]:
        return {
            "snapshot_id": str(row.get("snapshot_id") or ""),
            "captured_at": str(row.get("captured_at") or ""),
            "source": str(row.get("source") or ""),
            "run_id": str(row.get("run_id") or ""),
            "checksum": str(row.get("checksum") or ""),
            "candidate_count": len(row.get("candidates") or []),
            "item_key": item_key,
        }

    def _index(self) -> list[dict[str, Any]]:
        value = self.storage.read_json(self.INDEX_KEY, [])
        return [dict(row) for row in value] if isinstance(value, list) else []

    def upsert(self, row: Mapping[str, Any]) -> bool:
        value = dict(row)
        snapshot_id = str(value.get("snapshot_id") or "")
        if not snapshot_id:
            raise ValueError("Missing repository id field: snapshot_id")
        item_key = self._item_key(snapshot_id)
        # Immutable write prevents an existing decision snapshot from being
        # silently rewritten. It serializes one snapshot, never the history.
        stored = self.storage.write_json_immutable(item_key, value)
        if not isinstance(stored, Mapping):
            return False
        if str(stored.get("checksum") or "") != str(value.get("checksum") or ""):
            raise ValueError(f"Snapshot-ID {snapshot_id} finnes med annen checksum")
        index = [entry for entry in self._index() if str(entry.get("snapshot_id") or "") != snapshot_id]
        index.insert(0, self._index_entry(value, item_key))
        return self.storage.write_json(self.INDEX_KEY, index[: self.INDEX_LIMIT])

    def get(self, record_id: Any) -> dict[str, Any] | None:
        snapshot_id = str(record_id or "")
        if not snapshot_id:
            return None
        direct = self.storage.read_json(self._item_key(snapshot_id), None)
        if isinstance(direct, Mapping):
            return dict(direct)
        # PostgreSQL selects one legacy element server-side. Do not decode the
        # entire historical array merely to retrieve one snapshot.
        legacy = self.storage.read_json_array_item(self.key, self.id_field, snapshot_id, None)
        return dict(legacy) if isinstance(legacy, Mapping) else None

    def list(self, limit: int | None = None) -> list[dict[str, Any]]:
        # Never deserialize the historical monolith in Python.  New snapshots
        # are item documents; older rows are fetched with a bounded SQL-side
        # slice only when the index cannot satisfy the requested window.
        wanted = max(0, int(limit)) if limit is not None else self.LEGACY_READ_LIMIT
        if wanted == 0:
            return []
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in self._index()[:wanted]:
            snapshot_id = str(entry.get("snapshot_id") or "")
            row = self.storage.read_json(str(entry.get("item_key") or self._item_key(snapshot_id)), None)
            if isinstance(row, Mapping):
                rows.append(dict(row)); seen.add(snapshot_id)
                if len(rows) >= wanted:
                    return rows
        remaining = max(0, wanted - len(rows))
        if remaining:
            legacy = self.storage.read_json_array_slice(self.key, min(self.LEGACY_READ_LIMIT, remaining + len(seen)))
            for row in legacy:
                if not isinstance(row, Mapping):
                    continue
                snapshot_id = str(row.get("snapshot_id") or "")
                if snapshot_id in seen:
                    continue
                rows.append(dict(row)); seen.add(snapshot_id)
                if len(rows) >= wanted:
                    break
        return rows

    def replace_all(self, rows: Iterable[Mapping[str, Any]]) -> bool:
        ok = True
        for row in reversed([dict(value) for value in rows]):
            ok = self.upsert(row) and ok
        return ok
class _BoundedIndexedRepository(JsonRepository):
    INDEX_KEY = ""; ITEM_PREFIX = ""; INDEX_LIMIT = 1000; LEGACY_READ_LIMIT = 500
    @classmethod
    def _item_key(cls, record_id: str) -> str:
        return f"{cls.ITEM_PREFIX}/{hashlib.sha256(str(record_id).encode('utf-8')).hexdigest()}.json"
    def _index(self) -> list[dict[str, Any]]:
        value=self.storage.read_json(self.INDEX_KEY, [])
        return [dict(x) for x in value if isinstance(x, Mapping)] if isinstance(value, list) else []
    def upsert(self, row: Mapping[str, Any]) -> bool:
        value=dict(row); rid=str(value.get(self.id_field) or "")
        if not rid: raise ValueError(f"Missing repository id field: {self.id_field}")
        item_key=self._item_key(rid)
        self.storage.write_json(item_key, value)
        idx=[x for x in self._index() if str(x.get(self.id_field) or "") != rid]
        idx.insert(0,{self.id_field:rid,"item_key":item_key,"run_id":str(value.get('run_id') or ''),"at":str(value.get('evaluated_at') or value.get('completed_at') or value.get('started_at') or '')})
        return self.storage.write_json(self.INDEX_KEY, idx[: self.INDEX_LIMIT])
    def get(self, record_id: Any) -> dict[str, Any] | None:
        rid=str(record_id or ""); direct=self.storage.read_json(self._item_key(rid), None)
        if isinstance(direct, Mapping): return dict(direct)
        legacy=self.storage.read_json_array_item(self.key, self.id_field, rid, None)
        return dict(legacy) if isinstance(legacy, Mapping) else None
    def list(self, limit: int | None = None) -> list[dict[str, Any]]:
        wanted=max(0,int(limit)) if limit is not None else self.LEGACY_READ_LIMIT
        rows=[]
        for entry in self._index()[:wanted]:
            row=self.storage.read_json(str(entry.get('item_key') or self._item_key(entry.get(self.id_field))), None)
            if isinstance(row, Mapping): rows.append(dict(row))
        if rows or wanted == 0: return rows
        return self.storage.read_json_array_slice(self.key, wanted)
    def replace_all(self, rows: Iterable[Mapping[str, Any]]) -> bool:
        ok=True
        for row in reversed([dict(v) for v in rows]): ok=self.upsert(row) and ok
        return ok

class _StrategyResultRepository(_BoundedIndexedRepository):
    """Stage strategy items and their discovery entries for one publication."""

    @staticmethod
    def _stage_version(value, immutable, *, encoded=None):
        from services.storage_references import reference, version_key

        key = version_key(value)
        immutable[key] = value if encoded is None else encoded
        return reference(key, value)

    def _stage_items(self, rows, documents, immutable, mutations, *, shared, encode=None):
        references = []
        entries = {}
        for row in rows:
            value = dict(row)
            record_id = str(value.get(self.id_field) or "")
            if not record_id:
                raise ValueError(f"Missing repository id field: {self.id_field}")
            item_key = self._item_key(record_id)
            if shared:
                encoded = encode(value) if encode is not None else None
                pointer = self._stage_version(value, immutable, encoded=encoded)
                references.append(pointer)
                documents[item_key] = pointer
            else:
                documents[item_key] = value
            entries.pop(record_id, None)
            entries[record_id] = {
                self.id_field: record_id,
                "item_key": item_key,
                "run_id": str(value.get("run_id") or ""),
                "at": str(value.get("evaluated_at") or value.get("completed_at") or value.get("started_at") or ""),
            }

        def merge_index(current):
            previous = current if isinstance(current, list) else []
            index = list(reversed(entries.values()))
            index.extend(
                entry for entry in previous
                if isinstance(entry, Mapping) and str(entry.get(self.id_field) or "") not in entries
            )
            return index[:self.INDEX_LIMIT]

        if entries:
            mutations[self.INDEX_KEY] = merge_index
        return references


class StrategyDecisionRepository(_StrategyResultRepository):
    INDEX_KEY="repositories/strategy_decisions_index.json"; ITEM_PREFIX="repositories/strategy_decisions/items"; INDEX_LIMIT=5000; LEGACY_READ_LIMIT=1000
    def __init__(self, storage=None): super().__init__("strategy_decisions", storage=storage, id_field="decision_id")

    def upsert(self, row: Mapping[str, Any]) -> bool:
        from services.storage_references import authoritative_postgres, strategy_references_enabled

        if not authoritative_postgres(self.storage):
            return super().upsert(row)
        documents, immutable, mutations = {}, {}, {}
        self._stage_items([row], documents, immutable, mutations, shared=strategy_references_enabled(self.storage))
        return self.storage.write_json_documents(documents, immutable=immutable, mutate=mutations)


class StrategyRunRepository(_StrategyResultRepository):
    INDEX_KEY="repositories/strategy_runs_index.json"; ITEM_PREFIX="repositories/strategy_runs/items"; INDEX_LIMIT=1000; LEGACY_READ_LIMIT=100
    def __init__(self, storage=None): super().__init__("strategy_runs", storage=storage, id_field="strategy_run_id")

    def upsert(self, row: Mapping[str, Any]) -> bool:
        from services.storage_references import authoritative_postgres

        if not authoritative_postgres(self.storage):
            return super().upsert(row)
        return self._publish(row)

    def publish_evaluation(self, row: Mapping[str, Any], decisions: StrategyDecisionRepository) -> bool:
        """Publish the completed run and its decisions with one index update."""
        return self._publish(row, decisions)

    def _publish(self, row: Mapping[str, Any], decisions: StrategyDecisionRepository | None = None) -> bool:
        from services.storage_references import referenced_fields, strategy_references_enabled

        documents, immutable, mutations = {}, {}, {}
        shared = strategy_references_enabled(self.storage)
        decision_rows = row.get("decisions")
        decision_refs = None
        if decisions is not None:
            decision_refs = decisions._stage_items(decision_rows, documents, immutable, mutations, shared=shared)
        elif shared and isinstance(decision_rows, list) and all(isinstance(value, Mapping) for value in decision_rows):
            decision_refs = [self._stage_version(value, immutable) for value in decision_rows]

        def encode(value):
            return referenced_fields(value, {"decisions": decision_refs}) if decision_refs else value

        self._stage_items([row], documents, immutable, mutations, shared=shared, encode=encode)
        return self.storage.write_json_documents(documents, immutable=immutable, mutate=mutations)


class StrategyAccountRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_accounts", storage=storage, id_field="account_id")
class StrategyOrderRepository(_BoundedIndexedRepository):
    INDEX_KEY="repositories/strategy_orders_index.json"; ITEM_PREFIX="repositories/strategy_orders/items"; INDEX_LIMIT=5000; LEGACY_READ_LIMIT=1000
    def __init__(self, storage=None): super().__init__("strategy_orders", storage=storage, id_field="order_id")
class StrategyFillRepository(_BoundedIndexedRepository):
    INDEX_KEY="repositories/strategy_fills_index.json"; ITEM_PREFIX="repositories/strategy_fills/items"; INDEX_LIMIT=5000; LEGACY_READ_LIMIT=1000
    def __init__(self, storage=None): super().__init__("strategy_fills", storage=storage, id_field="fill_id")
class StrategyAccountSnapshotRepository(_BoundedIndexedRepository):
    INDEX_KEY="repositories/strategy_account_snapshots_index.json"; ITEM_PREFIX="repositories/strategy_account_snapshots/items"; INDEX_LIMIT=2000; LEGACY_READ_LIMIT=500
    def __init__(self, storage=None): super().__init__("strategy_account_snapshots", storage=storage, id_field="account_snapshot_id")
class ActivationAnalysisRepository(JsonRepository):
    """Independent analyses and metadata index, with paged legacy compatibility.

    The legacy document is never rewritten or read wholesale. Keep every new
    ID in the compact index so old analyses remain discoverable across pages.
    """
    INDEX_KEY = "repositories/activation_analyses_index.json"
    ITEM_PREFIX = "repositories/activation_analyses/items"
    PAGE_LIMIT = 500

    def __init__(self, storage=None):
        super().__init__("activation_analyses", storage=storage, id_field="analysis_id")

    @classmethod
    def _item_key(cls, record_id: str) -> str:
        return f"{cls.ITEM_PREFIX}/{hashlib.sha256(str(record_id).encode('utf-8')).hexdigest()}.json"

    def _index(self) -> list[dict[str, Any]]:
        value = self.storage.read_json(self.INDEX_KEY, [])
        return [dict(row) for row in value if isinstance(row, Mapping)] if isinstance(value, list) else []

    def upsert(self, row: Mapping[str, Any]) -> bool:
        value = dict(row)
        record_id = str(value.get(self.id_field) or "")
        if not record_id:
            raise ValueError("Missing repository id field: analysis_id")
        item_key = self._item_key(record_id)
        self.storage.write_json(item_key, value)
        entry = {self.id_field: record_id, "item_key": item_key,
                 "created_at": str(value.get("created_at") or "")}

        def update_index(current):
            index = [dict(item) for item in (current or [])
                     if isinstance(item, Mapping) and str(item.get(self.id_field) or "") != record_id]
            index.append(entry)
            return sorted(index, key=lambda item: str(item.get("created_at") or ""), reverse=True)

        self.storage.mutate_json(self.INDEX_KEY, update_index, [])
        return True

    def get(self, record_id: Any) -> dict[str, Any] | None:
        record_id = str(record_id or "")
        if not record_id:
            return None
        direct = self.storage.read_json(self._item_key(record_id), None)
        if isinstance(direct, Mapping):
            return dict(direct)
        legacy = self.storage.read_json_array_item(self.key, self.id_field, record_id, None)
        return dict(legacy) if isinstance(legacy, Mapping) else None

    def list(self, limit: int = 100, *, offset: int = 0) -> list[dict[str, Any]]:
        wanted = max(0, min(int(limit), self.PAGE_LIMIT))
        offset = max(0, int(offset))
        if not wanted:
            return []
        index = sorted(self._index(), key=lambda item: str(item.get("created_at") or ""), reverse=True)
        excluded = [str(entry.get(self.id_field) or "") for entry in index]
        rows = []
        new_cursor = legacy_offset = skipped = 0
        legacy_page = []
        legacy_cursor = 0
        legacy_done = False
        while len(rows) < wanted:
            if legacy_cursor >= len(legacy_page) and not legacy_done:
                legacy_page = self.storage.read_json_array_page(
                    self.key, limit=min(64, offset + wanted - skipped - len(rows)),
                    offset=legacy_offset, exclude_ids=excluded,
                )
                legacy_cursor = 0
                legacy_offset += len(legacy_page)
                legacy_done = not legacy_page
            new = index[new_cursor] if new_cursor < len(index) else None
            old = legacy_page[legacy_cursor] if legacy_cursor < len(legacy_page) else None
            if new is None and old is None:
                break
            take_new = new is not None and (old is None or str(new.get("created_at") or "") >= str(old.get("created_at") or ""))
            if take_new:
                new_cursor += 1
                if skipped < offset:
                    skipped += 1
                    continue
                row = self.storage.read_json(str(new["item_key"]), None)
                if isinstance(row, Mapping):
                    rows.append(dict(row))
            else:
                legacy_cursor += 1
                if skipped < offset:
                    skipped += 1
                    continue
                rows.append(dict(old))
        return rows

    def replace_all(self, rows: Iterable[Mapping[str, Any]]) -> bool:
        # Compatibility import: retain existing history rather than rewriting it.
        for row in rows:
            self.upsert(row)
        return True
class EvaluationExportRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("evaluation_exports", storage=storage, id_field="export_id")
class StrategyLabExperimentRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_lab_experiments", storage=storage, id_field="experiment_id")
class StrategyLabRunRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_lab_runs", storage=storage, id_field="lab_run_id")
class StrategyLabApprovalRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_lab_approvals", storage=storage, id_field="approval_id")
class StrategyOutcomeRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_outcomes", storage=storage, id_field="outcome_id")
class StrategyProductionBindingRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_production_bindings", storage=storage, id_field="binding_id")
class StrategyPromotionRepository(JsonRepository):
    def __init__(self, storage=None): super().__init__("strategy_promotions", storage=storage, id_field="promotion_id")
class StrategyEventRepository(EventRepository):
    def __init__(self, storage=None): super().__init__("strategy_events", storage=storage)
class OperationalEventRepository(EventRepository):
    def __init__(self, storage=None): super().__init__("operational_events", storage=storage)
class AuditEventRepository(EventRepository):
    def __init__(self, storage=None): super().__init__("audit_events", storage=storage)


class RepositoryRegistry:
    def __init__(self, storage: StorageService | None = None):
        storage = storage or get_storage_service()
        self.storage = storage
        self.documents = LegacyDocumentRepository(storage=storage)
        self.events = LegacyEventRepository(storage=storage)
        self.settings = DocumentRepository("settings", storage=storage)
        self.reports = ReportRepository(storage)
        self.portfolios = PortfolioRepository(storage)
        self.trades = TradeRepository(storage)
        self.tasks = TaskRepository(storage)
        self.approvals = ApprovalRepository(storage)
        self.source_health = SourceHealthRepository(storage)
        self.scheduler = SchedulerRepository(storage)
        self.run_traces = RunTraceRepository(storage)
        self.configurations = ConfigurationRepository(storage)
        self.learning = LearningRepository(storage)
        self.model_state = ModelStateRepository(storage)
        self.notifications = NotificationRepository(storage)
        self.strategy_versions = StrategyVersionRepository(storage)
        self.market_snapshots = MarketSnapshotRepository(storage)
        self.strategy_decisions = StrategyDecisionRepository(storage)
        self.strategy_runs = StrategyRunRepository(storage)
        self.strategy_accounts = StrategyAccountRepository(storage)
        self.strategy_orders = StrategyOrderRepository(storage)
        self.strategy_fills = StrategyFillRepository(storage)
        self.strategy_account_snapshots = StrategyAccountSnapshotRepository(storage)
        self.activation_analyses = ActivationAnalysisRepository(storage)
        self.evaluation_exports = EvaluationExportRepository(storage)
        self.strategy_lab_experiments = StrategyLabExperimentRepository(storage)
        self.strategy_lab_runs = StrategyLabRunRepository(storage)
        self.strategy_lab_approvals = StrategyLabApprovalRepository(storage)
        self.strategy_outcomes = StrategyOutcomeRepository(storage)
        self.strategy_production_bindings = StrategyProductionBindingRepository(storage)
        self.strategy_promotions = StrategyPromotionRepository(storage)
        self.strategy_events = StrategyEventRepository(storage)
        self.operational_events = OperationalEventRepository(storage)
        self.audit_events = AuditEventRepository(storage)

    def domain_names(self) -> tuple[str, ...]:
        return (
            "settings", "reports", "portfolios", "trades", "tasks", "approvals",
            "source_health", "scheduler", "run_traces", "configurations",
            "learning", "model_state", "notifications", "strategy_versions", "market_snapshots",
            "strategy_decisions", "strategy_runs", "strategy_accounts", "strategy_orders", "strategy_fills",
            "strategy_account_snapshots", "activation_analyses", "evaluation_exports",
            "strategy_lab_experiments", "strategy_lab_runs", "strategy_lab_approvals", "strategy_outcomes",
            "strategy_production_bindings", "strategy_promotions",
            "strategy_events", "operational_events", "audit_events",
        )


_default_registry: RepositoryRegistry | None = None


def get_repository_registry(storage: StorageService | None = None) -> RepositoryRegistry:
    global _default_registry
    if storage is not None:
        return RepositoryRegistry(storage)
    if _default_registry is None:
        _default_registry = RepositoryRegistry()
    return _default_registry
