# CloudVision — PHASE_04_PROMPT.md

## Phase 04 — One-Time ServiceNow Historical Import

You are implementing **Phase 04 only** of the CloudVision project.

Before making any changes, read completely:

1. `PROJECT_SPEC.md`
2. `PHASES.md`
3. `PHASE_04_PROMPT.md`
4. `PHASE_04_IMPLEMENTATION.md`

Also inspect all artifacts from Phases 01–03, especially:

- the read-only ServiceNow adapter
- ServiceNow schema discovery output
- the resolved source schema
- PostgreSQL mirror tables
- sync/provenance tables
- `docs/DATA_DICTIONARY.md`
- `docs/DATABASE_MODEL.md`

Do not implement the recurring 30-minute synchronization yet. That belongs to Phase 05.

---

# 1. Objective

Implement the **manual one-time ServiceNow historical import** that copies the previous one year of required ServiceNow records into CloudVision PostgreSQL.

This importer must:

- run only when explicitly launched by the operator
- never run automatically at application startup
- remain strictly read-only toward ServiceNow
- import only the configured CloudVision source datasets
- import only the configured one-year historical window
- upsert records safely by ServiceNow identity
- preserve ServiceNow internal table names and internal field names
- avoid duplicates
- create provenance/audit records
- survive retries safely
- leave the database in a consistent state after failure

This phase is the first phase that imports real ServiceNow records into the database.

---

# 2. Source Requirements

Use the validated source mappings produced by Phase 02 and represented in the Phase 03 schema.

Logical datasets:

- Problems
- Change activities
- Incidents
- Request items

Use their actual validated ServiceNow internal table names.

Do not guess names from the original planning document.

The importer must use only the source fields represented in the mirror schema.

---

# 3. ServiceNow Read-Only Rule

The importer may perform only:

```text
GET
```

requests toward ServiceNow.

Disallowed:

```text
POST
PATCH
PUT
DELETE
```

The read-only safeguards from Phase 02 must remain active.

Do not weaken them for convenience.

---

# 4. Manual Execution Only

Create an explicit CLI/job command.

Recommended:

```bash
cd backend
python -m app.jobs.initial_servicenow_import --confirm
```

The command must not be called from:

- FastAPI startup
- Alembic migration
- frontend startup
- scheduler startup
- Docker container startup
- tests

The operator explicitly chooses when to run it.

---

# 5. Confirmation Guard

In non-test environments, require explicit confirmation.

Recommended:

```text
--confirm
```

Without the flag:

- print a short explanation
- do not contact ServiceNow
- do not write to PostgreSQL
- exit non-zero or with a clear aborted status

Example:

```text
Initial ServiceNow historical import is a manual operation.
Re-run with --confirm to proceed.
```

Do not use interactive prompts as the only safeguard because the command may be run in non-interactive environments.

---

# 6. Historical Time Window

The planning requirement is:

> import only the previous one year

Implement the window deterministically.

Recommended concept:

```text
import_to = current configured application time
import_from = import_to - 1 year
```

Use timezone-aware datetimes.

Prefer calendar-aware subtraction when appropriate rather than assuming one year is always exactly 365 days.

Record the exact resolved window in the import audit.

---

# 7. Date Filter Strategy

For each source table, use a validated timestamp field suitable for the historical import.

The preferred general source timestamp is:

```text
sys_updated_on
```

because all required imported records must include it.

However, if the project decides that the initial one-year scope must represent records created within the last year rather than merely updated within the last year, use the explicitly approved filter from the resolved source schema/configuration.

Do not silently choose a different semantic.

The importer must document which field it uses per table.

---

# 8. Import Query

Build the ServiceNow query server-side.

Conceptual example:

```text
<import_date_field> >= <import_from>
AND
<import_date_field> <= <import_to>
```

Add ordering:

```text
ORDERBY<import_date_field>
ORDERBYsys_id
```

or equivalent stable ordering supported by the ServiceNow query syntax.

Stable ordering is important for safe pagination and reproducibility.

---

# 9. Pagination

Do not request the entire year in one response.

Use pagination through the Phase 02 ServiceNow adapter.

Recommended configurable page size:

```text
100–1000
```

Choose a safe default.

Environment/config example:

```text
SERVICENOW_IMPORT_PAGE_SIZE=500
```

The importer must continue page-by-page until all matching records are processed.

---

# 10. Fields Requested

Use:

```text
sysparm_fields
```

to request only the fields represented in the CloudVision mirror schema plus required identity/audit fields.

Do not fetch every field in ServiceNow.

This reduces:

- bandwidth
- processing
- accidental sensitive-data collection
- schema surprises

---

# 11. Raw Values

Request raw/internal values.

Do not import display labels as replacements for source values.

Reference fields should preserve their raw ServiceNow identity according to Phase 03 design.

Choice fields should preserve raw values.

---

# 12. Database Upsert

Use PostgreSQL-native upsert behavior.

Identity:

```text
sys_id
```

within the corresponding mirror table.

Recommended approach:

```text
INSERT ... ON CONFLICT (sys_id) DO UPDATE
```

Do not:

1. SELECT for existence
2. then INSERT/UPDATE

for every individual row if it can be handled safely with a database upsert.

---

# 13. Upsert Semantics

For an existing ServiceNow record:

- overwrite mirrored **source fields** with the imported source values
- preserve CloudVision-only derived fields unless this phase explicitly owns them
- do not reset future local fields merely because a source record is re-imported
- do not modify local classification/correlation data

For a new record:

- insert source fields
- initialize local fields as NULL/default according to schema

---

# 14. Source vs Derived Fields

This is critical.

The initial import must write only:

- ServiceNow source fields
- ingestion/provenance metadata explicitly owned by the importer

It must not calculate:

- actual start
- actual end
- actual duration
- unused percentage
- exceeded percentage
- delay duration
- AI change type

Those are handled in later phases.

---

# 15. Import Audit

Use the Phase 03 `sync_runs` / `source_imports` model.

Create a run record before importing.

Suggested:

```text
source_name = servicenow
run_type = initial_import
status = running
```

Record:

- exact import start
- exact historical `from`
- exact historical `to`
- table name
- page size
- records seen
- records inserted
- records updated
- records unchanged if tracked
- start/end timestamps
- failure summary
- source schema version

At completion:

```text
status = succeeded
```

On failure:

```text
status = failed
```

Do not mark success before all required operations commit successfully.

---

# 16. Per-Table vs Whole-Run Audit

Prefer one parent initial-import run plus per-table child/result records, or clearly distinguish table-specific runs.

The system must make it obvious:

- which tables succeeded
- which table failed
- how many rows were processed per table

Do not collapse all diagnostics into one opaque log message.

---

# 17. Transaction Strategy

Do not keep a single giant database transaction open for the entire one-year import if the dataset could be large.

Preferred approach:

- process in pages/batches
- commit each successful batch
- keep explicit audit state
- remain idempotent if the command is rerun

If failure occurs after some batches:

- previously committed rows remain valid
- import run is marked failed
- rerunning safely upserts the same records

This is preferable to an hours-long transaction.

---

# 18. Idempotency

The importer must be safe to run more than once even though the intended workflow is one-time.

The project requirement says the script is intended to be run once and never automatically again, but operational safety requires accidental reruns not to duplicate data.

Therefore:

```text
same ServiceNow sys_id -> update existing row, not duplicate
```

Audit history may contain more than one attempted run.

Do not enforce a database rule that makes a second manual execution impossible if recovery requires it.

---

# 19. Initial-Import Marker

Create an explicit indication that a successful initial import has already occurred.

Possible implementation:

```text
source_imports
```

or:

```text
sync_state metadata
```

When the command is run again after a prior success:

- print a strong warning
- require an additional override flag if desired

Recommended:

```bash
--allow-rerun
```

This protects the "run once" intent while preserving disaster recovery.

In tests, this protection may be disabled/configurable.

---

# 20. Recommended CLI Flags

Suggested interface:

```bash
python -m app.jobs.initial_servicenow_import \
  --confirm
```

Optional operational flags:

```text
--allow-rerun
--table <logical-or-internal-table>
--page-size <n>
--dry-run
```

Do not expose flags that let the user perform ServiceNow writes.

---

# 21. Dry Run

Implementing a safe `--dry-run` is recommended.

It should:

- resolve source mappings
- resolve one-year window
- contact ServiceNow with GET
- count/sample records or paginate according to chosen design
- perform no mirror-table writes
- clearly state that nothing was imported

If full counting would be expensive, dry-run may validate queries and inspect first page only.

Document the exact behavior.

---

# 22. Table Selection

Normal execution imports all required configured datasets.

A debugging option may allow:

```text
--table changes
```

or an internal table name.

If provided:

- import only that source
- still record audit/provenance
- do not change the behavior of other tables

This is useful during development and recovery.

---

# 23. Import Order

Recommended order:

1. Problems
2. Change activities
3. Incidents
4. Request items

No cross-table dependency is required yet, so the exact order is not semantically important.

However, keep the order deterministic.

---

# 24. Data Conversion

Create a deterministic conversion layer from ServiceNow raw API values to SQLAlchemy/PostgreSQL values.

Handle:

- empty string -> NULL where appropriate
- booleans
- integers
- decimals
- date
- datetime
- duration
- reference sys_ids
- text
- JSON-compatible fields if any

Do not silently swallow conversion failures.

---

# 25. Date/Time Parsing

Use one central parser for ServiceNow timestamps.

Rules:

- parse according to the actual raw format discovered in Phase 02
- attach the correct timezone semantics
- convert to the project's storage convention
- never use UI-formatted display strings for DB timestamps

If the source returns UTC-like naive strings, explicitly treat them according to validated ServiceNow behavior.

Document the decision.

---

# 26. Duration Parsing

If a source duration field is mirrored as PostgreSQL `INTERVAL`, implement a deterministic parser based on the validated raw ServiceNow format.

Do not guess.

If Phase 02 did not establish enough evidence for reliable duration parsing:

- preserve as a raw source-compatible representation
- document the limitation
- do not invent a conversion

---

# 27. Missing Fields

If a ServiceNow response unexpectedly omits a required source field:

- do not crash with an unhelpful `KeyError`
- raise a structured import error
- identify table and field
- mark the table/run failed
- do not log sensitive record payloads

Optional/non-required fields may become NULL according to schema.

---

# 28. Unknown Extra Fields

Ignore fields not represented in the mirror schema.

Do not dynamically mutate PostgreSQL schema during import.

Schema changes require Alembic and a reviewed phase/change.

---

# 29. Record Hash / Change Detection

To distinguish updated vs unchanged existing rows efficiently, it is acceptable to use:

- `sys_updated_on`
- or a deterministic source-field hash

Preferred simple rule:

If incoming `sys_updated_on` is newer or source data differs, perform update.

Do not overcomplicate the first importer.

PostgreSQL upsert correctness is more important than perfectly minimizing writes.

---

# 30. Source Record Registration

For every imported ServiceNow mirror row, ensure the corresponding Phase 03 generic source identity exists in:

```text
source_records
```

Use:

```text
source_name = servicenow
source_table = actual internal table
source_record_id = sys_id
source_record_number = number if available
```

Upsert safely using the table-scoped uniqueness constraint.

This prepares future WhatsApp correlation.

---

# 31. Provenance Link to Import Run

Where practical, preserve which import run first observed or last imported a source record.

Recommended options:

- generic provenance relation table
- source record metadata
- source import relation

Do not overwrite source facts with audit metadata.

If Phase 03 did not create a direct relation table, adding one via an Alembic migration in Phase 04 is acceptable if truly required.

Keep the change minimal.

---

# 32. No Delete Synchronization

The planning requirement states that ServiceNow records are not physically deleted for this workflow; they are moved into states such as cancelled.

Therefore the initial import does not need deletion reconciliation.

Import current source state as-is.

---

# 33. Cancelled Records

Do not exclude cancelled changes from the historical database import.

The later calendar/UI may hide cancelled records.

Historical analytics may still need them.

The importer's job is to mirror source truth.

---

# 34. Rate Limits

Handle ServiceNow 429 safely.

Requirements:

- bounded retry
- honor `Retry-After` when possible
- do not duplicate already committed records
- record failure if retry budget is exhausted

Do not hammer the instance.

---

# 35. Network Failure

If a page request fails after retry budget:

- mark the relevant import run/table failed
- do not advance any later synchronization watermark
- leave previous committed batches valid
- print a clear recovery message
- rerun remains safe

---

# 36. Authentication Failure

On 401/403:

- stop immediately
- do not partially continue other tables
- do not print credentials
- mark run failed if it was already created

---

# 37. Schema Mismatch Failure

If the importer detects that ServiceNow source fields no longer match the resolved schema:

- fail safely
- identify the missing/changed field
- instruct operator to rerun schema discovery/review
- do not auto-alter tables

---

# 38. Logging

Useful import log fields:

```text
component=servicenow_initial_import
run_id
table
page
page_size
records_received
records_inserted
records_updated
records_unchanged
elapsed_ms
```

Do not log:

- full record bodies
- passwords
- Authorization
- customer-sensitive descriptions by default

---

# 39. Progress Output

The CLI should provide concise progress.

Example:

```text
[changes] page 1: 500 received
[changes] page 2: 500 received
[changes] page 3: 128 received
[changes] completed: 1128 processed
```

Do not print every record.

---

# 40. Performance

Use batch inserts/upserts.

Do not execute one database transaction per field.

Avoid an ORM `.commit()` per record.

Recommended:

- one page from ServiceNow
- normalize/convert
- one batch upsert
- source_records batch upsert
- commit

---

# 41. PostgreSQL Upsert Implementation

Prefer SQLAlchemy PostgreSQL dialect:

```python
from sqlalchemy.dialects.postgresql import insert
```

Conceptually:

```python
stmt = insert(table).values(rows)
stmt = stmt.on_conflict_do_update(
    index_elements=[table.c.sys_id],
    set_={...source columns...},
)
```

Do not include CloudVision-derived columns in the update set.

---

# 42. Imported/Updated/Unchanged Counts

If practical, report:

```text
inserted
updated
unchanged
```

If exact distinction creates excessive complexity, at minimum report:

```text
processed
upserted
```

But the audit model should be designed to support richer counts later.

Do not fake counts.

---

# 43. Initial Import and Future Watermark

At the end of a successful initial import, initialize the future incremental-sync watermark carefully.

Recommended:

For each source table, set:

```text
last_successful_watermark = import_to
```

only if:

- the entire initial import for that table succeeded
- the database commit succeeded

This creates a clean handoff to Phase 05.

However, protect against the gap between the captured `import_to` and completion time:

The Phase 05 sync must query records with:

```text
sys_updated_on > last_successful_watermark
```

from the captured import boundary onward.

Do not set the watermark to command completion time.

---

# 44. Boundary Safety

To avoid missing records exactly on the boundary, use one consistent policy.

Recommended:

Initial import:

```text
timestamp <= import_to
```

Incremental later:

```text
timestamp > import_to
```

or use a small overlap plus idempotent upsert.

Document the chosen policy.

A small overlap is often safer:

```text
future incremental start = import_to - safety_overlap
```

with upsert-based duplicate safety.

If adopting overlap, make it configurable and documented.

---

# 45. Future State History

Do not attempt to reconstruct past state transitions from only the current mirror record.

The project wants actual start/end based on when state changes are observed.

Phase 04 should not fabricate historical transition times.

Import the source row as it exists.

Phase 05/06 will begin observing transitions moving forward unless an explicit historical audit source is later added.

---

# 46. No AI Processing

Do not:

- classify change type
- generate embeddings
- summarize descriptions
- use an LLM

The import should remain deterministic.

---

# 47. No WhatsApp Processing

Do not inspect `export-input/`.

WhatsApp phases come later.

---

# 48. No Grafana Processing

Do not contact Grafana.

---

# 49. No Dashboard/API Business Queries

The importer may optionally expose import status through an internal API later, but this phase does not require a frontend/import UI.

Prefer CLI-only operation.

---

# 50. Tests

Implement comprehensive tests.

## CLI / guard tests

- command without `--confirm` performs no source/database changes
- command with `--confirm` proceeds
- successful prior import requires override if rerun protection is enabled
- `--dry-run` performs no DB mirror writes

## Time window

- one-year boundary calculated correctly
- timezone aware
- exact `from`/`to` recorded in audit

## Pagination

- one page
- multiple pages
- exact full page followed by empty page
- final partial page

## Upsert

- new row inserted
- existing row updated
- same row rerun does not duplicate
- derived local fields preserved

## Source identity

- `source_records` created
- table-scoped uniqueness works

## Failure

- 401
- 429 exhaustion
- timeout
- malformed record
- DB failure mid-run
- schema mismatch

## Audit

- running -> succeeded
- running -> failed
- counts recorded honestly
- watermark only initialized after successful table import

---

# 51. Integration Test

Create at least one integration test against PostgreSQL using mocked ServiceNow HTTP responses.

Scenario:

1. first page returns records
2. second page returns records
3. import completes
4. mirror tables contain expected rows
5. source_records contain corresponding identities
6. audit run is succeeded
7. rerun same fixture
8. row counts remain unchanged
9. source values update if fixture changes `sys_updated_on`

No live ServiceNow instance should be required for automated tests.

---

# 52. Optional Live Verification

After unit/integration tests pass, live verification against the configured demo ServiceNow instance may be performed manually.

Use either:

```text
--dry-run
```

or a deliberately limited single-table execution first.

Do not run the full historical import automatically as part of tests.

---

# 53. Import Status Report

After successful execution, print a summary.

Example:

```text
Initial ServiceNow import completed

Window:
2025-08-19T00:00:00Z -> 2026-08-19T00:00:00Z

problem
  processed: ...
  inserted: ...
  updated: ...

change_request
  ...

incident
  ...

sc_req_item
  ...

Run ID: ...
```

Use actual internal names.

Do not expose sensitive data.

---

# 54. README Update

Add:

```text
## One-Time ServiceNow Historical Import
```

Document:

- prerequisites
- required environment variables
- manual command
- confirmation flag
- one-year scope
- rerun/idempotency behavior
- dry-run
- audit records
- what is intentionally not calculated yet

Warn clearly:

```text
This command reads ServiceNow only.
It never modifies ServiceNow.
```

---

# 55. Operations Documentation

Create:

```text
docs/operations/SERVICENOW_INITIAL_IMPORT.md
```

Include:

- purpose
- pre-flight checklist
- command
- expected output
- failure recovery
- rerun procedure
- how to inspect audit rows
- how to verify row counts
- what to do if schema mismatch occurs

---

# 56. Pre-Flight Checks

Before contacting ServiceNow, validate:

- ServiceNow URL exists
- credentials exist
- database reachable
- migrations at expected revision
- resolved ServiceNow schema available
- all required mirror tables exist
- no unresolved required source fields
- rerun policy

Fail early before any long import begins.

---

# 57. What NOT to Implement in Phase 04

Do not implement:

- recurring 30-minute scheduler
- periodic watermarks beyond initial handoff
- transition detection
- actual duration calculations
- change classification
- WhatsApp
- correlation
- embeddings
- AI chat
- dashboards
- calendar
- Grafana
- DCI
- organization editor

---

# 58. Required Final Response From Claude Code

Use:

```markdown
## Phase 04 completed

### Implemented
- ...

### Import command
- ...

### Historical window behavior
- ...

### Imported source tables
- ...

### Upsert and duplicate protection
- ...

### Audit/provenance
- ...

### Watermark handoff
- ...

### Tests
- ...

### Live verification
- ...

### Documentation
- ...

### Deferred to Phase 05
- recurring 30-minute synchronization
- ...

### Blockers / assumptions
- ...
```

If the full live import was not intentionally executed, say so.

Do not claim production data was imported unless it actually was.

---

# 59. Definition of Done

Phase 04 is complete only when:

- a manual one-year ServiceNow importer exists
- it requires explicit operator intent
- it performs GET-only ServiceNow access
- it uses discovered internal source names
- it paginates safely
- it upserts by `sys_id`
- reruns do not duplicate rows
- local derived fields are preserved
- `source_records` identities are created
- audit/provenance is recorded
- successful import establishes a safe handoff watermark
- failure is recoverable
- automated tests pass
- no recurring scheduler exists yet

After this phase, proceed to:

**Phase 05 — Incremental 30-Minute ServiceNow Synchronization**
