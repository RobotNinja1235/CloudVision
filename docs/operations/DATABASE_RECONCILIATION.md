# Comparing an old and a new database

`python -m app.jobs.reconcile_databases` compares two CloudVision databases (or two schemas) table by
table, column by column and record by record. It is for the moment a new installation has loaded its
own data from the source and the operator needs to know what the old one had that the new one does not,
what the new one has that the old one did not, and what differs in value or meaning. It is **not** a
migration: it writes nothing to either side, sends nothing to ServiceNow and never copies a value from
one database into the other.

```bash
export OLD_DSN=postgresql+psycopg://...   # read-only is enough; the tool also forces it
export NEW_DSN=postgresql+psycopg://...
python -m app.jobs.reconcile_databases --old-env OLD_DSN --new-env NEW_DSN \
    --run-dir .runtime/reconcile/run-1 --old-frozen-at 2026-10-19T17:10:18+00:00
```

The connection strings are read from the named environment variables and never printed. Output goes
only into `--run-dir`: `manifest.json`, one sealed `findings-<table>.jsonl.gz` per table (every
difference with identity, column, path, both canonical values, classification, evidence and source
versions) and `report.md`. Phone numbers and business text live in those files; keep them in a
protected place and do not paste them into logs.

## What it compares

* **Every table and column of both sides**, from the catalogue: physical and logical type, nullability,
  default, generated expression, length and precision, primary key, unique, foreign and check
  constraints, indexes, row counts, and the files that read each column. A name that differs is a
  `RENAMED`, `MOVED_TO_JSON_OR_ATTRIBUTE`, `INTENTIONALLY_RETIRED` or `NEW_FIELD` only if
  `config/reconcile_policy.toml` says so; otherwise the column is `UNMAPPED` and appears in the report.
* **Every record**, by stable identity (`sys_id`, with `source_instance` where the table has it; the
  first unique constraint when the primary key is a local sequence; a multiset of rows when there is no
  identity). Local sequences are never an identity. A key that occurs twice on a side is reported as
  a duplicate and is *not* joined. Groups: common, old-only, new-only, duplicates.
* **Every mapped cell** of a common record, with the comparison rules of `canon-1`
  (`app/services/reconcile/canonical.py`): `NULL`, a missing JSON key, `''`, `false` and `0` are
  different; numbers are exact decimals and never compared with strings; an instant is compared as an
  instant in UTC; text is compared exactly (a phone keeps its leading zero); bytes by length and SHA-256;
  JSON recursively, every difference with its path.
* **Relationships** declared in the policy, as orphans on each side (a child naming a parent that is not
  there), with or without a physical foreign key.

Two sides of different ServiceNow instances are never matched: the business tables of such a run fail
with the reason. Legacy data with no recorded instance needs `--assume-same-instance`, said out loud.

## Inputs are fixed

Each side is read in a read-only, repeatable-read transaction held for the whole table. The two sides
are two databases read at two moments; the manifest records both. Every table has a fingerprint (rows,
a digest of its identities, the newest source version). `--resume` recomputes the fingerprints of the
finished tables and the identity of each side (database, host, schema, revision, instance) and **refuses**
the run if anything moved or if the policy or the rules changed - that is a new comparison, never half
a scan from the morning and half from the evening. A table that could not be read is `failed`; a run with
any failed or pending table is `INCOMPLETE` (first line of the report, exit code 2) and is never read
as "no differences". Findings files are written under a temporary name and sealed with a checksum.

## Classification

Every finding carries one of: `EXACT_OR_CANONICAL_MATCH`, `EXPECTED_SCHEMA_TRANSFORMATION`,
`EXPECTED_TECHNICAL_DIFFERENCE`, `NEWER_OR_DIFFERENT_SOURCE_VERSION`, `INTENTIONAL_SCOPE_DIFFERENCE`,
`OTHER_SOURCE_NOT_YET_LOADED`, `MISSING_RELEVANT_RECORD`, `MISSING_OR_UNPOPULATED_FIELD`,
`VALUE_OR_TYPE_MISMATCH`, `WRONG_OR_MISSING_RELATIONSHIP`, `DUPLICATE_OR_AMBIGUOUS_IDENTITY`,
`COVERAGE_OR_BASELINE_GAP`, `STALE_OR_UNTRUSTED_OLD_VALUE`, `UNRESOLVED`. The rules are small and
readable (`engine.py`): the table's source version column explains a difference (a newer version on the
new side is `NEWER_...`, an older one is a coverage gap, equal versions with different content is a
value mismatch); a record present only on the old side is a coverage gap while the new side's first load
of that table is not `VERIFIED` and a missing record once it is; another source that was not loaded is
named as such. A newer version never makes a difference disappear: the cell stays in the findings.

Row status and field findings are separate counts, so one record with three differing cells is one
`DIFFERENT` row and three findings, never three rows.

## What it does not do

* It does not decide that a retired column's meaning arrived intact: a retired column that still holds
  a value on the old side is listed (`retired_with_value`) with where the meaning went, and that lineage
  is checked by the business checks of the rehearsal report, not assumed.
* It does not query ServiceNow. A mismatch that needs the source needs a plan and a budget of its own.
* A foreign key to a local sequence (for example `ai_message_sources.message_id`) differs between
  installations by design; such columns appear as differences until a crosswalk is declared.
* A comparison that is not finished is not a comparison.

Tests D01 to D24 (`backend/tests/schema/test_reconcile.py`) cover each rule on two schemas of the test
database.
