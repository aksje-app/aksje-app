# History storage dependencies for PR #234

This is a code dependency audit of the PR branch. It is not evidence that the
production documents are duplicates. The complete database audits produce that
separate evidence, including mismatches and missing records.

The [current production handoff](database_optimization_phase2_production.md)
tracks rollout and execution status. The [complete restoration repository
audit](evidence/pr234/restore_repository_audit_20261211.json), measured on
11 December 2026 at 19:45:24 UTC, now covers all seven arrays and all individual
documents in those namespaces: 87,669 aggregate elements are all `legacy_only`,
and 509,207 individual documents were validated. The arrays must remain; their
removal is not part of this optimization.

## Required data and sources

| Store | Writers | Consumers and retained meaning | Safe storage change |
| --- | --- | --- | --- |
| `repositories/strategy_runs/items/` | `ParallelStrategyService.evaluate_snapshot` publishes the completed run atomically through `StrategyRunRepository` | `recent_runs`, the strategy versions page, evaluation export and the exact NOK preparation input; includes the **ordered, complete** decisions observed by that run | Replace embedded decisions with immutable content-addressed versions, retaining original order and every historical version |
| `repositories/strategy_decisions/items/` | The same atomic strategy publication; standalone `StrategyDecisionRepository.upsert` | `recent_decisions`, strategy versions page, evaluation and technical-quality exports; individual IDs can be updated independently | Keep each individually addressable record; share an immutable exact version with the run only when the decoded value agrees |
| `autonomi_core/learning_reporting/results/` | `save_canonical_result` after the final integrity checks in `market_intelligence` | The immutable domain result immediately supplies main/technical PDF generation, archived reports, descriptive historical learning, notification content and canonical Top Picks; `load_canonical_result` is the explicit historical read API | Store its payload once as an immutable version and reference matching fields from the delivery run. Keep every changed delivery field inline. Lossless compact encoding remains available for independent older results |
| `autonomous_portfolio/nok_preparation/` | `autonomy_nok_companion.prepare` under an atomic mutation | Exact enriched candidates, strategy settings, pre-execution portfolio, market snapshot and parallel run; `production_routing.autonomy` reuses it after a completed financial run; `learning_prospective` records its key in Learning 2.0 observations | Reference existing immutable market snapshots and strategy-run versions only after full-value checksum equality; retain all independent candidates, settings, portfolio and source hash |
| `autonomous_portfolio/nok_learning_receipts/` | `autonomy_nok_companion.complete` | Independent notional learning portfolio, decisions, trades, observations, performance and idempotent completion. It links back to the preparation using `experiment_source` | Lossless encoding only; these values are not interchangeable with the authoritative NOK financial account |

The seven legacy repository arrays remain fallback/discovery inputs. A matching
ID is insufficient to retire them: contents, legacy-only versions, index
coverage, list order, pagination and export behavior all need validation.

## Why the stores grow

`StrategyRunResult.to_dict` serializes every `StrategyDecision` inside the run,
and the publisher also stores every decision as an individually addressable
record. A technical-quality decision can itself contain the full
`technical_quality_result` and additional projected quality diagnostic fields.
Those fields are used by evaluation exports; equal-looking names do not justify
dropping them. The existing shared-reference writer serializes one immutable
decision version and references it from both the run and the individual key.
Its scoped flag is `STORAGE_STRATEGY_REFERENCES_ENABLED`.

The canonical reporting layer copies the entire analysis payload before delivery
metadata is added. `market_intelligence` then continues updating the separate
delivery run with persistence, historical-learning and notification receipts,
and can also refresh portfolio-assessment values. Both documents are useful,
but their matching fields can be identified only by comparing complete values.
The full audit reports each field's identical, different and missing counts and
serialized value bytes across **all** canonical result rows. These are logical
overlap bytes, not an allocated-storage saving.

`STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED=true` enables the new writer only
after compatible readers are deployed. It publishes the immutable payload and
canonical result in one transaction, so a failed insert leaves neither a broken
reference nor an orphan new source. Later delivery writes reuse only matching
large fields. Gate, revision, notification and persistence semantics remain
unchanged. Retention's bounded SQL inventory reads inline wrapper metadata and
recognizes a shared report document without loading the entire analysis.
Turning off the writer flag preserves readers for already published references.

NOK preparation deliberately captures the exact retry input. Its market snapshot
is already immutable in `MarketSnapshotRepository`; the strategy run can be
shared only through its immutable content-addressed version, because the
individually keyed run can later change. The reference migration therefore
creates no new domain copies and requires both target equality and smaller
native PostgreSQL value size. It never treats a matching run ID as proof.

## Complete inventory and guarded migration

```sh
python tools/audit_history_storage.py --isolated-restore all
```

The audit covers every row in the three history scopes in repeatable-read
snapshots. It records row counts, complete wire/native-value totals, field
breakdowns, a deterministic coverage digest, canonical checksum validation and
every relevant cross-store comparison. `--document-receipts` emits per-document
hash evidence without payloads. The decoded sizes of all loaded dependencies
also share one budget, so many individually small targets cannot bypass the
memory limit. An oversized source or dependency is explicitly
incomplete and causes a nonzero exit code. Missing, conflicting or invalid data
is retained.

`tools/nok_preparation_maintenance_worker.py` migrates at most three preparation
documents per invocation. It defaults to `dry-run`; `NOK_REFERENCES_MODE=apply`
requires the exact `NOK_REFERENCES_APPROVAL` manifest. Continue from the returned
`next` key using `NOK_REFERENCES_AFTER` until `complete` is true, accounting for
unchanged as well as changed documents. Apply rechecks and locks the source and
its complete reference dependencies in the transaction, verifies the decoded
preparation hash, verifies an actual native-value reduction and writes its
receipt atomically. The source's original field order and plain/compact format
are recorded only after byte-exact restoration is proven. `dry-restore` and
`restore` use `NOK_REFERENCES_RECEIPT`; restore requires its own approved
manifest and refuses a newer source write. The receipt path binds its original
manifest and source identity. Immutable targets remain available
for other dependents. Receipts use unique manifest paths.

`tools/canonical_report_maintenance_worker.py` handles one complete historical
canonical/delivery pair selected by `CANONICAL_REPORT_NAME`. It uses
`CANONICAL_REPORT_MODE` and `CANONICAL_REPORT_APPROVAL`, defaulting to a dry run.
It retains the original bytes of both views through a verified reconstruction
recipe and replaces only matching large fields. Source rows and existing target
versions are locked and revalidated. The transaction must decrease measured
native values after an additional receipt and new-row reserve; otherwise the
entire change rolls back. Recovery uses `CANONICAL_REPORT_RECEIPT` in
`dry-restore`/`restore` mode and preserves newer delivery updates.

These migrations change storage representation, not domain history. A verified
Render restore remains the independent recovery path.

The compact-history worker now classifies every scanned row, including already
compact, small, oversized, invalid-scope and insufficient-saving records. Its
manifest is bound to the scope, operation and resume interval. Its receipts
use unique manifest paths and record measured native value bytes before and
after. All three migrations reserve receipt and row/index overhead before
accepting a candidate and subtract the measured receipt value size from their
reported native saving. Neither a successful
representation migration nor these value-byte counters prove a reduction of
`pg_database_size`; the physical rewrite and production measurement are separate.

The full execution wrapper stores a closed plan for each scope under an
immutable manifest. Production execution requires that reviewed manifest, the
same database identity and the same deployed commit. It replays original child
approvals and checks source hashes; it never promotes a fresh dry run into an
approval. A stopped or ambiguous operation requires receipt reconciliation and
a newly reviewed remaining plan. Run strategy version sharing before the NOK
migration, and perform the remaining lossless compact migration after sharing.

## Preservation checks

All Learning 2.0 namespaces, authoritative orders/fills/trades, strategy parameter
history, and active restart journals remain outside these migration scopes.
The preparations linked from prospective observations retain the same key and
decoded value. Learning receipts retain the same run/period identities and
idempotency behavior.

The old count-of-ten rule for `autonomi_core/learning_reporting/` is removed.
Canonical results/index and `controlled_learning/v2/` are now permanently
protected from broad legacy retention, independently of the safe-maintenance
flag. The delivery and diagnostic retention counts are unchanged. Tests exercise
both flag values and an explicitly injected broad parent prefix, so a legacy
configuration cannot accidentally re-enable deletion of these histories.
