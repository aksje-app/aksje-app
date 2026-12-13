# PR #234: production database optimization handoff

## Database maintenance 3.0

Open **Innstillinger → System/admin → Vis databasevedlikehold** as an administrator. The page shows the current PostgreSQL size, up to 14 days of six-hour samples, changes per table, and the latest attempts and successful runs for the diagnostic and compaction jobs. Render's disk metric remains the source for volume usage and free space because it also includes WAL and cluster files.

The **Oversikt**, **Jobber** and **Tabeller** tabs separate physical size from the job results. The production view shows the measured cutover reduction and the size change since that measurement. Job receipts retain the last 32 attempts per job with mode, result and error type, and the dashboard shows the most recent 12 per job. The table view shows indexes and TOAST alongside total physical size.

The existing history job runs at 04:17 UTC. In scheduled mode, it resumes from its last completed batch. Automatic apply is limited to Learning Reporting results, up to six documents and 32 MiB of candidate input per run. The existing manifest, byte-exact restore, row locks and net storage checks also apply to scheduled runs. Disable `COMPACT_HISTORY_AUTO_APPLY` to keep running the audit and advancing its separate observation cursor.

Deploy compatible readers before enabling the scheduled writer. Synchronize the existing history and diagnostic jobs to deploy the workers that record the dashboard data. An empty history is expected until the first successful diagnostic job. Payload savings are recorded separately from physical database growth. Any full physical rewrite continues through the reviewed maintenance procedure in [storage_repack.md](storage_repack.md).

Updated 11 December 2026. This is the current operational handoff for
[PR #234](https://github.com/aksje-app/aksje-app/pull/234). It supersedes the
execution guidance in the [earlier phase 2 investigation](database_optimization_phase_2.md).
Timestamps in evidence files are UTC. Sizes below are exact bytes unless a
decimal GB or binary MiB unit is explicitly shown.

## Current findings and completion status

**Keep all seven legacy repository arrays.** The complete comparison on the
isolated production restoration audited **87,669 aggregate elements and
509,207 individual documents**. All seven results are `AUDITED`; every aggregate
element is `legacy_only`. These arrays contain history that is absent from the
individual namespaces, so deleting them as duplicates would lose data. Their
discovery and ordering behavior also remains required. The evidence is the
[complete restoration repository audit](evidence/pr234/restore_repository_audit_20261211.json),
not a sample or an inference from matching names.

**The current physical baseline is 3,905,517,247 bytes (3.905517247 GB), observed
for both the restoration and production. No phase 2 physical reduction in
production is documented at this handoff.** A passing dry run, a lower live-value
total or a clone result must not be reported as a production disk saving.

| Evidence or gate | Recorded status | Meaning and next action |
| --- | --- | --- |
| Render production restoration | Restored to `2026-12-11T19:22:52Z`; repository audit measured at `2026-12-11T19:45:24Z` | Independent isolated copy exists for the full migration and rewrite trial |
| Seven-array comparison | 7/7 `AUDITED`; 87,669 aggregate elements; 509,207 individual documents | Preserve every array; use the recorded content and order hashes in later verification |
| Physical baseline | 3,905,517,247 bytes on clone and production | Baseline only; production after-measurement remains required |
| Later production namespace inventory | 834,647 rows across 616 namespaces | Complete namespace sizing at that later production observation; retain its exact run receipt and timestamp |
| Clone namespace inventory | 834,646 rows | Different observation from the later live production inventory; do not treat the one-row difference as a migration result |
| Complete payload, reference and history validation | Separate `audit-full` and `audit-history` receipts required | Namespace counting alone does not prove that every JSON document or reference is valid |
| Full clone representation migration and physical rewrite | Not recorded as complete here | Record every reviewed plan, application receipt, preservation check and rewrite result |
| Production migration, physical reduction and ordinary report verification | Not recorded as complete here | Fill the production result register below from actual execution |
| Temporary database cleanup | Pending successful production execution and verification | Remove the specific isolated resource only after the cleanup gates below |

The production/clone inventory counts and production baseline in this table
are the operator's 11 December handoff observations. The checked-in repository
audit independently records the clone baseline and the full seven-array
comparison. Attach the corresponding production inventory and later full-audit
receipts as they become available; do not replace missing evidence with a
success label.

### Complete comparison of all seven arrays

| Repository | Aggregate elements, all `legacy_only` | Individual documents, all validated | Aggregate JSON bytes | Aggregate native value bytes |
| --- | ---: | ---: | ---: | ---: |
| Activation analyses | 332 | 42 | 28,922,387 | 2,438,654 |
| Market snapshots | 136 | 1,473 | 162,212,873 | 50,252,522 |
| Strategy account snapshots | 534 | 1,336 | 35,069,633 | 6,911,831 |
| Strategy decisions | 27,689 | 204,740 | 134,572,351 | 27,220,581 |
| Strategy fills | 29,353 | 150,157 | 14,652,292 | 2,162,805 |
| Strategy orders | 29,416 | 150,158 | 39,622,576 | 4,486,291 |
| Strategy runs | 209 | 1,301 | 130,705,045 | 26,465,956 |
| **Total** | **87,669** | **509,207** | **545,757,157** | **119,938,640** |

The individual documents total 2,966,380,728 JSON bytes and 1,011,258,451 native
value bytes. Every individual key in these seven namespaces is also outside
the corresponding aggregate identity set. These are two required historical
populations. `legacy_only` does not authorize removal of similar-looking fields
elsewhere. The audit also reports zero invalid index entries and zero identical
aggregate IDs outside the index. Its aggregate hashes, order hashes and
individual-content hashes are preserved in the evidence file.

The complete comparison took 517.061 seconds and recorded peak runner RSS of
558,212 KiB (545.13 MiB). A 512 MiB runner is insufficient for that observed
workload. This memory measurement belongs to the audit process, not the managed
PostgreSQL server, and does not establish production rewrite resource usage.

## What causes the large stores, and what may change

The [consumer and dependency map](history_storage_consumers.md) identifies the
writers, readers and historical meaning for each store. The full repository
audit now confirms these particular size contributors:

| Store | Full-audit finding or required meaning | Permitted optimization |
| --- | --- | --- |
| Strategy Runs | Embedded `decisions` account for 1,048,553,475 serialized field-value bytes across all 1,301 individual runs | Share exact immutable decision versions while retaining each run's complete ordered decisions and original reconstruction recipe |
| Strategy Decisions | `metadata` accounts for 837,567,020 serialized field-value bytes; 818,960 exact mirrored fields total 199,330,674 logical value bytes | Use only checksum-proven reference/projection transformations; retain individually addressable decisions and all differing historical versions |
| Learning Reporting | Canonical result is the immutable analysis; the delivery run can have different candidates, assessment, notification and persistence state | Publish one immutable canonical payload and share only proven equal large delivery fields; retain all differing fields and canonical history |
| NOK Preparation | Exact retry input, including settings, candidates, source hash, portfolio, snapshot and run | Reference existing identical immutable snapshots/run versions; preserve independent inputs and Learning 2.0 links |
| NOK Learning Receipts | Independent learning portfolio, observations and idempotent completion | Lossless representation change only; retain the full decoded receipt and identities |
| Seven legacy arrays | All aggregate elements are absent from individual namespaces | Preserve the complete arrays and their order; no aggregate deletion in this plan |

The mirror and field totals are **logical overlap**, not additive physical
savings. PostgreSQL already compresses many values, and fields can overlap with
other reported structures. Only measured native totals and a completed physical
rewrite can establish the actual reduction.

## Readers, writers and configuration rollout

Use the reviewed PR commit that passed the Release gate. Record the deployed
commit for every database consumer before enabling a new representation.
Blueprint definitions are an inventory starting point; verify the actual live
Render services as well.

| Service or operator | Required deployment check |
| --- | --- |
| `aksje-app` web service | Updated `StorageService`, shared-reference readers, compact decoder, report retention and immutable canonical publication |
| `aksje-app-report-scheduler` | Same reviewed commit and compatible readers/writers for strategy publication, canonical/delivery reports and NOK preparation |
| `aksje-app-learning` | Explicit deployment required: its blueprint has automatic deploy off; preserve its existing Learning 2.0 mode and authorization configuration |
| Diagnostic-retention and compact-history jobs | Explicit deployment/version check; ensure no older job bypasses the new representation/retention behavior; schedule maintenance deliberately |
| Full audit, migration and repack operators | Pin the reviewed code/image; use the matching decoder and exact database identity; do not run from an older local checkout |
| Any additional background worker or administrative tool | Confirm its actual deployed commit and its use of compatible readers before enabling writes |

Deploy compatible readers throughout the fleet before enabling the writer
flags. Keep those readers after disabling a flag or rolling back writes: turning
a writer flag off does not convert existing stored references back to plain
documents.

| Setting | Controlled behavior and rollout action |
| --- | --- |
| `STORAGE_STRATEGY_REFERENCES_ENABLED=true` | Enables the scoped strategy publisher and NOK preparation reuse of existing immutable snapshots/run versions |
| `STORAGE_CANONICAL_REPORT_REFERENCES_ENABLED=true` | Enables atomic shared canonical payload publication and sharing of equal large delivery fields |
| `STORAGE_COMPACT_HISTORY_ENABLED=true` | Enables bounded lossless encoding for eligible new history writes and canonical shared payloads; unsupported or unprofitable values remain plain |
| `STORAGE_SHARED_REFERENCES_ENABLED` | Existing broader behavior; record its actual value and avoid changing its scope incidentally. A true value also enables strategy references, so disabling only the scoped strategy flag is not a complete writer rollback |
| `ALLOW_LOCAL_STORAGE_FALLBACK=false` | Required for authoritative PostgreSQL audit and maintenance; no silent local fallback |
| `STORAGE_SAFE_MAINTENANCE_APPLY`, `REPORT_RUN_RETENTION_ENABLED`, diagnostic settings | Record existing values; preserve the established delivery/diagnostic policy. Canonical history and `controlled_learning/v2/` protection is permanent, independent of the safe-maintenance flag |
| Learning 2.0 mode, intake/evidence controls and NOK approval settings | Preserve existing configuration; this storage work does not authorize a learning or trading policy change |

The delivery/diagnostic count limits remain 15 report runs, 30 summaries and
180 run traces where those existing legacy limits apply. Canonical result/index
history is no longer subject to the old count-of-ten rule. Immutable
`storage_shared/v1/` sources remain available for existing dependents; do not
garbage-collect them during this migration.

## Isolated trial and production execution

### 1. Establish the exact target and finish all audits

The authorized workspace is **My Workspace (`dag.borch@tanabygg.no`)**. The
temporary resource is `dpg-dce4uqff3r2c738j9p20-a`, named
`aksje-pr234-isolated-20261211`. Production is the separately registered
`dpg-d7p6hvn7f7vs73dlgd40-a` / `aksje_paper_db`. Confirm the current resource IDs
and connection details in Render before execution; a clone must never be
labelled as production or inherit production job schedules.

Credentials belong in the runner's Render secret configuration. If a connection
must be entered manually, open the exact database's **Connections** section and
copy its direct connection URL into that runner's `DATABASE_URL` secret. Set
`PHASE2_EXPECTED_HOST` and `PHASE2_EXPECTED_DATABASE` to the URL's actual host and
database. Do not paste credentials into chat, logs, repository files or command
arguments. The existing restored database removes the need to request another
restore solely for access.

Run `python tools/phase2_storage_worker.py` as a dedicated job with:

| Variable | Isolated trial | Production |
| --- | --- | --- |
| `PHASE2_TARGET` | `isolated-restore` | `production-read-only` for audits; `production-maintenance` for stored plans and execution |
| `PHASE2_EXPECTED_HOST` / `PHASE2_EXPECTED_DATABASE` | Exact clone identity | Exact registered production identity |
| `PHASE2_ACTION` | `inventory`, `audit-repositories`, `audit-history`, `audit-full` | Same read-only actions before and after maintenance |
| `PHASE2_SCOPE` | `all` for full repository/history audit, or one explicit supported scope | Same; retain full coverage evidence |

Collect complete results from both storage tables and all required history
scopes. `INCOMPLETE`, checksum failures, oversized documents or missing targets
must remain visible and be resolved or explicitly preserved before the relevant
mutation is approved. No data is deleted to make an audit pass.

### 2. Save and review complete stage plans

After the compatible build is in place, plan each stage against the current
target. `PHASE2_ACTION=plan-storage` writes an immutable maintenance plan; it is
not a domain-data rewrite. Record the plan's full content, SHA-256, database
identity, commit, candidate/preserved counts and expected source hashes. Apply
only the reviewed plan by setting `PHASE2_ACTION=apply-storage` and
`PHASE2_APPROVAL` to that recorded SHA-256. Do not derive an approval from a new
dry run inside the apply job. A clone approval cannot be reused in production.

| Order | `PHASE2_STAGE` | `PHASE2_SCOPE` | Required result |
| --- | --- | --- | --- |
| 1 | `strategy` | `repositories/strategy_runs/items/` | Exact immutable decision/run versions available; all source/order checks preserved |
| 2 | `canonical` | `autonomi_core/learning_reporting/results/` | Exact canonical/delivery sharing where profitable; every differing field retained |
| 3 | `nok` | `autonomous_portfolio/nok_preparation/` | Reuse the existing immutable targets created or confirmed by the earlier stage |
| 4 | `compact` | `autonomi_core/learning_reporting/results/` | Full coverage of remaining eligible documents, including every preserved classification |
| 5 | `compact` | `autonomous_portfolio/nok_preparation/` | Full coverage after reference sharing |
| 6 | `compact` | `autonomous_portfolio/nok_learning_receipts/` | Lossless full-scope treatment of independent learning receipts |

Create each later plan **after** the preceding stage has completed. Earlier
stages change source representations and available immutable targets, so a set
of plans created against the initial state is not interchangeable with the
subsequent state. Standalone decision migrations, if needed, use their separately
reviewed repository plans; the global `strategy` stage currently selects runs.

Every child transaction revalidates source hashes, dependencies, report locks,
read-back reconstruction and actual native saving. The wrapper records progress
and an in-flight marker. A time-budget pause with clean progress can resume its
unchanged reviewed plan. `STOPPED_REVIEW_REQUIRED` needs a new reviewed plan for
the remaining sources. An ambiguous in-flight outcome first needs reconciliation
against durable receipts; do not blindly retry. Never reinterpret a failed
batch as an empty successful batch.

Complete this sequence for the entire restored dataset, not only canary rows.
Include all preserved/skipped classifications and all applied receipts in the
coverage accounting. Re-run complete audits and required functional reads.
Then repeat the reviewed planning/execution process for the live production
state; the restoration's hashes are historical evidence, not current source
approvals.

### 3. Verify preservation and physically rewrite

Before representation changes, capture the full audited dataset and the
protected-state evidence below. For changed rows, use canonical content hashes
and the verified byte-exact reconstruction recipes to prove the original domain
data remains available. An original raw hash cannot equal a deliberately
rewritten storage envelope. For untouched rows, require unchanged raw hashes
within a write-quiet verification window.

After representation changes, take a **new full raw fingerprint** of both
application tables. This becomes the immediate before-state for physical
rewrite. Physical rewrite must preserve every raw row fingerprint, count,
identity and timestamp. The [guarded repack runbook](storage_repack.md) defines
the exact operator, evidence, flags, resource budgets and success statuses.

Use one table at a time and the matching client/extension. The operator checks
fresh Render free-disk evidence, requiring free bytes strictly greater than
twice the selected relation's total size plus the WAL reserve. Database size is
not a free-disk measurement. Record peak disk, WAL, CPU, memory, duration and
locking behavior on the full clone trial before selecting the production
window. Provisioned disk capacity and measured database file size are separate
quantities.

The selected repack invocation uses one job, a five-second lock wait and
`--no-kill-backend`; it must not terminate application backends to acquire a
lock. Do not substitute a production `VACUUM FULL` or `CLUSTER` operation. A
normal `VACUUM` can make space reusable without satisfying the physical target.
Version, extension setup, headroom or lock failures must be resolved before
execution; a dry-run result does not waive those gates.

For the before/after physical fingerprints, pause **all** application and cron
writers that can touch either storage table. Record their prior schedules and
settings, let in-flight report/restart work finish, perform the validated
maintenance, then restore those schedules and verify ordinary processing.
This includes the independently deployed learning and diagnostic jobs. Keep
Learning 2.0 state and its intake journal intact during the temporary pause.
Do not count legitimate concurrent writes as an unchanged fingerprint.

### 4. Required production preservation and functionality evidence

| Check | Required evidence |
| --- | --- |
| Seven aggregate histories | Same aggregate content/order hashes and fallback/list/pagination/export behavior; no array deletion |
| Individual strategy history | Original values and decision ordering reconstruct; standalone decisions and historical versions remain addressable |
| Canonical and delivery reports | Canonical checksums validate; changed delivery fields remain distinct; Top Picks, main/technical output and history reads work |
| NOK preparation and learning receipts | Exact retry input and source hashes survive; independent learning receipt and idempotent replay remain available |
| Learning 2.0 | Intake journal, observations, links to preparations, shadow/evidence status and authorization configuration preserved; processing resumes |
| Authoritative trading/simulation state | Orders, fills, trades, positions, approvals and signed journals preserved; active NOK restart/continuation succeeds |
| Retention and references | No missing immutable target; canonical and Learning 2.0 protection remains active; established delivery/diagnostic behavior remains intact |
| First ordinary post-maintenance report | Successful production run, required delivery receipts, exports and ordinary reader path; record latency and errors |
| Physical result | Same complete raw fingerprints through rewrite, successful changed relation file, strictly lower table and database bytes, and fresh Render disk/WAL observations |

Only the recorded production outcome can close the user request. The repack
operator's `PHYSICAL_REDUCTION_VERIFIED` status is necessary evidence for a
successful physical rewrite; also inspect its complete receipt and the domain
checks above. A clone pass does not substitute for these production checks.

## Target calculation and production result register

The target is **below 2,500,000,000 decimal bytes**. Starting from
3,905,517,247 bytes requires a reduction of at least **1,405,517,248 bytes** to
cross that strict boundary. No defensible final size is calculated by
subtracting JSON text or logical mirror totals from the physical baseline.

Use the full optimized clone's measured post-rewrite relation/database sizes
as the first realistic capacity result. Reconcile the live rows written since
the PITR snapshot, remaining relations, WAL behavior and observed operating
margin before giving a production estimate. Finally replace the estimate with
the measured production result. If safe full optimization remains above the
target, report that measured result and the retained data that prevents further
safe reduction; do not remove required history to force the number.

| Environment and measurement | Bytes/result | Evidence to attach |
| --- | --- | --- |
| Clone physical baseline | 3,905,517,247 | Existing restoration audit |
| Clone after all representation stages | Pending | Applied/preserved counts, receipts and full audit |
| Clone after full physical rewrite | Pending | Repack receipts, raw invariants, disk/WAL/resource peaks |
| Production physical baseline | 3,905,517,247 | Corresponding production inventory receipt |
| Production immediately before approved rewrite | Pending | Fresh inventory, target relation sizes and full fingerprints |
| Production after approved rewrite | Pending | Actual final `pg_database_size`, relation sizes and repack receipts |
| Physically released production bytes | Not yet documented | Comparable before-minus-after measurement; identify any concurrent growth |
| Final target outcome and ordinary production checks | Pending | Measured result and functional evidence |
| Temporary resource deletion | Pending | Exact resource ID, deletion time and verified production configuration |

Keep the 18:25 UTC inventory in the historical investigation attributed to that
observation. Its 3,905,672,895-byte value differs from the later baseline by
155,648 bytes; this difference is **not evidence of phase 2 optimization**. The
earlier small-sample growth and overlap estimates are not full-dataset forecasts.

## Rollback and temporary-resource cleanup

For a writer issue, turn off the relevant new writer flags while keeping
compatible readers. Account for the existing global reference flag when
disabling strategy writes. Do not revert to a reader that cannot decode data
already written. Use the documented per-migration `dry-restore`/`restore` receipt
APIs and separately reviewed recovery manifests for exact original bytes.
Restores refuse newer source writes and retain immutable versions needed by
other rows. Re-run functional and integrity checks. Render recovery remains an
independent fallback; it is not replaced by a local codec test.

After approved production execution, physical measurement, complete
preservation checks and the ordinary report/restart verification:

1. Save the plan/audit/application/repack/verification evidence outside the
   disposable database; remove secrets from any retained artifact.
2. Suspend or remove the one-off migration/repack schedules and clear their
   apply settings. Restore the recorded production schedules and verify their
   target databases. An old approval must not remain an unattended recurring job.
3. Confirm no production service, worker or scheduled job refers to the clone's
   connection URL or resource ID.
4. Under the user's existing cleanup instruction, delete only
   `dpg-dce4uqff3r2c738j9p20-a` (`aksje-pr234-isolated-20261211`) in the authorized
   workspace. If deletion requires the dashboard, use that exact resource's
   delete action after checking its name and ID. Do not delete or replace
   production or an independent production recovery resource.
5. Verify the temporary resource is absent, record the deletion receipt/time,
   and remove any remaining dedicated clone-only runner and secret configuration.

If a specific capability remains unavailable, record the exact resource and
dashboard action the user must perform. Do not claim cleanup, deployment or
physical reduction until its actual result has been observed.
