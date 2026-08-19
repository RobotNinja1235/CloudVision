# CloudVision — PHASE_02_IMPLEMENTATION.md

## Phase 02 — ServiceNow Schema Discovery and Read-Only Adapter

This document defines the technical implementation expectations for Phase 02.

The purpose of this phase is to establish a safe, testable, read-only ServiceNow integration and to remove uncertainty about ServiceNow table/field names before database mirroring begins.

---

# 1. Architectural Position

Phase 02 adds this layer:

```text
ServiceNow
    |
    | GET only
    v
ServiceNowAdapter
    |
    +--> Schema Discovery
    |
    +--> Future ingestion phases
```

The frontend is not involved in ServiceNow authentication.

All ServiceNow access occurs server-side.

---

# 2. Recommended Module Structure

```text
backend/app/services/servicenow/
├─ __init__.py
├─ client.py
├─ exceptions.py
├─ models.py
├─ discovery.py
├─ sanitizer.py
└─ source_schema.py
```

And a command module:

```text
backend/app/jobs/
└─ servicenow_discover.py
```

Documentation output:

```text
docs/servicenow/
├─ discovery.json
└─ SCHEMA_DISCOVERY.md
```

Exact filenames can vary slightly if repository conventions from Phase 01 dictate otherwise.

---

# 3. Public Adapter Interface

The adapter should expose a small read-only interface.

Conceptually:

```python
class ServiceNowClient:
    def get_records(
        self,
        table: str,
        *,
        query: str | None = None,
        fields: list[str] | None = None,
        limit: int = 100,
        offset: int = 0,
        display_value: bool | str = False,
    ) -> list[dict[str, Any]]:
        ...

    def get_record(
        self,
        table: str,
        sys_id: str,
        *,
        fields: list[str] | None = None,
    ) -> dict[str, Any]:
        ...

    def table_exists(self, table: str) -> bool:
        ...

    def get_table_sample(
        self,
        table: str,
        *,
        fields: list[str] | None = None,
    ) -> dict[str, Any] | None:
        ...

    def get_dictionary_entries(
        self,
        table: str,
    ) -> list[DictionaryEntry]:
        ...
```

There should be no public write interface.

---

# 4. Low-Level Transport

If a reusable transport helper exists, define it narrowly.

Bad:

```python
request(method: str, ...)
```

Preferred:

```python
_get(...)
```

or enforce:

```python
if method != "GET":
    raise ReadOnlyViolation(...)
```

Even internal code should make write operations difficult.

---

# 5. Read-Only Violation Exception

Create a dedicated exception such as:

```python
class ServiceNowReadOnlyViolation(RuntimeError):
    pass
```

If any code attempts to invoke a disallowed method, raise before network I/O.

Unit tests should assert that mocked HTTP transport receives zero calls.

---

# 6. Authentication

Use settings from Phase 01.

Recommended client creation:

```python
httpx.Client(
    base_url=settings.servicenow_url,
    auth=httpx.BasicAuth(
        settings.servicenow_username,
        settings.servicenow_password.get_secret_value(),
    ),
    timeout=...
)
```

Do not embed credentials in URL.

Do not include them in `repr`.

Consider constructing auth only inside the adapter factory.

---

# 7. Timeouts

Define explicit timeouts.

Example:

```text
connect = 10s
read = 30s
write = 10s
pool = 10s
```

The exact values may be configurable.

Even though GET is read-only, HTTPX still has a write timeout for transmitting request bytes.

---

# 8. Retry Policy

Keep retries conservative.

Retry only safe GET operations and only for selected transient failures:

```text
429
502
503
504
connection reset
temporary connect timeout
```

Do not automatically retry:

```text
400
401
403
404
```

Respect `Retry-After` when practical.

Use bounded exponential backoff.

For discovery, 2-3 attempts total is sufficient.

Do not add a large retry framework unless needed.

---

# 9. ServiceNow Response Model

ServiceNow Table API commonly returns:

```json
{
  "result": [...]
}
```

Create a small parser that validates:

- body is JSON
- top-level result exists
- result is list for list operations
- result is object for record operation where expected

Malformed data should raise a typed integration error.

Do not let KeyError/TypeError leak as API behavior.

---

# 10. Exception Hierarchy

Recommended:

```text
ServiceNowError
├─ ServiceNowAuthenticationError
├─ ServiceNowAuthorizationError
├─ ServiceNowNotFoundError
├─ ServiceNowRateLimitError
├─ ServiceNowUnavailableError
├─ ServiceNowResponseError
└─ ServiceNowReadOnlyViolation
```

Keep exception messages sanitized.

---

# 11. Sanitization

Create helpers to sanitize:

- base URL
- path
- headers
- exception strings

Never include:

```text
Authorization
password
full DATABASE_URL
Basic <token>
```

A safe diagnostic example:

```text
GET /api/now/table/incident failed with HTTP 401
```

---

# 12. Table API URL Construction

Build paths by table name:

```text
/api/now/table/{table}
```

URL-encode safely.

Validate table identifier with a conservative pattern if useful:

```text
[a-zA-Z0-9_]+
```

Reject suspicious path traversal.

Do not accept arbitrary full URLs from calling code.

---

# 13. Query Parameter Builder

Support only known Table API parameters.

Conceptually:

```python
params = {
    "sysparm_query": query,
    "sysparm_fields": ",".join(fields),
    "sysparm_limit": limit,
    "sysparm_offset": offset,
    "sysparm_display_value": "false",
}
```

Omit null values.

Raw values should be the default.

---

# 14. Pagination Foundation

Prepare an iterator/generator for later phases.

Concept:

```python
def iter_records(..., page_size: int = 100):
    offset = 0

    while True:
        page = get_records(..., limit=page_size, offset=offset)

        if not page:
            break

        yield from page

        if len(page) < page_size:
            break

        offset += page_size
```

Do not use it to pull the full year in Phase 02.

Unit-test boundary conditions.

---

# 15. Metadata Discovery Strategy

Use multiple evidence levels.

## Level A — Dictionary metadata

When available, query ServiceNow dictionary metadata read-only.

Potential source:

```text
sys_dictionary
```

or another supported metadata endpoint.

Only use it if the configured user has read access.

Fields of interest:

```text
name
element
column_label
internal_type
reference
max_length
active
```

The exact metadata fields should be validated.

## Level B — Table sample

If metadata is inaccessible:

- make a one-record table query
- inspect returned keys
- use known candidate field names
- query specific fields to verify existence

## Level C — Explicit unresolved result

If neither method can verify a required field, mark it unresolved.

Do not guess.

---

# 16. Logical Dataset Model

Define logical source identifiers:

```python
class LogicalDataset(str, Enum):
    PROBLEMS = "problems"
    CHANGES = "changes"
    INCIDENTS = "incidents"
    REQUEST_ITEMS = "request_items"
```

These are CloudVision concepts.

They are not ServiceNow table names.

This allows future code to refer to:

```text
changes
```

while source configuration maps it to the actual ServiceNow table.

---

# 17. Candidate Table Strategy

Seed discovery with candidates based on the project document, but treat them only as candidates.

Examples:

```text
Problems:
- problem

Changes:
- change_request
- request_change

Incidents:
- incident

Request items:
- sc_req_item
- item_req_sc
```

It is acceptable to include additional plausible candidates only if there is evidence from the instance.

Do not silently select the first table that returns HTTP 200 if it does not match the intended semantic data.

---

# 18. Table Verification

A table can be marked `verified` when enough evidence exists, for example:

- endpoint exists
- sample record schema fits expected domain
- expected key fields exist
- table metadata confirms label/type

Store verification evidence.

Example:

```json
{
  "internal_name": "change_request",
  "status": "verified",
  "evidence": [
    "table_api_accessible",
    "contains_number",
    "contains_state",
    "contains_planned_start",
    "contains_planned_end"
  ]
}
```

---

# 19. Field Discovery Model

Recommended dataclass/Pydantic model:

```python
class DiscoveredField(BaseModel):
    logical_name: str
    internal_name: str | None
    label: str | None = None
    internal_type: str | None = None
    reference: str | None = None
    status: Literal["verified", "candidate", "unresolved"]
    evidence: list[str] = []
```

Do not rely on labels for future database column names.

---

# 20. Table Discovery Model

Example:

```python
class DiscoveredTable(BaseModel):
    logical_dataset: LogicalDataset
    internal_name: str | None
    status: Literal["verified", "needs_review", "unresolved"]
    fields: dict[str, DiscoveredField]
    candidates: list[str] = []
    evidence: list[str] = []
    notes: list[str] = []
```

---

# 21. Discovery Result

Top-level model:

```python
class ServiceNowDiscoveryResult(BaseModel):
    generated_at: datetime
    instance_host: str
    tables: dict[LogicalDataset, DiscoveredTable]
    warnings: list[str]
```

`instance_host` must not contain embedded credentials.

---

# 22. Change-Specific Logical Fields

Discover these logical fields:

```text
sys_id
sys_created_on
sys_updated_on
number
state
active
short_description
description
planned_start
planned_end
planned_duration
assignment_group
assigned_to
service
implementation_plan
close_notes or equivalent if useful
```

The project specifically depends later on:

- start
- end
- duration
- state transitions
- team
- activity text

Give these higher discovery priority.

---

# 23. State Mapping Discovery

ServiceNow state fields may return raw codes such as integers/strings.

The later project logic needs semantic states:

```text
Implement / In Progress
Closed
Cancelled
```

Discovery should attempt to capture:

```json
{
  "raw_value": "3",
  "display_value": "Closed"
}
```

Potential strategies:

- query display values for a small record sample
- inspect choice metadata if readable
- query choice metadata read-only

Do not use hard-coded state numbers based on generic ServiceNow knowledge.

The target instance is the source of truth.

---

# 24. Choice Metadata

If access permits, inspect choice definitions for relevant fields.

Potential metadata table:

```text
sys_choice
```

Use read-only queries.

Filter narrowly by:

```text
name=<table>
element=<state field>
```

Record:

- value
- label
- inactive flag if available
- language if relevant

If unavailable, mark state mapping partially verified.

---

# 25. Date/Time Metadata

For discovered timestamp fields, document:

- internal field
- internal type
- sample raw format
- sample display format if useful
- timezone assumptions that still need verification

Do not perform actual duration math in this phase.

---

# 26. Reference Fields

For fields such as:

```text
assignment_group
assigned_to
business_service
company
caller_id
requested_for
```

document whether raw API output is:

- sys_id string
- `{link, value}` object
- display string

The database mirror later should preserve stable source identity rather than only display names.

---

# 27. Request Item Semantics

If `sc_req_item` is the validated table, document whether additional parent request/catalog item information may be needed later.

For example:

```text
request
cat_item
requested_for
opened_by
priority
state
assignment_group
```

If the user's intended "urgent request" behavior appears to live in a custom table rather than standard RITM, document that and mark it for review.

Do not force the standard model if the demo instance proves otherwise.

---

# 28. Incident Conversation Data

The planning document mentions customer/team dialogue in incidents.

Discovery should determine whether fields such as:

```text
comments
work_notes
comments_and_work_notes
```

are directly available through the selected API/user permissions.

Do not attempt full journal history ingestion in Phase 02.

Just document availability and likely future method.

---

# 29. Live Discovery Command

Recommended implementation:

```text
backend/app/jobs/servicenow_discover.py
```

Run:

```bash
python -m app.jobs.servicenow_discover
```

Flow:

1. Load settings.
2. Validate required ServiceNow settings.
3. Instantiate read-only client.
4. Execute a basic GET connectivity check.
5. Discover logical datasets.
6. Discover required fields.
7. Discover state choices where possible.
8. Write JSON.
9. Write Markdown.
10. Exit non-zero if connection/authentication fails.
11. Exit success with warnings if some optional mappings remain unresolved.

No database changes are required.

---

# 30. Connectivity Check

Use a harmless query.

For example:

- one candidate known system table with limit 1, or
- the first configured candidate table

Do not retrieve large payloads.

Connection success should prove:

- DNS/HTTPS works
- authentication works
- Table API is accessible

---

# 31. Markdown Report Template

Recommended:

```markdown
# ServiceNow Schema Discovery

Generated: ...
Instance: ...

## Summary

| Logical dataset | Internal table | Status |
|---|---|---|
| Problems | ... | ... |
| Changes | ... | ... |
| Incidents | ... | ... |
| Request items | ... | ... |

## Changes

### Table
...

### Required fields

| Logical field | Internal field | Type | Status | Notes |
|---|---|---|---|---|
| sys_id | ... | ... | verified | ... |

### State mapping

| Raw value | Display value |
|---|---|
| ... | ... |

## Naming inconsistencies resolved
...

## Needs review
...
```

No credentials.

---

# 32. JSON Report Stability

The JSON output will be consumed by later phases.

Therefore:

- keep it versioned
- include a schema version

Example:

```json
{
  "discovery_schema_version": 1
}
```

If future changes are needed, bump the version.

---

# 33. Approved Source Mapping

Do not make Phase 03 depend on parsing Markdown.

Use structured JSON or a Python/YAML config.

Recommended process:

```text
discovery.json
    |
    v
validated source mapping
    |
    v
Phase 03 schema generation
```

If all required mappings are verified automatically, the discovery JSON itself may act as the approved input.

If ambiguity exists, add an explicit review/override file such as:

```text
config/servicenow_source_overrides.yaml
```

Do not modify generated discovery output by hand if avoidable.

---

# 34. Override File Design

Optional format:

```yaml
changes:
  table: change_request
  fields:
    planned_start: start_date
    planned_end: end_date
```

This file contains schema mapping only.

Never credentials.

Discovery output plus override produces a final validated mapping.

---

# 35. Source Schema Resolver

Create a resolver that combines:

1. discovery result
2. optional approved overrides

and returns:

```python
ResolvedServiceNowSchema
```

The resolver should reject required mappings that remain unresolved.

Future phases use only resolved mappings.

---

# 36. Required vs Optional Fields

Mark fields by importance.

## Required for every source table

```text
sys_id
sys_updated_on
```

## Strongly required

Depends on dataset:

Changes:
- state
- planned start
- planned end
- title/description

Incidents:
- number
- state
- priority
- created/opened
- assignment team

Problems:
- number
- state
- title/description

Request items:
- number
- state
- requester/customer
- priority/urgency if applicable

Missing required fields should prevent the source mapping from being considered ready for Phase 03.

---

# 37. Tests — HTTP Layer

Use `httpx.MockTransport`, `respx`, or equivalent.

Test:

### Success
GET returns result.

### 401
Raise `ServiceNowAuthenticationError`.

### 403
Raise `ServiceNowAuthorizationError`.

### 404
Raise `ServiceNowNotFoundError`.

### 429
Retry if configured, then raise rate-limit error.

### 503
Retry bounded number of times.

### invalid JSON
Raise response error.

### missing `result`
Raise response error.

---

# 38. Tests — Read-Only Guarantee

Test at two levels.

## Public interface

Assert no method names such as:

```text
create
update
delete
patch
post
put
```

exist for records.

## Transport

If internal `_request` accepts a method, then:

```python
with pytest.raises(ServiceNowReadOnlyViolation):
    client._request("POST", ...)
```

and assert transport call count remains zero.

Prefer no general `_request` method at all.

---

# 39. Tests — Discovery

Fixture examples should simulate:

- expected standard table
- alternate table candidate
- missing candidate
- dictionary available
- dictionary forbidden
- ambiguous fields
- state choice values
- missing planned end
- reference field metadata

The discovery engine should produce predictable status values.

---

# 40. Tests — Secret Redaction

Construct an exception containing a fake password/token and verify sanitized logs/error messages exclude it.

Use obviously fake test values.

Example:

```text
TEST_ONLY_SECRET_123
```

Search captured logs and API-visible messages.

---

# 41. Lint / Type Quality

Keep code typed.

Use:

```text
ruff
pytest
```

If mypy/pyright was not introduced in Phase 01, do not add it solely for this phase unless desired.

Avoid `Any` at public boundaries where models can be used, but ServiceNow raw payload dictionaries may reasonably use `Any`.

---

# 42. README Changes

Document exact live command.

Example:

```bash
cd backend
python -m app.jobs.servicenow_discover
```

Document output location.

Warn:

- credentials belong in `.env`
- discovery is read-only
- this phase performs small metadata/sample reads
- it does not perform the full one-year import

---

# 43. `.env.example` Changes

Potential additions:

```dotenv
SERVICENOW_URL=
SERVICENOW_USERNAME=
SERVICENOW_PASSWORD=
SERVICENOW_TIMEOUT_SECONDS=30
SERVICENOW_DISCOVERY_LIMIT=1
```

Keep username/password blank.

---

# 44. No Database Domain Migration Yet

Phase 02 should not create mirror tables.

If a tiny generic integration audit table was not already planned, defer it.

The canonical database schema will be built in Phase 03 after discovery is known.

This avoids encoding wrong ServiceNow field names into migrations.

---

# 45. No Scheduled Jobs Yet

The discovery command is manual.

Do not schedule it.

The later 30-minute sync is a different responsibility.

---

# 46. No Initial Import Yet

Do not retrieve the previous year's records.

Only small metadata/sample queries are permitted in live discovery.

This keeps the phase fast and safe.

---

# 47. Example Discovery Result — Illustrative Only

Do not copy these values as truth.

```json
{
  "discovery_schema_version": 1,
  "generated_at": "2026-01-01T00:00:00Z",
  "instance_host": "example.service-now.com",
  "tables": {
    "changes": {
      "internal_name": null,
      "status": "needs_review",
      "candidates": [
        "change_request",
        "request_change"
      ]
    }
  }
}
```

Real values must come from the configured instance.

---

# 48. Failure Semantics

## Connection failure

No report should be overwritten with an empty "successful" result.

Write failure details only to logs/temporary output.

Exit non-zero.

## Partial metadata access

If Table API works but dictionary metadata is forbidden:

- continue with fallback discovery
- mark confidence/status accordingly
- generate report with warning

## One logical dataset unresolved

Generate the report and mark it unresolved.

Do not invent mapping.

---

# 49. Existing Discovery Artifact Handling

If discovery files already exist:

- write atomically
- preferably write temp file then replace
- optionally save timestamped history only if it does not create clutter

Do not leave a half-written JSON file after failure.

---

# 50. Source Mapping Versioning

Include:

```text
discovery_schema_version
source_mapping_version
```

or equivalent.

Later migrations can record which source mapping generated the mirror schema.

This improves auditability.

---

# 51. Phase 02 End-to-End Manual Verification

From the Phase 01 working repository:

1. Put demo ServiceNow values in local `.env`.
2. Start backend prerequisites if needed.
3. Run backend tests.
4. Execute discovery command.
5. Confirm only GET requests are logged.
6. Open `SCHEMA_DISCOVERY.md`.
7. Confirm logical datasets are mapped or explicitly unresolved.
8. Inspect change state choices.
9. Confirm planned start/end are identified or flagged.
10. Confirm no password/token appears in output.
11. Remove/blank credentials and re-run unit tests.
12. Confirm repository contains no real credentials.

---

# 52. Acceptance Matrix

| Area | Requirement | Expected |
|---|---|---|
| Client | GET records | Works |
| Client | Pagination foundation | Works |
| Client | POST/PATCH/PUT/DELETE | Blocked |
| Security | Credentials in frontend | None |
| Security | Credentials in report | None |
| Discovery | Problems table | Verified or explicit unresolved |
| Discovery | Change table | Verified or explicit unresolved |
| Discovery | Incident table | Verified or explicit unresolved |
| Discovery | Request item table | Verified or explicit unresolved |
| Discovery | `sys_id` | Verified |
| Discovery | `sys_updated_on` | Verified |
| Changes | planned start/end | Verified or flagged |
| Changes | state mapping | Documented |
| Changes | team field | Documented or flagged |
| Tests | Unit suite | Pass |
| Tests | Phase 01 regression | Pass |
| Scope | Full historical import | Not implemented |
| Scope | DB mirror schema | Not implemented |

---

# 53. Completion Report

Claude Code must end with:

```markdown
## Phase 02 completed

### Implemented
...

### ServiceNow datasets discovered
...

### Important field mappings
...

### Naming inconsistencies resolved
...

### Ambiguities requiring review
...

### Read-only safeguards
...

### Files created/changed
...

### Tests
...

### Live discovery
...

### Deferred to Phase 03
...

### Blockers / assumptions
...
```

---

# 54. Definition of Done

Phase 02 is complete when the repository has a safe ServiceNow read layer and enough verified source-schema knowledge to begin designing the canonical PostgreSQL schema without guessing.

The phase must end before the historical import.

The next phase is:

**Phase 03 — Canonical Database Schema and Provenance**
