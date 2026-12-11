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

## Separate compatibility evidence for historical Python JSON constants

Python's default JSON writer/reader supports `NaN`, `Infinity` and `-Infinity`,
although these tokens are outside standard JSON. An `INVALID_JSON` result from
the strict audit therefore needs classification before it is called data
corruption. The strict result remains **INCOMPLETE**, with its original coverage
hash and classifications unchanged.

Use the read-only API below with the original summary and **every** original
`INVALID_JSON` row event from the private evidence stream:

```python
from services.full_storage_audit import audit_json_compatibility

supplement = audit_json_compatibility(
    storage, original_summary, original_exception_rows, emit=private_evidence_writer,
)
```

The original audit must already have `rows == expected_rows == hashed_rows`,
`unvisited_rows == 0`, consistent counts, and no failures other than strict JSON
validation. The supplied exception set must be complete and unique. Every row
is fetched by its exact table/name/id and must match the original raw UTF-8 hash
and byte count. Defaults limit each exception to 64 MiB, each statement to 30
seconds and the supplement snapshot to 5 minutes.

The supplement checks the actual default Python decoder and the standard-token
decoder separately. It counts nonstandard tokens and all raw constant nodes,
then emits escaped JSON Pointer paths plus object-member ordinals. These
ordinals distinguish duplicate raw object keys; no constant node is silently
lost merely because the usual dict decoder keeps only the last duplicate key.
Quoted words such as `"NaN"` do not count as nonstandard numeric nodes. Paths
contain field names and belong in private evidence; payload values are never
emitted.

Only when **every** original exception is raw-hash matched, Python-parseable and
fully explained by those known constants does the separate supplement return:

`WHOLE_DATASET_AUDITED_WITH_PREEXISTING_NONSTANDARD_JSON`

Its `original_status` still says `INCOMPLETE`; `original_coverage_sha256` links
the unchanged strict audit, while `supplement_coverage_sha256` identifies the
new diagnostic evidence. `exception_sources` contains the original/observed
hashes, identities, standard/application validity flags and token/node counts
for each exception. No data is rewritten, no NaN becomes null, and
`automatic_repack_approval` is false.

Missing/changed rows, a missing or duplicate exception, unparseable content,
oversized rows, incomplete path coverage and output failures cannot produce a
complete certificate. A syntax-valid row whose original failure cannot be
reproduced is also not automatically cleared. The supplement describes the
**original audited snapshot**; it does not assert that unrelated live rows have
never changed afterwards. After logical migrations, run a new full audit and
supplement before physical maintenance.
