# Full PostgreSQL storage audit

`services.full_storage_audit.audit_all(storage, emit=callback)` inventories **every
row** of `app_kv_store` and `app_jsonl_store` in one read-only, repeatable snapshot.
It does not initialize tables, write migration markers, expand references, or
delete anything. Use an authoritative `StorageService` with local fallback off.

## Evidence API

Stream callback events to a durable operator JSONL receipt. Each event has a
`kind`:

- `row`: table, full name, JSONL id (null for KV), namespace, stored UTF-8 byte
  length, native `pg_column_size`, raw UTF-8 SHA-256, JSON validity and status.
- `namespace`: all row/byte/hash/validity totals for that table and directory
  prefix. Prefixes include at most two directory components; root files form
  `(root)`.
- `duplicate_group`: equal raw SHA-256 and byte length across at least two
  different names, counts and byte totals. Same-name JSONL repetitions alone
  are not cross-name duplicates.
- `duplicate_member`: full table/name/id identity and stored-value status for
  each matching member. Membership is streamed, not accumulated in RAM.

The return value contains snapshot identity, physical relation/database bytes,
expected and visited row counts, classifications, a deterministic coverage
digest, bounded table summaries and duplicate/namespace counts. Neither return
values nor callbacks include payloads or exception messages that may quote them.

`AUDITED` requires every expected row to have both a raw hash and valid stored
JSON. Invalid JSON, skipped oversized rows/elements, or an exceeded snapshot
budget produce `INCOMPLETE`, with explicit counts. Connection, SQL or evidence
writer errors raise; an interrupted process or absent summary is not a pass.

## Resource limits

Defaults: 64 MiB per ordinary document and payload batch, 128 metadata rows,
30 seconds per SQL statement and 30 minutes per snapshot. Raw document/batch
budgets have a hard upper limit of 128 MiB. Small KV pages use the name primary
key's native collation. JSONL pages use the global id primary key and preserve
**both name and id** in evidence. No replacement indexes or per-page full-table
sorts are required. Exact metadata/hashes are
indexed in temporary local SQLite with a 4 MiB page cache and disk-backed
temporary operations. The PostgreSQL snapshot is released before grouping.

The seven known repository aggregates use the existing binary COPY spool and
strict incremental array iterator. They are never passed wholesale to
`json.loads`. A byte-level prepass checks individual element input budgets before
decoding, and excludes non-JSON NaN/Infinity tokens. The default total aggregate
limit is 256 MiB. Binary COPY can buffer **one entire aggregate protocol row**;
it is not a 64 MiB network-buffer guarantee. Two temporary files can occupy up
to twice the largest aggregate. Decoded Python values also consume more memory
than their UTF-8 source. Provision the audit runner accordingly.

## Interpretation

Raw equality is not deletion authority. Identical bytes at different keys can
represent required aliases, independent events, or different historical roles.
JSON syntax validation does not prove reference resolution, compressed-history
integrity, or semantic equality. Use the seven-repository comparison and domain
history audits for those separate invariants. Native value bytes are not an
additive claim about reclaimable physical PostgreSQL pages. Measure physical
database/relation bytes before and after an authorized rewrite.

No sampling, missing-record assumptions, or destructive-scope expansion is used.
