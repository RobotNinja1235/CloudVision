# CloudVision — PHASE_03_PROMPT.md

## Phase 03 — Canonical Database Schema and Provenance

You are implementing **Phase 03 only** of the CloudVision project.

Before making any changes, read completely:

1. `PROJECT_SPEC.md`
2. `PHASES.md`
3. `PHASE_03_PROMPT.md`
4. `PHASE_03_IMPLEMENTATION.md`

Also inspect:

- the repository produced by Phase 01
- the ServiceNow adapter and discovery artifacts produced by Phase 02
- `docs/servicenow/discovery.json`
- `docs/servicenow/SCHEMA_DISCOVERY.md`
- any approved ServiceNow schema override file created in Phase 02

Treat the validated ServiceNow schema discovery as the source of truth for ServiceNow table and column names.

Do not guess source table names or source field names.

Do **not** implement the one-year historical import yet. That belongs to Phase 04.

---

# 1. Objective

Build the canonical PostgreSQL schema that CloudVision will use for the rest of the project.

This phase must create a database model that clearly separates:

1. raw/source facts
2. source import provenance
3. normalized identities
4. cross-source correlation
5. derived CloudVision fields
6. future AI/classification metadata
7. synchronization metadata

The schema must be safe for repeated imports and future incremental synchronization.

Duplicate protection must be enforced by PostgreSQL constraints wherever possible, not only by Python code.

---

# 2. Core Modeling Principle

CloudVision combines information from multiple sources:

```text
ServiceNow
WhatsApp exports
Grafana
CloudVision-local organization data
AI-derived metadata
```

The same real-world event may appear in multiple sources.

The database must not merge raw facts destructively.

Instead:

```text
Source fact
   |
   +--> provenance
   |
   +--> normalized/correlated identity
   |
   +--> derived interpretation
```

CloudVision must always be able to answer:

- Where did this value come from?
- Which source record/message supports it?
- Was this value copied from the source or calculated locally?
- Was this relationship deterministic or inferred?
- Which import/sync run created or updated it?

---

# 3. Non-Negotiable Rules

## 3.1 ServiceNow remains read-only

This phase creates database tables only.

Do not modify ServiceNow.

Do not add ServiceNow write methods.

## 3.2 Preserve ServiceNow internal names

For every ServiceNow mirror table:

```text
PostgreSQL table name = validated ServiceNow internal table name
PostgreSQL source column name = validated ServiceNow internal field name
```

Do not use labels.

Do not rename `sys_updated_on` into a custom alias.

If the planning material previously used a wrong name such as `on_updated_sys`, do not create a second incorrect source column.

## 3.3 Stable source identity

For ServiceNow:

```text
sys_id
```

is the stable source record identity.

Use database uniqueness to prevent duplicate source rows.

## 3.4 Source and local fields must remain distinguishable

CloudVision-only fields may be stored in the ServiceNow mirror table if required by the project, but they must:

- be explicitly documented
- use approved local names
- never be confused with ServiceNow source fields

## 3.5 Do not model source labels as identities

Examples:

- employee display name is not unique
- ServiceNow reference display text is not a stable identity
- WhatsApp message text is not unique
- ServiceNow record number may not be globally unique across every table

Use real stable keys and table-scoped identities.

---

# 4. Required ServiceNow Mirror Tables

Use the **validated internal ServiceNow table names** from Phase 02.

The logical datasets are:

- Problems
- Change activities
- Incidents
- Request items

The actual table names must come from discovery.

Examples from the planning material may include:

```text
problem
change_request
incident
sc_req_item
```

but these are examples only.

Do not hard-code a table name merely because it is common in ServiceNow.

If a required logical dataset remains unresolved after Phase 02:

- do not invent a schema
- fail the schema-resolution step clearly
- document the blocker

---

# 5. ServiceNow Mirror Schema Strategy

For each validated source table:

- create a PostgreSQL table with the same internal table name
- create all source columns required by CloudVision
- use source-compatible database types where practical
- preserve raw reference identities
- preserve source timestamps
- preserve `sys_id`
- preserve `sys_updated_on`
- add appropriate indexes

Do not necessarily mirror every ServiceNow field in existence.

Mirror the fields validated as necessary for CloudVision plus any fields explicitly required by `PROJECT_SPEC.md`.

Document the selected field set.

---

# 6. ServiceNow Record Identity

Use:

```text
PRIMARY KEY or UNIQUE(sys_id)
```

within each mirror table.

Do not assume record `number` is globally unique across ServiceNow.

If later a generic cross-table identity is needed, it must be table-scoped:

```text
(table_name, sys_id)
```

Likewise, record number identity must be:

```text
(table_name, number)
```

not simply:

```text
number
```

---

# 7. ServiceNow Reference Fields

Reference fields should preserve stable source identity.

If the API returns a reference field as a sys_id, store the sys_id-compatible raw value.

Do not store only display names.

If useful later, normalized display values can be resolved separately.

Do not create foreign keys to every ServiceNow referenced table unless that referenced table is actually mirrored and the relationship is stable.

Avoid speculative FK relationships that could break ingestion.

---

# 8. Required Change-Activity Local Fields

Apply these CloudVision-only fields to the **validated change activity mirror table**.

Canonical names:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
change_type_db
```

If the repository already contains an approved compatibility spelling, preserve it deliberately and document the mapping.

Do not create both typo and corrected variants unless a migration/compatibility requirement explicitly demands it.

---

# 9. Change Local Field Types

Recommended types:

```text
date_start_actual_db        TIMESTAMPTZ NULL
date_end_actual_db          TIMESTAMPTZ NULL
duration_actual_db          INTERVAL NULL
unused_percent_actual_db    NUMERIC(7,3) NULL
exceeded_percent_actual_db  NUMERIC(7,3) NULL
duration_delay_db           INTERVAL NULL
change_type_db              VARCHAR / enum-like constrained value NULL
```

Do not store duration as formatted text.

Do not store percentages as strings.

Do not calculate these fields yet except for migration defaults/constraints.

The actual calculation logic belongs to later phases.

---

# 10. Change Type Allowed Values

The project-defined activity types are:

```text
Maintenance
Upgrade
Backup and Restore
Migration
Decommissioning
Certificate Renewal
Incident Remediation
```

Use one database-safe representation.

Recommended:

- a PostgreSQL CHECK constraint
- or a small lookup table

Prefer a lookup table if the project needs Hebrew display labels or future extensions.

Do not use a PostgreSQL native ENUM unless you have a strong migration reason, because project categories may evolve.

---

# 11. Derived-Field Metadata

CloudVision needs to know how AI-derived/local fields were produced.

Create a generic metadata structure for derived values or at minimum for classifications.

For `change_type_db`, preserve:

```text
value
confidence
reason/evidence
classifier_version
model_name/version
classified_at
```

Do not put all of this into one JSON field if normalized columns are practical.

The source change row should remain easy to query.

---

# 12. Change State History Foundation

Create:

```text
change_state_history
```

or an equivalent table.

Required concepts:

```text
id
change_sys_id
previous_state
new_state
source_sys_updated_on
observed_at
sync_run_id
```

If the activity source table name is configurable, also preserve the source table identity if needed.

This table will later support:

- actual start tracking
- actual end tracking
- reopening logic
- auditability

Do not implement transition detection logic yet.

---

# 13. Synchronization Metadata

Create foundational sync tables.

Recommended:

```text
sync_state
sync_runs
source_imports
```

## `sync_state`

Purpose:

Persist per-source/per-table watermarks.

Suggested fields:

```text
id
source_name
source_table
last_successful_watermark
last_successful_run_id
updated_at
```

Uniqueness:

```text
UNIQUE(source_name, source_table)
```

## `sync_runs`

Purpose:

Track every import/sync execution.

Suggested fields:

```text
id
source_name
run_type
started_at
finished_at
status
records_seen
records_inserted
records_updated
records_unchanged
error_summary
metadata
```

## `source_imports`

Purpose:

Track manually supplied source imports such as WhatsApp exports and the initial ServiceNow import.

Suggested fields:

```text
id
source_name
source_identifier
content_hash
started_at
finished_at
status
metadata
```

Do not build actual synchronization jobs yet.

---

# 14. WhatsApp Data Model

Create the database foundation for WhatsApp imports now, even though parsing happens in a later phase.

Use **two distinct layers**:

```text
whatsapp_messages
whatsapp_message_occurrences
```

This separation is mandatory.

---

# 15. `whatsapp_messages`

Purpose:

Represent one canonical logical WhatsApp message.

Suggested fields:

```text
id
fingerprint
message_timestamp
sender_raw
sender_normalized
message_text
normalized_text
reply_context
created_at
updated_at
```

The final field set may vary, but the canonical message must not be tied to one specific export file.

Uniqueness:

```text
UNIQUE(fingerprint)
```

Do not define fingerprint solely as raw message text.

The actual fingerprint algorithm is implemented later.

---

# 16. `whatsapp_message_occurrences`

Purpose:

Record that a canonical message appeared in a particular imported export.

Suggested fields:

```text
id
whatsapp_message_id
source_import_id
source_line_number
source_message_index
raw_timestamp_text
raw_sender_text
created_at
```

Enforce duplicate protection.

Recommended uniqueness:

```text
UNIQUE(source_import_id, source_message_index)
```

or another occurrence identity that later parser implementation can guarantee.

A repeated/overlapping export should create new occurrence/provenance rows only when the occurrence itself is new.

It must not create duplicate canonical messages.

---

# 17. Cross-Source Record Identity

Create a generic representation for source records that can participate in correlations.

Recommended table:

```text
source_records
```

Possible fields:

```text
id
source_name
source_table
source_record_id
source_record_number
created_at
```

Recommended uniqueness:

```text
UNIQUE(source_name, source_table, source_record_id)
```

For ServiceNow:

```text
source_name = "servicenow"
source_table = validated internal table name
source_record_id = sys_id
```

Do not globally unique-constrain record number.

---

# 18. Message-to-Record Correlation

Create:

```text
message_record_links
```

Purpose:

Link a canonical WhatsApp message to a source record such as:

- change activity
- incident
- problem
- request item

Required concepts:

```text
id
whatsapp_message_id
source_record_id
confidence
correlation_status
evidence
created_at
updated_at
```

Mandatory duplicate rule:

```text
UNIQUE(whatsapp_message_id, source_record_id)
```

Do **not** create one row per evidence type.

Multiple evidence types must enrich the same link.

Example evidence may later include:

```json
{
  "record_number_match": true,
  "service_similarity": 0.91,
  "time_distance_seconds": 120,
  "semantic_similarity": 0.86
}
```

This prevents correlation evidence from inflating event counts.

---

# 19. Conversation / Grouping Foundation

Create a minimal structure that later WhatsApp analysis can use to group messages into discussions.

Recommended:

```text
conversation_groups
conversation_group_messages
```

This is preferable to destructively assigning one permanent conversation ID to each message because grouping logic may evolve.

Suggested:

```text
conversation_groups
- id
- group_type
- title
- started_at
- ended_at
- confidence
- metadata

conversation_group_messages
- conversation_group_id
- whatsapp_message_id
- position
```

Uniqueness:

```text
UNIQUE(conversation_group_id, whatsapp_message_id)
```

Do not implement grouping logic yet.

---

# 20. Organization Model Foundation

The project later needs:

```text
CEO
Managers
Departments
Teams
Team Leaders
```

Do not duplicate one human across role-specific tables.

Create one canonical person identity.

Recommended tables:

```text
people
org_units
org_relationships
teams
team_memberships
```

or an equivalent normalized structure.

---

# 21. `people`

Suggested fields:

```text
id
external_key
display_name
email
phone
active
created_at
updated_at
```

Do **not** make:

```text
display_name
```

unique.

Two people may share the same name.

If no stable employee ID exists yet, allow `external_key` to be nullable until a later import/edit phase.

---

# 22. Organization Relationships

Do not create separate manager and CEO person tables.

A CEO is a person with a top-level organizational relationship.

A manager is a person assigned a management relationship to an org unit.

A team leader is a person assigned a leadership membership/relationship to a team.

The schema must support relationship validity over time.

Recommended fields:

```text
valid_from
valid_to
```

where appropriate.

---

# 23. DCI Schema Foundation

Create a small normalized foundation for later Grafana ingestion.

Recommended tables:

```text
dci_sites
dci_links
dci_observations
```

## `dci_sites`

```text
id
site_key
display_name
active
metadata
```

Uniqueness:

```text
UNIQUE(site_key)
```

## `dci_links`

```text
id
link_key
site_a_id
site_b_id
link_type
display_name
active
metadata
```

Supported `link_type`:

```text
data
OOB
```

Allow multiple links between the same site pair.

Do not unique-constrain only `(site_a_id, site_b_id)`.

## `dci_observations`

```text
id
dci_link_id
observed_at
status
source
source_payload_hash
created_at
```

Supported status:

```text
up
down
unknown
```

Recommended uniqueness:

```text
UNIQUE(dci_link_id, observed_at)
```

or a stronger source observation identity if available later.

Do not ingest Grafana yet.

---

# 24. RAG / Search Foundation

Do not build embeddings yet, but reserve a clean schema boundary.

Recommended tables may include:

```text
knowledge_documents
knowledge_chunks
```

If pgvector is already enabled from Phase 01, do **not** create an embeddings column until Phase 09/10 unless its exact embedding dimensionality is already decided.

Avoid locking the schema to one embedding model too early.

You may create only the non-vector metadata tables now, or defer the entire search schema to the RAG phase.

Prefer deferral unless there is a clear immediate need.

---

# 25. Provenance

Every derived/correlated concept should be traceable.

Use explicit foreign keys to:

- source imports
- sync runs
- canonical messages
- source records

where appropriate.

Avoid vague fields like:

```text
source = "something"
```

when a real structured relation can be stored.

JSONB is acceptable for supplementary metadata/evidence, not for replacing core relational identities.

---

# 26. Timestamp Policy

Use timezone-aware timestamps.

Recommended PostgreSQL type:

```text
TIMESTAMPTZ
```

for system and source timestamps when semantics allow.

Use:

```text
created_at
updated_at
```

for CloudVision-local audit timestamps.

Do not store timestamps as formatted strings.

Do not use local UI formats inside the database.

---

# 27. JSONB Policy

Use JSONB only for flexible metadata such as:

- discovery/source metadata
- correlation evidence
- source payload fragments when required
- classifier evidence
- Grafana metadata

Do not put frequently queried core fields exclusively in JSONB.

Core dimensions such as:

- state
- timestamps
- team identity
- source record identity
- confidence
- type

should have queryable columns where practical.

---

# 28. Database Constraints

Use PostgreSQL to enforce correctness.

Required categories:

- primary keys
- unique constraints
- foreign keys where stable
- check constraints
- non-null constraints where semantically safe

Examples:

```text
UNIQUE(fingerprint)
UNIQUE(source_name, source_table, source_record_id)
UNIQUE(whatsapp_message_id, source_record_id)
UNIQUE(source_name, source_table) on sync_state
CHECK(confidence >= 0 AND confidence <= 1)
CHECK(link_type IN ('data', 'OOB'))
CHECK(status IN ('up', 'down', 'unknown'))
```

Do not rely on Python-only duplicate checks.

---

# 29. Indexing

Create indexes for future expected queries.

Important:

ServiceNow mirrors:

```text
sys_updated_on
sys_created_on
state
number
planned start/end where applicable
assignment group/team
```

WhatsApp:

```text
message_timestamp
sender_normalized
fingerprint
```

Correlations:

```text
whatsapp_message_id
source_record_id
confidence
```

Sync:

```text
source_name
source_table
started_at
status
```

DCI:

```text
observed_at
dci_link_id
status
```

Avoid excessive speculative indexes.

---

# 30. Migration Strategy

Create one or more Alembic migrations for Phase 03.

Recommended split:

```text
0002_servicenow_mirror_schema
0003_provenance_and_sync_foundation
0004_whatsapp_correlation_org_dci_foundation
```

Exact revision numbers depend on Phase 01.

Each migration must:

- upgrade from Phase 01 cleanly
- downgrade safely where practical
- not modify ServiceNow
- be testable from an empty database

Do not generate one unreadable migration containing hundreds of unrelated operations if a few logical migrations are clearer.

---

# 31. Schema Generation From Discovery

The ServiceNow mirror schema must be produced from the **resolved discovery mapping**.

Do not parse Markdown.

Use structured discovery/config data.

If the codebase includes:

```text
ResolvedServiceNowSchema
```

use it.

If the discovery result is incomplete for required fields, fail with an actionable error before generating incorrect models/migrations.

---

# 32. SQLAlchemy Models

Create explicit SQLAlchemy models for CloudVision-local tables.

For ServiceNow mirror tables, choose one of these strategies:

### Preferred for this project

Generate explicit SQLAlchemy model definitions from the validated mapping, then commit them as normal source code/migrations.

This gives:

- readable code
- type-safe access
- predictable migrations

Do not dynamically create tables at every application startup.

The database schema must remain migration-controlled.

---

# 33. Data Dictionary

Generate/update:

```text
docs/DATA_DICTIONARY.md
```

Document every table created in Phase 03.

For each table include:

- purpose
- primary key
- source/ownership
- important columns
- unique constraints
- important indexes
- whether fields are source facts or CloudVision-derived

For ServiceNow mirror tables, clearly distinguish:

```text
Source field
CloudVision local field
```

---

# 34. ER Diagram

Create a Mermaid ER diagram or equivalent in:

```text
docs/DATABASE_MODEL.md
```

Include at least:

- ServiceNow mirror tables
- sync metadata
- WhatsApp message/occurrence structure
- source records
- message-record links
- people/org structure
- DCI tables
- change state history

Do not attempt to display every ServiceNow field if that makes the diagram unreadable.

---

# 35. Seed Data

Do not seed fake operational ServiceNow data.

You may seed:

- lookup values for change types
- status/type lookup rows if lookup tables are used

Do not seed fake employees, incidents, DCI lines, or messages.

---

# 36. Tests

Implement comprehensive database tests.

At minimum:

## ServiceNow mirrors

- duplicate `sys_id` rejected
- source fields use discovered internal names
- `sys_updated_on` exists
- local change fields exist only on the change table
- expected indexes/constraints exist

## WhatsApp

- duplicate fingerprint rejected
- same canonical message can appear in multiple imports
- duplicate occurrence in the same import rejected

## Correlation

- one message-record pair can exist only once
- evidence JSON can be updated without creating another link
- confidence constraint works

## Source records

- same `sys_id` may exist for different tables without conflict
- same `number` may exist across different tables
- duplicate table-scoped identity is rejected

## Organization

- two people may have same display name
- relationship model can represent manager/team leader roles
- one person is reused across roles

## DCI

- multiple links between same sites are allowed
- duplicate site key rejected
- status/link type constraints work

## Sync

- one watermark per source/table
- run status constraints work if implemented

---

# 37. Migration Tests

Test:

1. fresh database -> `alembic upgrade head`
2. schema exists
3. constraints exist
4. critical indexes exist
5. downgrade/upgrade cycle where supported

Do not require real ServiceNow credentials for schema tests.

Use checked-in discovery fixture data if needed.

---

# 38. Schema Fixture

Create a sanitized fixture representing the validated ServiceNow discovery result.

Example location:

```text
backend/tests/fixtures/servicenow_discovery.json
```

It must contain:

- fake/non-sensitive instance host
- realistic validated internal table names from the demo discovery only if they are not secret
- required field mappings
- no credentials
- no production data

Use this fixture to make tests deterministic.

---

# 39. No Source Data Import Yet

Do not insert one year of ServiceNow data.

Do not run WhatsApp parser.

Do not query Grafana.

Do not calculate actual durations.

Do not classify change type using AI.

This phase is schema only.

---

# 40. API Scope

No major new user-facing API is required.

Optionally add a safe database/schema status endpoint if useful:

```text
GET /api/schema/status
```

but do not expose raw database internals or credentials.

This is optional.

---

# 41. README Update

Add:

```text
Database Schema
```

Document:

- how the ServiceNow mirror schema is derived from discovery
- how to run migrations
- where the data dictionary lives
- difference between source facts and CloudVision fields
- duplicate/provenance philosophy

---

# 42. Required Verification

Before declaring Phase 03 complete:

- all migrations apply on a clean database
- all models import successfully
- PostgreSQL constraints reject duplicates correctly
- table-scoped ServiceNow identity works
- source and derived fields are distinguishable
- WhatsApp canonical message and occurrence tables are distinct
- message-record link uniqueness is enforced
- person display name is not unique
- DCI allows multiple links between the same sites
- no operational data was imported
- no source system was modified

---

# 43. Final Response Required From Claude Code

Use:

```markdown
## Phase 03 completed

### Implemented
- ...

### ServiceNow mirror tables
- ...

### Source vs derived field decisions
- ...

### Duplicate protection
- ...

### Provenance model
- ...

### WhatsApp model
- ...

### Correlation model
- ...

### Organization model
- ...

### DCI foundation
- ...

### Migrations
- ...

### Tests
- ...

### Documentation
- ...

### Deferred to Phase 04
- one-year ServiceNow historical import
- ...

### Blockers / assumptions
- ...
```

Do not merely say that tables were created.

Explain the important design decisions.

---

# 44. Definition of Done

Phase 03 is complete only when:

- the validated ServiceNow source schema is represented correctly in PostgreSQL
- source table/field internal names are preserved
- ServiceNow records are uniquely protected by source identity
- local change fields are explicitly modeled
- WhatsApp canonical messages and import occurrences are separate
- cross-source correlation has pair-level uniqueness
- synchronization/provenance tables exist
- organization identity does not duplicate people by role
- DCI schema supports multiple links and historical observations
- migrations and tests pass
- no source data import has started yet

After this phase, proceed to **Phase 04 — One-Time ServiceNow Historical Import** only after explicit approval.
