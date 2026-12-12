# Guarded storage repack operator

Use `Dockerfile.storage-repack` for a dedicated, manually invoked Render job.
It runs `tools/repack_storage.py`, not the application. The image builds the
official PGXN **pg_repack 1.5.3** source and verifies this archive SHA-256:

`00657fbdcbe6c4d9309ea9b8ea723cec09f9db38b0b223e7199f34d68c24d7d3`

Source: <https://api.pgxn.org/dist/pg_repack/1.5.3/pg_repack-1.5.3.zip>
(148,159 bytes, verified 2026-12-11). PostgreSQL 18 client headers are used in a
separate build stage. Runtime contains the client, Python and psycopg2. It does
not start a database server or install extension binaries on Render.

## Target and evidence configuration

All sizes are integer **bytes**. Set credentials in Render secrets, never in a
command or a receipt. One table is repacked per invocation.

| Variable | Required value |
| --- | --- |
| `DATABASE_URL` | Direct PostgreSQL URL, port 5432, with TLS. Never a pool URL. |
| `REPACK_TARGET` | `isolated-restore` or `production` |
| `REPACK_RESOURCE_ID` | Exact target Render Postgres ID, including its actual suffix |
| `REPACK_PRODUCTION_RESOURCE_ID` | Actual production ID; must differ for an isolated target and match for production |
| `REPACK_EXPECTED_HOST` | Exact URL hostname. Its first DNS label must equal the target resource ID. |
| `REPACK_EXPECTED_DATABASE` | Exact database name, checked against URL and connected server |
| `REPACK_TABLE` | Only `app_kv_store` or `app_jsonl_store` |
| `REPACK_ACTION` | `preflight` (default), `setup-extension`, or `apply` |
| `REPACK_EXPECTED_PG_MAJOR` | Actual server major; default `18`, supported operator range 16–18 |
| `REPACK_DISK_EVIDENCE` | JSON object described below |
| `REPACK_AUDIT_EVIDENCE` | JSON object described below |
| `REPACK_COMPATIBILITY_EVIDENCE` | Optional separate complete compatibility certificate; required only for the explicitly acknowledged nonstandard-JSON branch |
| `REPACK_ACCEPT_PREEXISTING_NONSTANDARD_JSON` | Must be exactly `true` to use that separate branch; absent/false preserves the strict standard-JSON gate |
| `REPACK_APPROVAL_SHA256` | Exact fresh preflight manifest for either mutating action |
| `REPACK_WAL_RESERVE_BYTES` | Default 1 GiB; must also be at least server `max_wal_size` and at least 512 MiB |
| `REPACK_DISK_MAX_AGE_SECONDS` | Default 300; cannot exceed 600 |
| `REPACK_TIMEOUT_SECONDS` | Default 3600; maximum 7200 |

Disk evidence comes from a fresh **Render disk usage/capacity observation** for
this resource. Database size alone is not a free-disk observation:

```json
{
  "resource_id": "dpg-EXACT-TARGET-ID",
  "observed_at": "2026-12-11T15:00:00Z",
  "free_bytes": 10000000000,
  "used_bytes": 5000000000,
  "capacity_bytes": 15000000000
}
```

These example numbers and timestamp are not a valid live approval. The operator
requires consistent nonnegative values and rejects stale/future timestamps. Free
bytes must be **strictly greater than** twice the target's current total relation
size (including TOAST/indexes) **plus** the WAL reserve. Refresh this observation
before each invocation and after each table. A refreshed observation need not
change the preflight manifest, provided every underlying approved invariant
still matches.

Audit evidence links to a completed full audit of this exact resource:

```json
{
  "resource_id": "dpg-EXACT-TARGET-ID",
  "database": "EXACT_DATABASE_NAME",
  "status": "AUDITED",
  "snapshot_at": "2026-12-11T15:00:00Z",
  "coverage_sha256": "THE_64_HEX_CHARACTERS_FROM_THE_COMPLETED_AUDIT"
}
```

This is operator-supplied evidence, not a self-authenticating approval or a
substitute for checking the audit receipt. The original audit must exist and
have complete coverage; never relabel an `INCOMPLETE` audit. The audit timestamp
must be within 24 hours. Required domain/history checks remain separate gates.

### Explicit preservation of known historical nonstandard JSON

The ordinary `status=AUDITED` path is unchanged. A strict original audit with
`status=INCOMPLETE` can only be considered through an explicit separate branch:

1. Keep the **full original summary**, including table counts, raw-hash counts
   and original status, as `REPACK_AUDIT_EVIDENCE`. Add the verified resource ID
   and `exception_rows`, the original complete private `INVALID_JSON` row events.
2. Supply the separately generated `audit_json_compatibility` result as
   `REPACK_COMPATIBILITY_EVIDENCE`, adding that same verified resource ID.
3. Review its exact exception paths and counts privately, then set
   `REPACK_ACCEPT_PREEXISTING_NONSTANDARD_JSON=true` to acknowledge preservation
   of those existing values. This is not permission to normalize or repair them.
4. Obtain and approve a fresh repack preflight manifest. The original exception
   set and complete compatibility certificate are independently hashed into that
   manifest. A changed certificate invalidates the previous approval.

The gate requires original full raw coverage, no unvisited/oversized rows, only
the strict `INVALID_JSON` exception category, exact original/certificate
database-resource-snapshot binding, identical complete exception sets, and
matching constant/token counts. Each certified source must be standard-invalid
but application-valid, with complete raw member paths. Missing, duplicate,
unexpected, unparseable or tampered certificate sources fail closed.

The operator revalidates **every** exception's current raw SHA-256 and byte count
in PostgreSQL during preflight and immediately before mutation. It performs no
JSONB cast or JSON value conversion. Current per-table row counts must match
the audit baseline. A controlled migration that adds canonical versions,
receipts or other rows therefore requires a **new post-migration full audit and
supplement** before repack. The repack's full raw fingerprints additionally
detect all changes between the approved preflight and the apply preflight,
and between the rewrite's before/after snapshots.

The original strict audit remains INCOMPLETE; the compatibility certificate does
not retroactively change it. It explains preservation compatibility for the
identified historical encodings, not the financial correctness of their values.
No application writer is modified and no NaN/Infinity value becomes null.

## Execution sequence

1. Complete whole-dataset and domain audits on the isolated restoration. Deploy
   prevention/migration code and verify all required logical invariants before
   considering physical compaction.
2. Choose the actual table and populate exact target, disk and audit evidence.
3. Run with `REPACK_ACTION=preflight`. This checks server/extension/client
   versions, table ownership, primary key, invalid indexes and leftover repack
   triggers. It fingerprints every raw row in **both** application tables,
   including name, JSONL id, payload length/hash and timestamp metadata. It
   emits the concrete `manifest`.
4. If the server extension is absent, set `REPACK_ACTION=setup-extension` and
   `REPACK_APPROVAL_SHA256` to that manifest. This single allowlisted action runs
   `CREATE EXTENSION IF NOT EXISTS pg_repack VERSION '1.5.3'` with short lock and
   statement timeouts. It is available for explicitly verified isolated or
   production targets. Run a **new preflight** afterwards because the installed
   extension state changed.
5. Set `REPACK_ACTION=apply`, the exact current manifest and freshly observed
   disk evidence. All preflight gates and full fingerprints run again. Changed
   rows/metadata, relation identity/size, extension state or a stale manifest
   block mutation.
6. Verify the final receipt and Render metrics. Return the runner to preflight
   or suspend it after the one-off operation. A scheduled retry after a
   successful rewrite would fail the old manifest because relfilenode changed;
   do not rely on retries as an operational schedule.

For exact before/after equality, writers must remain quiet throughout the
verification window. Concurrent legitimate writes cause `INVARIANT_MISMATCH`,
which is deliberately not a pass. The user-authorized production maintenance
window can pause cron/application writers without holding a table-wide
exclusive lock for the whole repack. Resume writers only after the result has
been assessed and functional checks pass.

## Locks, disk and monitoring

The operator holds the existing maintenance advisory lock `1245524311` on one
dedicated **autocommit** connection. A second operator or diagnostic-retention
transaction cannot acquire it. No transaction spans the full repack. The
application report lock `1871502` is observed before mutation and while the
client runs, never acquired by this operator. An active report makes maintenance
defer; application sessions are never cancelled. The connection is closed on
every exit, releasing the lease. Other application writers still require the
controlled verification window described above.

The only client invocation is equivalent to:

```text
pg_repack --no-superuser-check --no-kill-backend --wait-timeout=5 --jobs=1 --no-order --table=public.ALLOWLISTED_TABLE
```

Connection details travel through a narrowly constructed PG environment. No
database URL or password appears in argv or emitted client output. Ambient
PGSERVICE/PGHOSTADDR/PGOPTIONS are not inherited. Raw client logs are captured in
an unlinked temporary file and represented only by hash, length, exit status and
warning/skip detection. No `--echo`, arbitrary SQL or `VACUUM FULL` exists here.

pg_repack takes short exclusive locks at the beginning and end. The no-kill
option prevents it from cancelling application backends to obtain those locks.
On its own timeout or an output failure the operator terminates only its client.
An interrupted repack must be inspected for leftover work; it is not a pass.

The preflight free-disk gate is an observed starting margin, **not continuous
disk telemetry**. Monitor Render disk, CPU and memory during the isolated trial
and production run. `max_wal_size` is a soft target, not an absolute WAL cap;
replication slots and heavy write activity can retain additional WAL. The
receipt provides database/relation sizes, WAL counters and LSN, summed
replication-slot retention, other active backends and operator/client resource
usage. Summed slot retention can overlap and is not actual disk usage. CPU/RSS
values in the receipt concern the runner/client, not the managed database host.

## Success criteria and measurements

Only `PHYSICAL_REDUCTION_VERIFIED` means the operation is complete. It requires:

- Client success without detected warning/skip/timeout.
- Changed target relfilenode (an exit code alone cannot prove a repack occurred).
- Identical full raw fingerprints and counts for both storage tables.
- Strictly lower target total-relation bytes **and** database bytes.

Other statuses are `INVARIANT_MISMATCH`, `REPACK_NOT_VERIFIED` and
`REWRITTEN_WITHOUT_MEASURED_REDUCTION`. Before/after facts remain in the result.
No returned success claims that provisioned Render disk capacity shrank. WAL
can delay a fall in overall filesystem use even after database files shrink.

## Primary references

- <https://render.com/docs/postgresql-pg-repack>
- <https://reorg.github.io/pg_repack/>
- <https://render.com/docs/postgresql-creating-connecting>
- <https://www.postgresql.org/docs/18/functions-admin.html>
- <https://www.postgresql.org/docs/18/wal-configuration.html>

Local tests exercise gates, raw row fingerprints on PostgreSQL and safe child
process handling. They do not claim that a Docker image or remote Render repack
has run. Record those actual build/trial results separately.
