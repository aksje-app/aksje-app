# Database optimization phase 2

[Issue #233](https://github.com/aksje-app/aksje-app/issues/233)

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

## Production preflight and migration

1. Record active routes, Learning 2.0 intake and evidence status, mandatory report delivery receipts, physical relation sizes, logical text bytes and vault/recovery-point metadata. Keep the #232 FX retention worker running.
2. Use a Render recovery point on a separate database to verify recovery. Run `python tools/audit_repository_duplicates.py --isolated-restore all` against that restore. It reads all seven arrays and their individual rows in one repeatable, read-only snapshot. It reports missing, changed and repeated IDs, an order hash, and matches missing from the repository index. A missing aggregate or an item exceeding the audit memory budget returns a nonzero exit code. Review completeness, ordering and all fallback consumers before proposing any deletion. This migration authorizes no deletion of an array.
3. Deploy compatible readers on every service before writing compressed rows. Run `tools/compact_history_worker.py` separately from report execution, in dry-run mode by default. The worker observes the report advisory lock without acquiring it. A maintenance lock serializes batches. Each batch covers up to six documents and has short SQL, CPU, wall-time and address-space budgets.
4. Set `COMPACT_HISTORY_SCOPE` to one of the three allowlisted prefixes and use `COMPACT_HISTORY_AFTER` from the preceding result to resume. Dry run records the document names, original digests, logical byte estimates, old native value sizes, and a manifest. An apply run requires `COMPACT_HISTORY_MODE=apply` and the identical `COMPACT_HISTORY_APPROVAL`. Changes in source rows or a concurrent lock abort the transaction. Each successful row is an UPDATE with its original timestamp. Read-back verifies the wire payload and an actual decrease in PostgreSQL value bytes. The database records a recovery digest per migration and the original byte sequence remains recoverable from the checksummed envelope.
5. Resume only after observing reports and protected state. Measure changes in stored live values separately from change in allocated PostgreSQL storage. Use the dedicated cron for reviewed batches and suspend it when finished.

## Rollback and protected state

Disable both writer flags. Keep compatible readers available while restoring. Use `COMPACT_HISTORY_MODE=dry-restore` and approve its manifest in `restore` mode for exact byte recovery. Resume until all three prefixes have been checked. Run repository/replay and report-delivery checks again before deploying a reader without the format. A successful restore is tested on isolated PostgreSQL. This is separate from verifying a Render recovery restore. Scoped references use the existing strategy reader and can be read when their writer flag is off.

The December 11 Learning 1.0 receipt recorded 291 frames and 261,057,287 original bytes. The index held no frame references after the purge. The old backfill receipt is audit metadata and still lists previously processed IDs. Replay and staging use separate authoritative inputs and the staged audit also retains its independent legacy-frame fallback. Keep that fallback. Learning 2.0 uses its own intake journal and state. Active restart journals and signed or authoritative trading records are excluded. The observed restart namespace was the active NOK period, with no separately classified old restart namespace in inventory. Existing diagnostics retention owns simulation pointer duplicate handling and the 24-hour FX policy.

## Capacity and growth

The preflight sample implies about 40 MB/day of new raw text from the three large scoped stores, across their observed date ranges. Measure actual growth from an equivalent production period after rollout, using the sum of stored values and a separate allocated-size series. The 523 MB of current native values in those stores is an upper bound on live native savings even if every scoped document were removed. A smaller live value can free TOAST space for reuse after regular vacuum, but does not immediately decrease `pg_database_size`. Getting from 3.906 GB to 2.5 GB requires physically releasing 1.406 GB, beyond the scope of that storage optimization. Validate a restored copy and a supported online cutover, with report delivery and rollback drills, before claiming the lower physical target. Do not run a blocking table rewrite in production.

## Isolated Render recovery and full coverage

In Render, open the verified production PostgreSQL resource and select **Recovery → Point-in-Time Recovery → Restore database**. Use an available timestamp at least ten minutes in the past. Select **No** for **Copy Existing Settings**, then **Customize Recovery** to place the new instance in an isolated audit environment with no production services. Render copies the source's external IP allowlist. Disable external access on the recovery instance and use its private connection from the dedicated audit runner in the same isolated environment. Record the recovery resource ID and timestamp when its state is **Available**. Use the audit instance's connection via the runner's secret configuration. The runner needs neither production credentials nor report, broker or notification secrets. Confirm the database host against the recovery resource before running the audit.

The audit covers market snapshots, strategy runs, strategy decisions, orders, fills, account snapshots and activation analyses. Compare the aggregate row count against the sum of classified rows, excluding the repeated-identity count because it overlaps the other classifications. `identical` means the application-resolved JSON values share the canonical checksum. The order digest includes every aggregate element, including malformed identities. Use the digest to verify a replacement ordered representation. Discovery through repository lists and export depends on the index and on the aggregate fallback. Matching content alone cannot establish that discovery, ordering or pagination is preserved. The item-only count measures namespace rows whose keys have no matching aggregate identity. `INCOMPLETE` means an individual document exceeded the configured limit. Increase `--max-item-mib` only after checking available runner memory. Keep space for the largest aggregate in the runner's temporary directory.

Run this inventory on the quiet restore before mutation and after a measured rewrite. It covers the complete key-value and event tables and all user tables. Keep the output aggregated before sharing. Namespace totals use live text and PostgreSQL value sizes. The latter exclude row, TOAST-chunk and index overhead.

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

Run the existing compaction worker on the isolated copy for every allowed scope. Set `COMPACT_HISTORY_AFTER` to each successful batch's `next` value until `complete` is true. Include unchanged documents and all receipts in coverage totals. Compare the aggregate archive and individual rows through get, list, pagination and evaluation-export entry points before proposing aggregate retirement. Verify restart and signed journal reads and confirm Learning 2.0 intake, shadow, evidence and authorization state before and after. Keep the source of each report value required for Top Picks, report output and historical comparison. Keep the NOK preparation's exact retry inputs, the independent learning receipt, and decision fields that differ from an embedded version.

## Physical rewrite rehearsal and production measurement

- Standard `VACUUM` generally makes pages reusable within a table. A successful manifest reduces live value bytes. The production target uses the separate measurement `pg_database_size(current_database())`. Track Render volume usage and WAL alongside it. Render provisioned capacity is accounted for separately.
- Render supports [`pg_repack`](https://render.com/docs/postgresql-pg-repack) on PostgreSQL 16 or later where the extension is available. Verify extension and client versions, key eligibility and direct access. Rehearse one table at a time on the isolated copy using a matching client with `--no-superuser-check`, `--no-kill-backend` and a bounded `--wait-timeout`. Start with one job. The rewrite adds I/O, CPU, WAL and writes to a change-log table. The utility takes brief exclusive locks at setup and swap and a weaker lock between them. Record wall time, peak disk and WAL, CPU and I/O during rehearsal. Stop if measured operating headroom or the maintenance window is insufficient.
- Render requires free disk greater than twice the tables and indexes being rewritten. Use twice the largest selected relation's total size as the minimum for a single-table run and reserve additional headroom for concurrent writes, WAL and operating margin. For an illustrative whole-target upper envelope of 3.906 GB, twice that is 7.812 GB free before any reserve. Use actual Render free bytes and measured per-table peaks for the production decision. A volume expansion is permanent for the instance.
- On the isolated copy, a logical dump restored into an empty database also measures the size of freshly built tables and indexes. Capture duration, temporary storage, restore CPU and WAL and verify object and data parity. A production cutover to a rebuilt database additionally requires a consistent catch-up of every write or a tested write pause across web, report jobs and other writers. Test connection switching and rollback including writes made after cutover. Keep production `VACUUM FULL` and `CLUSTER` out of the runbook because they hold an exclusive lock for the rewrite duration.
- The recorded baseline requires releasing more than 1,405,672,895 bytes to be below 2.5 decimal GB. The known 522,999,146 native bytes in the three scoped stores are their entire live values. An estimate for the full target requires a measured rewrite of the entire candidate dataset and a fresh inventory of the remaining relations. Record production before and after bytes, protected-state checks, the first ordinary report receipts and the active simulation restart check. Remove the temporary restore only after the production evidence and recovery verification are approved.
