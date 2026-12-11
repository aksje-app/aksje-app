# Database optimization phase 2: historical investigation

[Issue #233](https://github.com/aksje-app/aksje-app/issues/233)

## Superseded operational guidance

This document preserves the initial 11 December 2026 investigation, including
the explicitly timed **18:25 UTC** inventory and later draft execution notes.
Use [the current PR #234 production handoff](database_optimization_phase2_production.md)
for rollout, approved migration, physical rewrite, production verification and
temporary-database cleanup. Earlier sample estimates and execution restrictions
below are historical context, not current evidence of completed work.

The full isolated-restore comparison measured at **19:45:24 UTC** subsequently
audited all seven repository arrays: **87,669 aggregate elements are all
legacy-only, and 509,207 individual documents were validated**. All seven
arrays must remain. The later physical baseline is **3,905,517,247 bytes**;
no phase 2 production physical reduction is documented at this handoff.
See the [complete audit evidence](evidence/pr234/restore_repository_audit_20261211.json).

## Baseline and storage paths

Read-only inventory at 18:25 UTC on 11 December 2026. Sizes are decimal bytes.

| Measurement | Bytes |
| --- | ---: |
| Allocated PostgreSQL database | 3,905,672,895 |
| Live key-value JSON text | 6,249,037,921 |
| Live JSONL text | 189,820,526 |
| Seven repository fallback arrays, live JSON text | 545,757,157 |
| Autonomi canonical result documents, live JSON text | 951,870,015 |
| Autonomi canonical result values, PostgreSQL stored size | 276,745,703 |
| NOK preparations, live JSON text | 745,333,675 |
| NOK preparation values, PostgreSQL stored size | 230,363,789 |
| NOK learning receipts, live JSON text | 88,019,868 |
| NOK learning receipt values, PostgreSQL stored size | 15,889,654 |
| Active NOK restart namespace, live JSON text | 178,460,813 |

The repository strategy run embeds its decisions in addition to the item records. Legacy aggregate arrays predate indexed individual writes and remain fallback inputs to get, list and ordered export paths. A matching ID is insufficient proof of a duplicate. The report engine writes an immutable full analysis and a delivery run with delivery state. In an afternoon sample the automation chain, trend discovery and change fields alone matched across both views, while similarly named candidate and report fields differed. NOK preparation stores the exact enriched input for retries and includes a market snapshot and strategy run already recorded by their own repositories. Learning receipts retain idempotency and independent learning portfolio results.

The new scoped reference flag, `STORAGE_STRATEGY_REFERENCES_ENABLED=true`, uses the existing atomic strategy publisher and checksum-validated NOK readers. An immutable check uses the exact data to build each reference. The existing global reference flag retains its behavior. Roll out the scoped flag after the Release gate and measure report latency and storage per completed cycle before expanding it. The three large result/receipt stores also support a lossless wire format. `STORAGE_COMPACT_HISTORY_ENABLED=true` controls new PostgreSQL writes. Legacy plain documents remain readable. Compression is bounded, skips small inputs and requires a 25% wire-byte gain. The original byte order, UTF-8, JSON field order and signatures survive decompression. Read-only operator tooling uses the same checksum decoder.

## Historical draft: production preflight and migration

1. Record active routes, Learning 2.0 intake and evidence status, mandatory report delivery receipts, physical relation sizes and logical text bytes. Keep the #232 FX retention worker running.
2. Run the read-only comparison directly on the verified production database, one aggregate per invocation. Complete all seven comparisons and review discovery, order and fallback consumers before deleting redundant records. The comparison itself performs no deletion.
3. Deploy compatible readers on every service before writing compressed rows. Run `tools/compact_history_worker.py` separately from report execution, in dry-run mode by default. The worker observes the report advisory lock without acquiring it. A maintenance lock serializes batches. Each batch covers up to six documents and has short SQL, CPU, wall-time and address-space budgets.
4. Set `COMPACT_HISTORY_SCOPE` to one of the three allowlisted prefixes and use `COMPACT_HISTORY_AFTER` from the preceding result to resume. Dry run records the document names, original digests, logical byte estimates, old native value sizes, and a manifest. An apply run requires `COMPACT_HISTORY_MODE=apply` and the identical `COMPACT_HISTORY_APPROVAL`. Changes in source rows or a concurrent lock abort the transaction. Each successful row is an UPDATE with its original timestamp. Read-back verifies the wire payload and an actual decrease in PostgreSQL value bytes. The database records a recovery digest per migration and the original byte sequence remains recoverable from the checksummed envelope.
5. Resume only after observing reports and protected state. Measure changes in stored live values separately from change in allocated PostgreSQL storage. Use the dedicated cron for reviewed batches and suspend it when finished.

## Historical draft: rollback and protected state

Disable both writer flags. Keep compatible readers available while restoring. Use `COMPACT_HISTORY_MODE=dry-restore` and approve its manifest in `restore` mode for exact byte recovery. Resume until all three prefixes have been checked. Run repository/replay and report-delivery checks again before deploying a reader without the format. A successful restore is tested on isolated PostgreSQL. This is separate from verifying a Render recovery restore. Scoped references use the existing strategy reader and can be read when their writer flag is off.

The December 11 Learning 1.0 receipt recorded 291 frames and 261,057,287 original bytes. The index held no frame references after the purge. The old backfill receipt is audit metadata and still lists previously processed IDs. Replay and staging use separate authoritative inputs and the staged audit also retains its independent legacy-frame fallback. Keep that fallback. Learning 2.0 uses its own intake journal and state. Active restart journals and signed or authoritative trading records are excluded. The observed restart namespace was the active NOK period, with no separately classified old restart namespace in inventory. Existing diagnostics retention owns simulation pointer duplicate handling and the 24-hour FX policy.

## Historical sample: capacity and growth

The preflight sample implies about 40 MB/day of new raw text from the three large scoped stores, across their observed date ranges. Measure actual growth from an equivalent production period after rollout, using the sum of stored values and a separate allocated-size series. The 523 MB of current native values in those stores is an upper bound on live native savings even if every scoped document were removed. A smaller live value can free TOAST space for reuse after regular vacuum, but does not immediately decrease `pg_database_size`. Getting from 3.906 GB to 2.5 GB requires physically releasing 1.406 GB, beyond the scope of that storage optimization. Use actual post-rewrite production measurements to verify the lower physical target. Do not run a blocking table rewrite in production.

## Historical draft: full comparison on production

The initial plan recorded that complete database copies already existed and
excluded an additional recovery rehearsal. That scope is superseded: the user
subsequently required an isolated Render restoration, which now exists, and the
current handoff requires the complete migration/rewrite trial and verification
before production completion. The earlier direct-production comparison
instructions below are retained for provenance.

Set the production connection on the authorized maintenance runner via its secret configuration. Verify the target database host and resource before use. Schedule the reads outside report and restart activity. Run one key per invocation so each repository can complete independently:

```sh
python tools/audit_repository_duplicates.py --production-read-only repositories/market_snapshots.json
python tools/audit_repository_duplicates.py --production-read-only repositories/strategy_runs.json
python tools/audit_repository_duplicates.py --production-read-only repositories/strategy_decisions.json
python tools/audit_repository_duplicates.py --production-read-only repositories/strategy_orders.json
python tools/audit_repository_duplicates.py --production-read-only repositories/strategy_fills.json
python tools/audit_repository_duplicates.py --production-read-only repositories/strategy_account_snapshots.json
python tools/audit_repository_duplicates.py --production-read-only repositories/activation_analyses.json
```

Each run uses a read-only repeatable snapshot and short statement timeouts. Monitor database load and report latency while it runs. Capture aggregate checksums and compare current source versions again before applying any changes. The existing `--isolated-restore all` invocation remains available for an already accessible independent copy.

The audit covers market snapshots, strategy runs, strategy decisions, orders, fills, account snapshots and activation analyses. Compare the aggregate row count against the sum of classified rows, excluding the repeated-identity count because it overlaps the other classifications. `identical` means the application-resolved JSON values share the canonical checksum. The order digest includes every aggregate element, including malformed identities. Use the digest to verify a replacement ordered representation. Discovery through repository lists and export depends on the index and on the aggregate fallback. Matching content alone cannot establish that discovery, ordering or pagination is preserved. The item-only count measures namespace rows whose keys have no matching aggregate identity. `INCOMPLETE` means an individual document exceeded the configured limit. Increase `--max-item-mib` only after checking available runner memory. Keep space for the largest aggregate in the runner's temporary directory.

Run this inventory outside scheduled report activity before mutation and after the physical rewrite. It covers the complete key-value and event tables and all user tables. Keep the output aggregated before sharing. Namespace totals use live text and PostgreSQL value sizes. The latter exclude row, TOAST-chunk and index overhead.

```sql
BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;

SELECT current_setting('server_version') AS postgres_version,
       pg_database_size(current_database()) AS database_bytes;

SELECT schemaname, relname,
       pg_relation_size(relid) AS heap_bytes,
       pg_indexes_size(relid) AS table_index_bytes,
       pg_total_relation_size(relid) AS total_bytes,
       n_live_tup AS estimated_live_rows,
       n_dead_tup AS estimated_dead_rows
FROM pg_stat_user_tables
ORDER BY total_bytes DESC;

WITH documents AS (
    SELECT 'kv' AS store, name, octet_length(payload) AS wire_bytes,
           pg_column_size(payload) AS value_bytes FROM app_kv_store
    UNION ALL
    SELECT 'jsonl', name, octet_length(payload), pg_column_size(payload)
    FROM app_jsonl_store
)
SELECT store, split_part(name, '/', 1) AS domain,
       regexp_replace(split_part(name, '/', 2), '\.jsonl?$', '') AS namespace,
       count(*) AS rows,
       sum(wire_bytes) AS wire_bytes, sum(value_bytes) AS native_value_bytes,
       max(wire_bytes) AS max_document_bytes
FROM documents
GROUP BY 1, 2, 3
ORDER BY native_value_bytes DESC;

COMMIT;
```

Run the existing compaction worker in reviewed production batches for every allowed scope. Set `COMPACT_HISTORY_AFTER` to each successful batch's `next` value until `complete` is true. Include unchanged documents and all receipts in coverage totals. Compare the aggregate archive and individual rows through get, list, pagination and evaluation-export entry points before proposing aggregate retirement. Verify restart and signed journal reads and confirm Learning 2.0 intake, shadow, evidence and authorization state before and after. Keep the source of each report value required for Top Picks, report output and historical comparison. Keep the NOK preparation's exact retry inputs, the independent learning receipt, and decision fields that differ from an embedded version.

## Historical draft: physical rewrite and production measurement

- Standard `VACUUM` generally makes pages reusable within a table. A successful manifest reduces live value bytes. The production target uses the separate measurement `pg_database_size(current_database())`. Track Render volume usage and WAL alongside it. Render provisioned capacity is accounted for separately.
- Render supports [`pg_repack`](https://render.com/docs/postgresql-pg-repack) on PostgreSQL 16 or later where the extension is available. Verify extension and client versions, key eligibility and direct access. Plan one production table at a time using a matching client with `--no-superuser-check`, `--no-kill-backend` and a bounded `--wait-timeout`. Start with one job. The rewrite adds I/O, CPU, WAL and writes to a change-log table. The utility takes brief exclusive locks at setup and swap and a weaker lock between them. Record wall time, peak disk and WAL, CPU and I/O during the operation. Stop if measured operating headroom or the maintenance window is insufficient.
- Render requires free disk greater than twice the tables and indexes being rewritten. Use twice the largest selected relation's total size as the minimum for a single-table run and reserve additional headroom for concurrent writes, WAL and operating margin. For an illustrative whole-target upper envelope of 3.906 GB, twice that is 7.812 GB free before any reserve. Use actual Render free bytes and measured per-table peaks for the production decision. A volume expansion is permanent for the instance.
- A cutover to a rebuilt database would require a consistent catch-up of every write or a validated write pause across web, report jobs and other writers. The current plan prioritizes in-place compaction with measured disk headroom. Keep production `VACUUM FULL` and `CLUSTER` out of the runbook because they hold an exclusive lock for the rewrite duration.
- The recorded baseline requires releasing more than 1,405,672,895 bytes to be below 2.5 decimal GB. The known 522,999,146 native bytes in the three scoped stores are their entire live values. An estimate for the full target requires a measured rewrite of the entire candidate dataset and a fresh inventory of the remaining relations. Record production before and after bytes, protected-state checks, the first ordinary report receipts and the active simulation restart check. Close any dedicated maintenance job after production verification.
