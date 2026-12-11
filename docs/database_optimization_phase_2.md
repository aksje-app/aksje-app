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
2. Use a Render recovery point on a separate database to verify recovery. Run `tools/audit_repository_duplicates.py --isolated-restore <repository JSON key>` against that restore. It streams one array in bounded chunks and records missing, changed and repeated IDs and an order hash. Review completeness, ordering and all fallback consumers before proposing any deletion. This migration authorizes no deletion of an array.
3. Deploy compatible readers on every service before writing compressed rows. Run `tools/compact_history_worker.py` separately from report execution, in dry-run mode by default. The worker observes the report advisory lock without acquiring it. A maintenance lock serializes batches. Each batch covers up to six documents and has short SQL, CPU, wall-time and address-space budgets.
4. Set `COMPACT_HISTORY_SCOPE` to one of the three allowlisted prefixes and use `COMPACT_HISTORY_AFTER` from the preceding result to resume. Dry run records the document names, original digests, logical byte estimates, old native value sizes, and a manifest. An apply run requires `COMPACT_HISTORY_MODE=apply` and the identical `COMPACT_HISTORY_APPROVAL`. Changes in source rows or a concurrent lock abort the transaction. Each successful row is an UPDATE with its original timestamp. Read-back verifies the wire payload and an actual decrease in PostgreSQL value bytes. The database records a recovery digest per migration and the original byte sequence remains recoverable from the checksummed envelope.
5. Resume only after observing reports and protected state. Measure changes in stored live values separately from change in allocated PostgreSQL storage. Use the dedicated cron for reviewed batches and suspend it when finished.

## Rollback and protected state

Disable both writer flags. Keep compatible readers available while restoring. Use `COMPACT_HISTORY_MODE=dry-restore` and approve its manifest in `restore` mode for exact byte recovery. Resume until all three prefixes have been checked. Run repository/replay and report-delivery checks again before deploying a reader without the format. A successful restore is tested on isolated PostgreSQL. This is separate from verifying a Render recovery restore. Scoped references use the existing strategy reader and can be read when their writer flag is off.

The December 11 Learning 1.0 receipt recorded 291 frames and 261,057,287 original bytes. The index held no frame references after the purge. The old backfill receipt is audit metadata and still lists previously processed IDs. Replay and staging use separate authoritative inputs and the staged audit also retains its independent legacy-frame fallback. Keep that fallback. Learning 2.0 uses its own intake journal and state. Active restart journals and signed or authoritative trading records are excluded. The observed restart namespace was the active NOK period, with no separately classified old restart namespace in inventory. Existing diagnostics retention owns simulation pointer duplicate handling and the 24-hour FX policy.

## Capacity and growth

The preflight sample implies about 40 MB/day of new raw text from the three large scoped stores, across their observed date ranges. Measure actual growth from an equivalent production period after rollout, using the sum of stored values and a separate allocated-size series. The 523 MB of current native values in those stores is an upper bound on live native savings even if every scoped document were removed. A smaller live value can free TOAST space for reuse after regular vacuum, but does not immediately decrease `pg_database_size`. Getting from 3.906 GB to 2.5 GB requires physically releasing 1.406 GB, beyond the scope of that storage optimization. Validate a restored copy and a supported online cutover, with report delivery and rollback drills, before claiming the lower physical target. Do not run a blocking table rewrite in production.
