# CloudVision — PHASE_04_IMPLEMENTATION.md

## Phase 04 — One-Time ServiceNow Historical Import

This document defines the technical implementation expectations for the initial historical ServiceNow import.

The implementation must be deterministic, read-only toward ServiceNow, idempotent toward PostgreSQL, observable, and safe to rerun after partial failure.

---

# 1. Architecture

Phase 04 introduces this flow:

```text
Operator CLI
    |
    v
InitialServiceNowImportJob
    |
    +--> ServiceNow read-only adapter
    |
    +--> record conversion
    |
    +--> PostgreSQL batch upsert
    |
    +--> source_records registration
    |
    +--> sync/import audit
```

No scheduler is added yet.

---

# 2. Recommended Files

```text
backend/app/jobs/
├─ initial_servicenow_import.py
└─ __init__.py

backend/app/services/servicenow/
├─ importer.py
├─ conversion.py
└─ ...existing Phase 02 files

backend/app/services/sync/
├─ __init__.py
├─ audit.py
└─ watermark.py

backend/app/db/
└─ upsert.py

backend/tests/
├─ jobs/
│  └─ test_initial_servicenow_import.py
├─ services/
│  └─ servicenow/
│     ├─ test_importer.py
│     └─ test_conversion.py
└─ integration/
   └─ test_initial_servicenow_import_postgres.py

docs/operations/
└─ SERVICENOW_INITIAL_IMPORT.md
```

Preserve existing project conventions if they differ slightly.

---

# 3. Import Job Responsibilities

The CLI/job module should orchestrate but not contain all logic.

Responsibilities:

```text
CLI
- parse flags
- validate confirmation
- call service
- print progress/summary
- choose exit code

Importer service
- resolve tables
- resolve historical window
- read ServiceNow pages
- convert values
- batch upsert
- register source records
- audit counts/status
- initialize future watermark
```

Do not put HTTP, SQL, and CLI formatting in one giant file.

---

# 4. Command Interface

Recommended with `argparse` or Typer if already used.

Example:

```bash
python -m app.jobs.initial_servicenow_import --confirm
```

Arguments:

```text
--confirm
--allow-rerun
--dry-run
--table
--page-size
```

Keep dependency footprint small.

If Typer is not already present, standard `argparse` is sufficient.

---

# 5. Exit Codes

Recommended:

```text
0 = success
1 = general failure
2 = confirmation missing / safe abort
3 = prior successful run detected
4 = configuration/schema preflight failure
```

Exact codes may differ, but make them deterministic and documented.

---

# 6. Import Window Resolver

Create a function:

```python
resolve_initial_import_window(now: datetime, timezone: ZoneInfo) -> ImportWindow
```

Return:

```text
from_timestamp
to_timestamp
```

Use timezone-aware datetime.

Recommended calendar-aware previous-year behavior:

```python
to = now
from = to - relativedelta(years=1)
```

If `python-dateutil` is not desired, implement equivalent carefully.

Test leap-year boundaries.

---

# 7. Timezone Configuration

Use the application-configured timezone.

If Phase 01 does not yet contain:

```text
APP_TIMEZONE
```

add it.

Recommended default for the current project environment can be configured, but do not hard-code a company's timezone throughout the code.

Example:

```dotenv
APP_TIMEZONE=Asia/Jerusalem
```

The database remains timezone-aware.

---

# 8. Import Date Field Configuration

Extend resolved source schema/configuration to contain:

```text
initial_import_date_field
```

per source table if needed.

Example conceptual configuration:

```json
{
  "changes": {
    "table": "...",
    "initial_import_date_field": "sys_updated_on"
  }
}
```

Do not bury this choice in importer code.

Document the semantic.

---

# 9. Stable Query Builder

Create a dedicated function for historical Table API query.

Concept:

```python
build_initial_import_query(
    date_field,
    from_timestamp,
    to_timestamp,
)
```

Result should include:

```text
date_field>=...
date_field<=...
ORDERBYdate_field
ORDERBYsys_id
```

Use ServiceNow-compatible timestamp encoding.

Unit-test exact query construction.

---

# 10. Fields Resolver

For each mirror table, determine:

```text
source columns only
```

Exclude:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
change_type_db
```

and any other CloudVision-only fields.

Recommended helper:

```python
get_importable_source_columns(resolved_schema, table)
```

Do not maintain two manually duplicated field lists if the schema metadata already identifies source ownership.

---

# 11. ServiceNow Page Reader

Add an importer-facing iterator built on Phase 02 client.

Concept:

```python
iter_table_records(
    table,
    query,
    fields,
    page_size,
)
```

The importer should not know low-level URL details.

---

# 12. Pagination Strategy

Offset pagination is acceptable if that is what the ServiceNow adapter supports.

However, because the source may change while importing, use stable ordering.

Possible pattern:

```text
sysparm_limit=500
sysparm_offset=0
ORDERBYsys_updated_on
ORDERBYsys_id
```

Document that the import boundary is frozen at `import_to`.

Later changes after `import_to` are intentionally left for incremental sync.

---

# 13. Page-Level Processing

For each page:

1. receive raw records
2. validate required identities
3. convert to DB values
4. batch-upsert mirror rows
5. batch-upsert `source_records`
6. update audit counters
7. commit
8. continue

If conversion fails for one record, choose a clear policy.

Recommended:

- fail the table import
- do not silently skip corrupted records

A future dead-letter mechanism can be added if necessary.

Correctness is more important than "mostly imported".

---

# 14. Record Conversion Model

Create typed conversion helpers.

Examples:

```python
parse_servicenow_datetime
parse_servicenow_date
parse_servicenow_boolean
parse_servicenow_integer
parse_servicenow_decimal
parse_servicenow_duration
extract_reference_raw_value
```

The exact conversion is determined by Phase 02 source metadata.

---

# 15. Empty String Handling

ServiceNow often represents unset values as:

```text
""
```

Convert empty strings to:

```text
None
```

for nullable typed columns unless the source semantics distinguish empty from null.

Document exceptions.

---

# 16. Boolean Handling

Support validated raw forms only.

Potential raw inputs:

```text
true
false
"true"
"false"
"1"
"0"
```

Do not use Python truthiness such as:

```python
bool("false") == True
```

Implement explicit mapping.

---

# 17. Datetime Handling

Central parser should:

- reject impossible formats
- never silently use local machine timezone
- attach source semantics
- convert to UTC for storage if that is the project convention
- preserve aware datetime objects

Unit tests:

- normal timestamp
- null
- invalid
- DST boundary
- leap year

---

# 18. Reference Handling

ServiceNow raw reference may appear as:

```json
"abc123..."
```

or:

```json
{
  "link": "...",
  "value": "abc123..."
}
```

Normalize to the stable raw reference value.

Do not import the API link as the identity.

---

# 19. Journal Fields

If incident/problem journal fields are present and mirror schema includes them as source text:

- import only the API field representation returned by the configured endpoint
- do not attempt to reconstruct full audit history in this phase

If the field requires another API for full history, defer that enrichment.

---

# 20. Batch Upsert Helper

Create a reusable helper that accepts:

```text
table/model
rows
conflict column
source update columns
```

For ServiceNow mirror:

```text
conflict column = sys_id
```

The helper must never update derived local columns unless explicitly passed.

---

# 21. SQLAlchemy PostgreSQL Example

Conceptual only:

```python
stmt = insert(model).values(rows)

excluded = stmt.excluded

update_columns = {
    column_name: getattr(excluded, column_name)
    for column_name in source_column_names
    if column_name != "sys_id"
}

stmt = stmt.on_conflict_do_update(
    index_elements=[model.sys_id],
    set_=update_columns,
)
```

Do not blindly include every model column.

---

# 22. Preserve Local Fields Test

Test scenario:

1. insert change row
2. manually set:
   - `date_start_actual_db`
   - `change_type_db`
3. import same ServiceNow `sys_id` with newer source values
4. verify:
   - source fields changed
   - local fields remained unchanged

This is mandatory.

---

# 23. Insert/Update Count Strategy

PostgreSQL upsert can make exact insert/update counts non-trivial.

Choose one of:

### Option A
Use PostgreSQL `RETURNING` with a reliable inserted/updated indicator.

### Option B
Preload only existing sys_ids for the current page and calculate counts.

### Option C
Report processed/upserted only.

Prefer A or B if clean.

Do not make audit statistics inaccurate just to populate fields.

If exact `unchanged` is not available, store null/0 only if semantically honest and document it.

---

# 24. Source Records Upsert

For imported rows:

```text
source_name = servicenow
source_table = internal table name
source_record_id = sys_id
source_record_number = number if available
```

Use batch PostgreSQL upsert.

On conflict:

- update `source_record_number` if changed
- update local audit timestamp
- preserve stable identity

---

# 25. Import Audit Service

Create functions such as:

```python
start_sync_run(...)
mark_sync_run_succeeded(...)
mark_sync_run_failed(...)
update_sync_run_counts(...)
```

Do not spread raw status SQL throughout the importer.

Use explicit run types/status constants.

---

# 26. Parent/Child Run Design

Recommended:

```text
parent sync_run
  source_name = servicenow
  run_type = initial_import

child runs per table
```

If Phase 03 schema does not support parent relationships, either:

- add `parent_run_id`
- or use one run per table plus a shared `source_imports` record

Choose one clear design.

Migration addition in Phase 04 is acceptable if justified and documented.

---

# 27. Import Marker

Recommended successful marker:

```text
source_imports
source_name = servicenow
source_identifier = initial_historical_import
status = succeeded
```

The command checks for prior success.

If found:

Without:

```text
--allow-rerun
```

abort.

With override:

continue idempotently and create a new run/audit record.

---

# 28. Watermark Initialization

After a table completes successfully:

```text
sync_state[source=servicenow, source_table=<table>]
```

should be created/updated.

Set initial watermark to the agreed import boundary.

Recommended:

```text
import_to
```

or:

```text
import_to - configured safety overlap
```

depending on the documented Phase 05 strategy.

Do not set it when the table import fails.

---

# 29. Safety Overlap

A robust synchronization design can use:

```text
SYNC_SAFETY_OVERLAP_SECONDS
```

Example:

```text
300 seconds
```

Then future sync queries slightly overlap.

Because database writes are idempotent, duplicates are harmless and gaps are less likely.

If adopted now:

```text
initial watermark = import_to - overlap
```

Document it clearly.

Do not hide this behavior.

---

# 30. Dry Run Design

Recommended dry run:

- perform pre-flight checks
- resolve/import query
- GET first page of each selected table
- validate conversion
- report record count of sample page
- do not mirror/upsert
- do not initialize watermark
- optionally create no audit row, or create status `dry_run` only if schema supports it

Keep semantics simple.

---

# 31. Pre-Flight Validator

Create:

```python
validate_initial_import_preconditions()
```

Checks:

- required environment values
- DB connection
- Alembic current/head if feasible
- resolved schema loaded
- required table mappings
- required field mappings
- mirror tables exist
- source credentials available
- prior-run protection

Run before the first ServiceNow GET.

---

# 32. Database Revision Check

A lightweight safety check may compare current Alembic revision with expected head.

If difficult to do cleanly inside application code, document migration prerequisite and test table existence.

Do not embed Alembic internals unnecessarily.

---

# 33. ServiceNow Schema Drift Detection

For each page, validate that:

```text
sys_id
sys_updated_on
```

and other required source fields are present.

If not:

Raise:

```text
ServiceNowSchemaMismatchError
```

The error should recommend rerunning Phase 02 discovery.

---

# 34. Error Classes

Recommended import-specific exceptions:

```text
InitialImportError
InitialImportAlreadyCompletedError
InitialImportPreflightError
ServiceNowRecordConversionError
ServiceNowSchemaMismatchError
DatabaseBatchImportError
```

Do not expose record content in exception strings unless safely redacted.

---

# 35. Recovery Behavior

Scenario:

```text
problem succeeded
changes succeeded
incident failed
request_items not started
```

The audit must reflect this.

Rerunning with override safely re-upserts the successful tables and continues all selected tables.

Do not require manual database cleanup.

---

# 36. Atomic Page Write

Within a page transaction:

```text
mirror upsert
source_records upsert
page-level audit count update if included
```

should commit together where practical.

If source-record registration fails, mirror rows for that page should not be committed alone.

---

# 37. Audit Update Frequency

Do not update the audit row once per record.

Update:

- per page
- or in memory and flush periodically

Avoid turning audit writes into a bottleneck.

---

# 38. Application Logging

Use Phase 01 structured logging.

Example event:

```json
{
  "component": "servicenow_initial_import",
  "run_id": "...",
  "table": "change_request",
  "page": 4,
  "records_received": 500,
  "elapsed_ms": 812
}
```

No source descriptions.

---

# 39. Metrics Foundation

It is acceptable to expose local counters in logs only.

Do not add Prometheus/Grafana application monitoring in this phase unless already part of the project.

---

# 40. Live Import Protection

The demo ServiceNow instance is suitable for development reads.

Still, the full import is potentially large.

Recommended operator sequence:

```bash
python -m app.jobs.initial_servicenow_import --dry-run
```

then:

```bash
python -m app.jobs.initial_servicenow_import --confirm
```

Do not make automated tests trigger the live command.

---

# 41. Test Fixture Shape

Mock ServiceNow pages using realistic raw payload structure.

Example:

```json
{
  "result": [
    {
      "sys_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "sys_updated_on": "2026-08-01 10:20:30",
      "number": "CHG0010001",
      "...": "..."
    }
  ]
}
```

Use fake record values.

---

# 42. Historical Boundary Test

Given fixed `now`:

```text
2026-08-19T10:00:00+03:00
```

assert resolved `from` is the calendar-equivalent previous-year timestamp.

Test leap-year scenario such as Feb 29.

---

# 43. Pagination Tests

Case A:

```text
page size 2
page 1 -> 2
page 2 -> 1
```

Expect 3.

Case B:

```text
2
2
0
```

Expect 4.

Case C:

network fails page 2.

Expect:

- page 1 committed if page transactions are used
- run failed
- rerun safe

---

# 44. Rerun Test

Run same fixture twice.

Expect:

```text
mirror row count unchanged
source_records row count unchanged
audit has separate attempted runs if allowed
```

Then alter one source field and `sys_updated_on`.

Rerun.

Expect source row updated exactly once.

---

# 45. Cancelled Change Test

A cancelled record within the one-year filter must still import.

This confirms ingestion remains source-faithful and UI filtering is deferred.

---

# 46. Derived Field Preservation Test

Required as described earlier.

Also ensure derived fields for a brand-new row begin as:

```text
NULL/default
```

not accidental copied values.

---

# 47. Audit Failure Test

Simulate DB error after first table.

Expect:

```text
parent run = failed or partial according to design
first table = succeeded
failed table = failed
remaining = not started
```

Do not mark whole run succeeded.

---

# 48. Authentication Test

Mock 401 on first GET.

Expect:

- no mirror rows
- audit failed if audit started
- no retries beyond auth policy
- no secret text

---

# 49. Rate-Limit Test

Mock:

```text
429
429
200
```

within retry budget.

Expect success.

Mock exhaustion.

Expect failed run.

---

# 50. Schema Mismatch Test

Mock missing required field.

Expect:

```text
ServiceNowSchemaMismatchError
```

and clear remediation message.

No partial row insert for that page.

---

# 51. README Documentation

Add raw commands for Linux/macOS and Windows PowerShell.

Example Windows:

```powershell
cd backend
python -m app.jobs.initial_servicenow_import --dry-run
python -m app.jobs.initial_servicenow_import --confirm
```

Explain `--allow-rerun`.

---

# 52. Operations Runbook

`docs/operations/SERVICENOW_INITIAL_IMPORT.md`

Suggested structure:

```text
Purpose
Safety guarantees
Prerequisites
Pre-flight checklist
Dry run
Full run
Expected progress output
Verification queries
Rerun behavior
Partial failure recovery
Authentication failure
Schema mismatch
Database failure
Security notes
Handoff to incremental sync
```

---

# 53. Example Verification Queries

Use actual resolved table names.

Document safe examples such as:

```sql
SELECT COUNT(*) FROM <table>;
```

and:

```sql
SELECT MIN(sys_updated_on), MAX(sys_updated_on)
FROM <table>;
```

Also:

```sql
SELECT source_table, COUNT(*)
FROM source_records
WHERE source_name = 'servicenow'
GROUP BY source_table;
```

Do not include sensitive row content in the runbook.

---

# 54. No Full Data Dump

Do not write imported records to JSON/CSV files as a side effect.

The authoritative imported copy is PostgreSQL.

Temporary logs must not contain full records.

---

# 55. Performance Goal

The importer should reasonably support tens/hundreds of thousands of source rows without architectural changes.

That implies:

- pagination
- batch conversion
- batch upsert
- bounded memory
- no loading all records into RAM

---

# 56. Memory Behavior

Process one page at a time.

Do not accumulate all imported records in a Python list.

Audit counters are scalar.

---

# 57. Database Pool

Reuse the Phase 01 SQLAlchemy engine/session infrastructure.

Do not create one new engine per page.

---

# 58. CLI Signal Handling

If practical, handle Ctrl+C gracefully:

- mark current run interrupted/failed
- close client/session
- leave committed batches valid
- print rerun instructions

Do not overengineer OS signal handling if it destabilizes the command.

---

# 59. Security Review

Search tracked project content for the real credentials that appeared in the source planning document.

They must not exist.

Also verify:

- no Basic Auth header logs
- no ServiceNow URL contains embedded username/password
- audit metadata contains no password/token
- exceptions redact secrets

---

# 60. Scope Boundary

When Phase 04 ends, CloudVision has a historical baseline in PostgreSQL.

It still does **not** remain current automatically.

That is Phase 05.

Do not sneak scheduler logic into this phase.

---

# 61. Acceptance Matrix

| Area | Requirement | Expected |
|---|---|---|
| Execution | Manual only | Yes |
| Safety | `--confirm` | Required |
| ServiceNow | HTTP method | GET only |
| Window | Previous one year | Enforced |
| Query | Stable bounded filter | Yes |
| Pagination | Batch/page based | Yes |
| Storage | Upsert by `sys_id` | Yes |
| Duplicates | Rerun | No duplicates |
| Derived fields | Existing values | Preserved |
| Source records | Registered | Yes |
| Audit | Run/table stats | Recorded |
| Failure | Partial run | Recoverable |
| Watermark | Initial handoff | Safe |
| Cancelled records | Imported | Yes |
| Memory | Page bounded | Yes |
| Tests | Mocked ServiceNow | Pass |
| Tests | PostgreSQL integration | Pass |
| Scope | Recurring scheduler | Not implemented |

---

# 62. Completion Report Format

```markdown
## Phase 04 completed

### Implemented
...

### Import command
...

### Historical window behavior
...

### Imported source tables
...

### Upsert and duplicate protection
...

### Audit/provenance
...

### Watermark handoff
...

### Tests
...

### Live verification
...

### Documentation
...

### Deferred to Phase 05
...

### Blockers / assumptions
...
```

---

# 63. Definition of Done

Phase 04 is accepted when a developer can manually import the one-year ServiceNow baseline safely and rerun after failure without creating duplicate source records.

The next phase is:

**Phase 05 — Incremental 30-Minute ServiceNow Synchronization**

---

## Superseded in part by the ChangeForge amendment

This phase remains **historically FINAL**. Specific Change-related contracts in
it are superseded by the accepted ChangeForge amendment:

[`docs/phases/fixservicenow/fixservicenow.implementation.md`](../fixservicenow/fixservicenow.implementation.md)

ChangeForge is **accepted and implemented**; its controlled cutover has not
been run against any environment. What it changes for this phase is listed in
the amendment matrix in `docs/PHASES.md`. Everything
here that ChangeForge does not name remains in force, and Incident, Problem and
Request Item behaviour is unaffected except where a shared structure was
refactored to leave them intact.
