# CloudVision — PHASE_02_PROMPT.md

## Phase 02 — ServiceNow Schema Discovery and Read-Only Adapter

You are implementing **Phase 02 only** of the CloudVision project.

Before making any changes, read completely:

1. `PROJECT_SPEC.md`
2. `PHASES.md`
3. `PHASE_02_PROMPT.md`
4. `PHASE_02_IMPLEMENTATION.md`

Also inspect the repository produced by Phase 01 and preserve its architecture, conventions, test setup, configuration model, logging, and security rules.

Do not implement Phase 03 or later functionality in this phase.

---

# 1. Objective

Build the first real source-system integration for CloudVision:

- a **strictly read-only ServiceNow adapter**
- a **schema/table discovery process**
- a **validated source configuration**
- a **human-readable discovery report**
- tests proving that CloudVision cannot write to ServiceNow

The most important result of this phase is certainty about the actual ServiceNow internal table names and internal column names that CloudVision will mirror in later phases.

Do not create the final ServiceNow mirror tables yet.

Do not run the one-year historical import yet.

---

# 2. Why This Phase Exists

The project planning document uses several names inconsistently, including:

- `request_change`
- `change_request`
- `item_req_sc`
- request item / requested item terminology
- `sys_updated_on`
- `on_updated_sys`

CloudVision must not guess.

The implementation must inspect the configured ServiceNow instance and determine the real internal names.

Labels are not acceptable as database identities.

For every source table and field, we need the internal ServiceNow name.

---

# 3. Non-Negotiable ServiceNow Rule

CloudVision is **read-only** toward ServiceNow.

The ServiceNow adapter may support only safe read operations.

Allowed HTTP methods:

```text
GET
```

Disallowed HTTP methods:

```text
POST
PUT
PATCH
DELETE
```

Do not create helper functions for writes "for future use".

Do not expose generic request methods that could easily be used for writes.

The architecture should make accidental writes difficult.

---

# 4. Security

Read ServiceNow connection values only from backend environment configuration:

```text
SERVICENOW_URL
SERVICENOW_USERNAME
SERVICENOW_PASSWORD
```

Never:

- commit real credentials
- print passwords
- log Authorization headers
- return credentials from an endpoint
- send credentials to the frontend
- place credentials in generated reports

Use HTTP Basic Authentication or the authentication method already configured for the demo instance, but keep authentication details behind the adapter.

---

# 5. Required ServiceNow Datasets to Discover

Discover the actual internal table identity for these logical datasets:

## A. Problems

Logical meaning:

Operational problems/outages reported inside the company.

Expected concept:

```text
problem
```

Do not assume until validated.

## B. Change Activities

Logical meaning:

Planned operational activities such as:

- maintenance
- upgrades
- migration
- decommissioning
- deployment
- DR/failover
- backup/restore
- certificate renewal
- remediation

The planning material refers to this dataset using both:

```text
request_change
change_request
```

Determine the correct ServiceNow internal table.

## C. Incidents

Logical meaning:

Customer tickets/incidents.

Expected concept:

```text
incident
```

Do not assume until validated.

## D. Request Items

Logical meaning:

Customer resource/service requests.

The planning material refers to:

```text
item_req_sc
```

Determine the real ServiceNow internal table.

It may be a standard table or a custom table; discover it rather than guessing.

---

# 6. Required Fields to Discover

For each validated table, determine which internal fields provide the information CloudVision needs.

At minimum investigate:

```text
sys_id
sys_updated_on
sys_created_on
number
state
active
short_description
description
assignment_group
assigned_to
service / business_service or equivalent
customer/company/requester/caller where relevant
priority where relevant
start date/time where relevant
end date/time where relevant
duration where relevant
implementation/steps/work notes style fields where relevant
```

The exact set differs by table.

For change activities specifically, discover the actual internal fields for:

- planned start
- planned end
- duration
- state
- activity title
- short description
- full description
- implementation plan / implementation steps
- assignment group/team
- service
- related customer if applicable

Do not silently choose a similarly named field just because it looks plausible.

Record confidence and evidence in the discovery report.

---

# 7. Discovery Strategy

Implement a discovery command that uses read-only ServiceNow APIs.

Preferred strategy:

1. Validate base URL/authentication.
2. Verify each candidate table using safe read queries.
3. Inspect metadata where available.
4. Query a very small number of records for structural confirmation.
5. Compare candidate fields.
6. Produce a final structured report.

Avoid downloading large datasets during discovery.

Use small limits such as:

```text
sysparm_limit=1
```

or a similarly safe metadata query.

---

# 8. ServiceNow Adapter

Create a dedicated server-side package:

```text
backend/app/services/servicenow/
```

Recommended files:

```text
__init__.py
client.py
models.py
exceptions.py
discovery.py
config.py
```

Exact naming may vary if consistent with Phase 01 architecture.

The adapter should expose narrowly scoped read operations such as:

```python
get_records(...)
get_record(...)
table_exists(...)
get_table_sample(...)
get_dictionary_entries(...)
```

Avoid one unrestricted method like:

```python
request(method, url, ...)
```

that accepts arbitrary methods.

If an internal low-level helper exists, it must enforce `GET` only.

---

# 9. HTTP Client Requirements

Use `httpx`.

Requirements:

- connection timeout
- read timeout
- safe retry behavior for transient GET failures
- pagination support foundation
- explicit status-code handling
- structured errors
- no credential leakage

Do not retry indefinitely.

Do not retry authentication failures as if they were transient.

---

# 10. Authentication Failure Behavior

If credentials are invalid:

- fail clearly
- report that authentication failed
- do not expose the password
- do not include raw Authorization headers
- do not create partial validated configuration

---

# 11. Table API Support

The adapter must support safe Table API reads.

Example conceptual request:

```text
GET /api/now/table/<table>
```

Support query parameters such as:

```text
sysparm_query
sysparm_fields
sysparm_limit
sysparm_offset
sysparm_display_value
```

Do not hard-code a specific table.

Do not request all fields when discovery only needs a subset.

---

# 12. Metadata / Dictionary Discovery

Where the instance permits it, inspect ServiceNow metadata/dictionary information through read-only APIs.

The goal is to identify:

- internal table name
- field internal name
- label
- type
- reference target where applicable
- max length where useful
- whether field exists

If access to dictionary metadata is restricted, use a fallback strategy based on:

- known candidate fields
- sample record keys
- table API behavior

The discovery tool must state clearly when a field was verified directly versus inferred from sample record structure.

---

# 13. Discovery Output

Create a machine-readable discovery output and a human-readable report.

Recommended output directory:

```text
docs/servicenow/
```

Create:

```text
docs/servicenow/discovery.json
docs/servicenow/SCHEMA_DISCOVERY.md
```

Do not include credentials.

---

# 14. `discovery.json`

Recommended structure:

```json
{
  "generated_at": "ISO-8601",
  "instance": "sanitized-hostname-only",
  "tables": {
    "problems": {
      "internal_name": "problem",
      "verified": true,
      "fields": {
        "sys_id": {
          "internal_name": "sys_id",
          "type": "string",
          "verified": true
        }
      }
    }
  }
}
```

Add useful metadata without storing sensitive data.

---

# 15. Human-Readable Schema Report

`SCHEMA_DISCOVERY.md` should summarize:

- logical dataset
- validated ServiceNow internal table
- table verification method
- required field mapping
- field type if known
- unresolved fields
- ambiguous candidates
- notes that affect Phase 03 schema generation

Include a specific section:

```text
Naming inconsistencies resolved
```

For example:

```text
Planning name: request_change
Validated internal table: <actual result>
```

Do not fabricate results.

---

# 16. Validated Runtime Source Configuration

After discovery, create a configuration mechanism for validated table mappings.

Recommended file:

```text
backend/app/services/servicenow/source_schema.py
```

or a data file such as:

```text
config/servicenow_sources.yaml
```

However, do not hard-code values before discovery.

Recommended approach:

- ship defaults only for logical dataset identifiers
- generate or manually approve actual table mappings from discovery output
- runtime code loads the approved mapping

Example logical identifiers:

```text
problems
changes
incidents
request_items
```

The rest of CloudVision should use logical dataset identifiers, while the adapter knows the actual ServiceNow table names.

---

# 17. Approval Boundary

Discovery results can contain ambiguity.

If more than one table or field is plausible, do not silently select one.

Mark it as:

```text
needs_review
```

and include candidates.

The phase can still complete if the unresolved ambiguity is clearly documented and blocks only the exact later feature that needs it.

---

# 18. Read-Only Enforcement Tests

Implement tests that prove write operations are unavailable or blocked.

At minimum:

1. Public adapter API has no `create_record`.
2. Public adapter API has no `update_record`.
3. Public adapter API has no `delete_record`.
4. Low-level HTTP transport rejects any method other than GET.
5. A malicious/accidental call with `POST` cannot leave the adapter.
6. Logs do not include Basic Auth secrets.

These tests are critical.

---

# 19. Unit Tests

Create deterministic unit tests using mocked HTTP responses.

Test at minimum:

- successful GET
- authentication failure
- table not found
- malformed ServiceNow response
- timeout
- 429/rate limit handling
- transient 5xx handling
- query parameter encoding
- field selection
- pagination mechanism
- read-only enforcement
- metadata parsing
- discovery ambiguity

Do not require a real ServiceNow instance for the normal unit test suite.

---

# 20. Optional Live Discovery Command

Create an explicit command for the configured demo ServiceNow instance.

Recommended:

```bash
python -m app.services.servicenow.discovery
```

or:

```bash
python -m app.jobs.servicenow_discover
```

It must run only when the developer explicitly executes it.

Do not run discovery during:

- backend startup
- migrations
- tests
- frontend startup

---

# 21. Suggested Command Behavior

Example:

```bash
cd backend
python -m app.jobs.servicenow_discover
```

Expected console output:

```text
CloudVision ServiceNow Schema Discovery

Connection: OK

Problems: verified
Change activities: verified / needs review
Incidents: verified
Request items: verified / needs review

Report written to:
docs/servicenow/SCHEMA_DISCOVERY.md
docs/servicenow/discovery.json
```

Never print username/password.

---

# 22. Pagination Foundation

Even though Phase 02 performs only tiny reads, prepare the adapter for future pagination.

ServiceNow Table API pagination should be encapsulated.

Do not yet perform the historical one-year import.

Add unit tests showing that a paginated read can move through pages safely.

---

# 23. Display Values

CloudVision ultimately needs raw source values for deterministic database storage.

During discovery:

- prefer raw/internal values
- use display values only as supplementary evidence

Do not design the future database around human-readable labels.

For example, a state value may be numeric internally while ServiceNow displays text.

Record both only when useful for understanding the mapping.

---

# 24. State Discovery

For each relevant table, especially change activities:

Determine:

- internal state field name
- stored raw values
- human-readable display values
- whether "Implement" exists
- whether "Closed" exists
- whether "Cancelled" exists

If the instance uses numeric values, record the mapping.

This is required before later actual-start/end logic is implemented.

Do not implement the derived timing logic in Phase 02.

---

# 25. Change Date Field Discovery

For the activity/change table, carefully determine:

- planned start field
- planned end field
- planned duration field if present
- whether timestamps are stored in UTC
- ServiceNow display timezone behavior

The planning document uses names such as:

```text
date_start
date_end
duration
```

Do not assume those exact internal names.

Document the real result.

---

# 26. Team Field Discovery

CloudVision later needs team-based dashboards and calendar labels.

For change activities, identify the best authoritative field for the responsible team.

Potential examples could include:

```text
assignment_group
u_team
support_group
```

Do not assume.

Document:

- field internal name
- type
- reference target
- whether raw value is sys_id
- how display name can be retrieved

---

# 27. Service Field Discovery

For incidents/changes/problems, inspect likely service references.

Potential concepts:

```text
business_service
service
cmdb_ci
```

Determine which fields are actually present and meaningful.

Do not create a final cross-table service model in this phase.

Only document source structure.

---

# 28. Request Item Discovery

The user planning document uses `item_req_sc`, which may not be the actual standard ServiceNow internal name.

Investigate the intended table using evidence from the instance.

Document:

- validated table
- request number
- priority/urgency field
- requester/customer
- service/catalog item
- state
- timestamps
- assignment team

If more than one request-related table is needed to reconstruct the intended information, document that clearly.

Do not silently simplify it.

---

# 29. Incident Discovery

Determine fields useful later for:

- ticket number
- customer/requester
- service
- assignment team
- priority
- state
- opened timestamp
- updated timestamp
- resolved/closed timestamp
- description
- comments/work notes availability if accessible

Do not ingest full incident history yet.

---

# 30. Problem Discovery

Determine fields useful later for:

- problem number
- title/short description
- full description
- state
- service
- assignment team
- opened/created
- updated
- resolved/closed
- related incidents if accessible

Do not implement outage analytics yet.

---

# 31. Secret-Safe Diagnostics

Create helper functions for error messages that sanitize URLs and headers.

Allowed example:

```text
ServiceNow request failed: GET /api/now/table/problem -> 401
```

Not allowed:

```text
https://admin:password@example.service-now.com/...
Authorization: Basic ...
```

---

# 32. API Endpoint — Optional Discovery Status

You may add a safe internal backend endpoint such as:

```text
GET /api/servicenow/discovery-status
```

only if it reads local discovery artifacts and exposes no credentials.

This is optional.

Do not create an endpoint that triggers live discovery remotely unless there is a strong reason.

Manual CLI execution is preferred.

---

# 33. No Frontend Feature Required

Phase 02 does not require a ServiceNow management UI.

At most, keep the existing Phase 01 frontend working.

Do not add credentials forms or ServiceNow write controls.

---

# 34. Update README

Add a section:

```text
ServiceNow Schema Discovery
```

Document:

- required environment variables
- read-only policy
- command to run discovery
- output files
- how ambiguity is represented
- that Phase 02 does not import historical data

Do not include real credentials.

---

# 35. Update `.env.example`

Keep placeholders only.

Ensure these variables exist:

```text
SERVICENOW_URL=
SERVICENOW_USERNAME=
SERVICENOW_PASSWORD=
```

If additional safe settings are needed, add them, for example:

```text
SERVICENOW_TIMEOUT_SECONDS=30
SERVICENOW_PAGE_SIZE=100
```

No real values.

---

# 36. Logging

Add ServiceNow adapter logging without sensitive information.

Useful fields:

```text
component=servicenow
operation=get_records
table=<sanitized table>
status_code=<status>
elapsed_ms=<value>
```

Do not log:

- passwords
- authorization
- full query bodies containing sensitive customer data
- full record payloads by default

---

# 37. What NOT to Implement in Phase 02

Do not implement:

- ServiceNow DB mirror tables
- one-year import
- 30-minute sync
- sync watermarks
- derived actual dates
- actual duration calculations
- AI classification
- WhatsApp ingestion
- Grafana ingestion
- RAG
- dashboards
- calendar
- DCI page
- organization editor

---

# 38. Required Verification

Before declaring Phase 02 complete:

## Adapter

- GET works against mocked ServiceNow.
- GET works against the configured demo instance when live verification is run.
- POST is impossible or rejected.
- PUT is impossible or rejected.
- PATCH is impossible or rejected.
- DELETE is impossible or rejected.

## Discovery

- candidate source tables are inspected
- exact internal names are recorded where verified
- exact required field names are recorded where verified
- unresolved ambiguity is explicit
- state value mappings are documented
- change start/end fields are documented

## Security

- no credential appears in Git-tracked files
- no credential appears in reports
- no credential appears in test snapshots
- frontend has no ServiceNow credential access

## Tests

- backend tests pass
- Phase 01 tests still pass
- lint passes

---

# 39. Final Response Required From Claude Code

Use this exact structure:

```markdown
## Phase 02 completed

### Implemented
- ...

### ServiceNow datasets discovered
- Problems: ...
- Change activities: ...
- Incidents: ...
- Request items: ...

### Important field mappings
- ...

### Naming inconsistencies resolved
- ...

### Ambiguities requiring review
- ...

### Read-only safeguards
- ...

### Files created/changed
- ...

### Tests
- ...

### Live discovery
- Run / Not run
- Result: ...

### Deferred to Phase 03
- ServiceNow mirror schema
- one-year import
- ...

### Blockers / assumptions
- ...
```

If live discovery could not be performed because credentials or connectivity were unavailable, say so clearly.

Do not invent discovery results.

---

# 40. Definition of Done

Phase 02 is complete only when:

- ServiceNow integration is structurally read-only.
- Candidate source tables have been inspected.
- Exact internal names are documented where verified.
- Exact field mappings are documented where verified.
- State values are understood enough for future synchronization logic.
- Change planned start/end fields are identified or explicitly unresolved.
- Discovery artifacts contain no secrets.
- Unit tests prove read-only behavior.
- Phase 01 remains functional.
- No historical import has started yet.

After this phase, proceed to **Phase 03 — Canonical Database Schema and Provenance** only after explicit approval.
