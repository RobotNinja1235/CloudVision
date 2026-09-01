# CloudVision — PHASE_03_IMPLEMENTATION.md

## Phase 03 — Canonical Database Schema and Provenance

This document defines the technical implementation expectations for Phase 03.

The implementation should convert the source knowledge discovered in Phase 02 into a stable, migration-controlled PostgreSQL model that future ingestion, analytics, AI, dashboards, and correlation logic can safely depend on.

---

# 1. Architectural Goal

The database should represent five conceptual layers:

```text
1. Source facts
2. Provenance/import history
3. Normalized identities
4. Correlation/relationships
5. Derived CloudVision facts
```

These layers may share a PostgreSQL database, but they must remain logically distinguishable.

A future developer should be able to inspect the schema and tell which fields came directly from ServiceNow and which fields CloudVision calculated.

---

# 2. Source Ownership Categories

Use documentation and naming conventions to distinguish table ownership.

Recommended categories:

```text
servicenow_mirror
whatsapp_source
grafana_source
cloudvision_local
cloudvision_derived
cloudvision_metadata
```

This category may be documentation-only or represented in metadata.

Do not prefix ServiceNow mirror table names if the project requirement is to preserve the exact ServiceNow internal table name.

---

# 3. ServiceNow Mirror Table Resolution

Phase 03 should consume the structured resolved schema created from Phase 02.

Recommended flow:

```text
docs/servicenow/discovery.json
        +
optional approved overrides
        |
        v
ResolvedServiceNowSchema
        |
        v
SQLAlchemy models + Alembic migrations
```

Do not create models directly from raw assumptions in `PROJECT_SPEC.md`.

---

# 4. Required Source Fields

The exact fields are discovery-dependent.

However, all ServiceNow mirror tables must include at minimum:

```text
sys_id
sys_updated_on
```

Strongly recommended when available:

```text
sys_created_on
number
state
active
short_description
description
```

Dataset-specific fields must follow Phase 02 discovery.

---

# 5. Source Field Type Mapping

Create a small explicit mapping from ServiceNow field types to PostgreSQL/SQLAlchemy types.

Examples:

```text
ServiceNow string       -> VARCHAR/TEXT
ServiceNow integer      -> INTEGER/BIGINT
ServiceNow boolean      -> BOOLEAN
ServiceNow decimal      -> NUMERIC
ServiceNow glide_date   -> DATE
ServiceNow glide_date_time -> TIMESTAMPTZ
ServiceNow duration     -> INTERVAL when semantically safe
ServiceNow reference    -> VARCHAR containing referenced sys_id
ServiceNow journal      -> TEXT or deferred history model
```

Do not blindly map every unknown source type to JSONB.

Unknown/unhandled types should fail schema generation or be explicitly documented as TEXT fallback.

---

# 6. Raw Value Preservation

For reference/choice fields, prefer storing raw ServiceNow values.

Examples:

```text
state = raw code
assignment_group = referenced sys_id
business_service = referenced sys_id
```

Display labels can be added later through reference resolution or API enrichment.

This avoids corrupting stable identities.

---

# 7. ServiceNow Mirror Model Pattern

A mirror model should look conceptually like:

```python
class ChangeRequest(Base):
    __tablename__ = resolved.change_table

    sys_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    sys_updated_on: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ...
```

Use the actual discovered table name and actual discovered source columns.

Do not write the literal model above if the discovered source differs.

---

# 8. Primary Key Choice

Preferred:

```text
sys_id as table primary key
```

because it is stable and unique inside a ServiceNow table.

If technical constraints require a surrogate internal DB key, still enforce:

```text
UNIQUE(sys_id)
```

The simplest model is preferred: use `sys_id` as the mirror table PK.

---

# 9. `source_records`

The generic cross-source identity table should not duplicate all source content.

It is an identity/provenance index.

Recommended model:

```text
source_records
--------------
id                  BIGSERIAL/UUID PK
source_name         VARCHAR NOT NULL
source_table        VARCHAR NOT NULL
source_record_id    VARCHAR NOT NULL
source_record_number VARCHAR NULL
created_at          TIMESTAMPTZ NOT NULL
updated_at          TIMESTAMPTZ NOT NULL

UNIQUE(source_name, source_table, source_record_id)
INDEX(source_name, source_table, source_record_number)
```

Do not unique-constrain `source_record_number` globally.

---

# 10. Source Record Registration

Later ingestion phases should ensure each mirrored source row can be represented in `source_records`.

Phase 03 only creates the schema and helper model/service foundation.

Do not backfill real data yet.

---

# 11. Sync Metadata Tables

## 11.1 `sync_runs`

Recommended:

```text
id                   UUID/BIGSERIAL PK
source_name          VARCHAR NOT NULL
source_table         VARCHAR NULL
run_type             VARCHAR NOT NULL
status               VARCHAR NOT NULL
started_at           TIMESTAMPTZ NOT NULL
finished_at          TIMESTAMPTZ NULL
watermark_from       TIMESTAMPTZ NULL
watermark_to         TIMESTAMPTZ NULL
records_seen         INTEGER NOT NULL DEFAULT 0
records_inserted     INTEGER NOT NULL DEFAULT 0
records_updated      INTEGER NOT NULL DEFAULT 0
records_unchanged    INTEGER NOT NULL DEFAULT 0
error_summary        TEXT NULL
metadata             JSONB NOT NULL DEFAULT '{}'
```

Suggested `run_type` values:

```text
initial_import
incremental_sync
manual_sync
whatsapp_import
grafana_sync
```

Suggested `status`:

```text
running
succeeded
failed
partial
```

Use CHECK constraints or lookup tables.

---

# 12. `sync_state`

Recommended:

```text
id                       UUID/BIGSERIAL PK
source_name              VARCHAR NOT NULL
source_table             VARCHAR NOT NULL
last_successful_watermark TIMESTAMPTZ NULL
last_successful_run_id   FK sync_runs.id NULL
updated_at               TIMESTAMPTZ NOT NULL

UNIQUE(source_name, source_table)
```

This is the future persisted watermark.

Do not populate it from current time during migration.

---

# 13. `source_imports`

Recommended:

```text
id
source_name
source_identifier
content_hash
status
started_at
finished_at
file_name
file_size
metadata
```

For WhatsApp:

```text
source_identifier
```

may eventually be a canonical import key.

For ServiceNow initial import, it can identify the explicit historical-import run.

Recommended uniqueness where appropriate:

```text
UNIQUE(source_name, content_hash)
```

but be careful: two distinct imports may legitimately have identical empty/test content.

Use a uniqueness rule only if it matches the later importer semantics.

---

# 14. WhatsApp Canonical Model

## 14.1 `whatsapp_messages`

Recommended:

```text
id                    UUID/BIGSERIAL PK
fingerprint           VARCHAR NOT NULL UNIQUE
message_timestamp     TIMESTAMPTZ NULL
sender_raw            TEXT NULL
sender_normalized     TEXT NULL
message_text          TEXT NOT NULL
normalized_text       TEXT NULL
reply_to_message_id   FK whatsapp_messages.id NULL
created_at            TIMESTAMPTZ NOT NULL
updated_at            TIMESTAMPTZ NOT NULL
```

`reply_to_message_id` is optional because WhatsApp exports may not always preserve explicit reply identifiers.

Do not require it.

---

# 15. Message Fingerprint Constraint

Only the schema uniqueness is implemented now:

```text
UNIQUE(fingerprint)
```

The actual fingerprint function comes in the WhatsApp ingestion phase.

Tests may use fake deterministic fingerprint values.

Do not implement a simplistic production fingerprint algorithm here.

---

# 16. `whatsapp_message_occurrences`

Recommended:

```text
id
whatsapp_message_id
source_import_id
source_message_index
source_line_start
source_line_end
raw_timestamp_text
raw_sender_text
created_at
```

Constraints:

```text
FK whatsapp_message_id -> whatsapp_messages.id
FK source_import_id -> source_imports.id

UNIQUE(source_import_id, source_message_index)
```

If the parser later needs a stronger occurrence key, a migration can extend it.

---

# 17. Canonical-vs-Occurrence Example

Suppose Export A and Export B overlap and contain the same message.

Expected:

```text
whatsapp_messages
1 canonical row

whatsapp_message_occurrences
2 rows
- occurrence in Export A
- occurrence in Export B
```

This is the intended design.

Tests should explicitly verify it.

---

# 18. Correlation Table

Recommended:

```text
message_record_links
--------------------
id
whatsapp_message_id
source_record_id
confidence
correlation_status
evidence JSONB
created_at
updated_at
```

Constraints:

```text
UNIQUE(whatsapp_message_id, source_record_id)
CHECK(confidence IS NULL OR (confidence >= 0 AND confidence <= 1))
```

Possible status:

```text
candidate
confirmed
rejected
```

Do not create multiple rows because:

- record number matched
- time matched
- service matched

Those are all evidence for the same pair.

Store/merge them in `evidence`.

---

# 19. Correlation Evidence Shape

Illustrative:

```json
{
  "record_number": {
    "matched": true,
    "value": "CHG0012345"
  },
  "time_proximity": {
    "seconds": 180
  },
  "service_match": {
    "score": 0.94
  },
  "semantic_similarity": {
    "score": 0.88,
    "model_version": "..."
  }
}
```

Do not enforce one fixed JSON schema in PostgreSQL yet.

Validate through Pydantic later.

---

# 20. Conversation Group Tables

Recommended:

```text
conversation_groups
-------------------
id
group_type
title
started_at
ended_at
confidence
algorithm_version
metadata
created_at
updated_at
```

and:

```text
conversation_group_messages
---------------------------
conversation_group_id
whatsapp_message_id
position
created_at
```

Composite PK or unique constraint:

```text
UNIQUE(conversation_group_id, whatsapp_message_id)
```

Do not make one message belong to only one group unless the project explicitly chooses that later.

Allow multiple analytical groupings.

---

# 21. Change State History

Recommended:

```text
change_state_history
--------------------
id
change_sys_id
previous_state
new_state
source_sys_updated_on
observed_at
sync_run_id
metadata
```

Foreign key to the change mirror table may be used if the discovered table/model is statically known in migrations.

If dynamic discovery makes the FK awkward, it is acceptable to keep `change_sys_id` without FK but add a strong index and document the reason.

Prefer a real FK if feasible.

Uniqueness should prevent exact duplicate transition observations.

Potential:

```text
UNIQUE(change_sys_id, source_sys_updated_on, previous_state, new_state)
```

Be cautious with null previous state.

---

# 22. Actual Change Fields

In the change mirror table add:

```text
date_start_actual_db
date_end_actual_db
duration_actual_db
unused_percent_actual_db
exceeded_percent_actual_db
duration_delay_db
change_type_db
```

Also add classification metadata.

Recommended either separate table:

```text
change_classifications
```

or local columns.

Prefer separate table for model/version/history.

---

# 23. `change_classifications`

Recommended:

```text
id
change_sys_id
classification_type
classification_value
confidence
reason
model_name
model_version
classified_at
is_current
metadata
```

For current project:

```text
classification_type = "change_type"
```

This design permits future classifications without adding many columns.

However, the change mirror should still keep:

```text
change_type_db
```

as the easy-to-query current value required by the project.

The current value can be updated from the latest approved classification in later phases.

---

# 24. Classification Lookup

Recommended lookup:

```text
change_type_values
```

Rows:

```text
maintenance
upgrade
backup_restore
migration
decommissioning
certificate_renewal
incident_remediation
```

Columns:

```text
key
display_name_en
display_name_he
active
sort_order
```

Then:

```text
change_type_db
```

may reference `change_type_values.key`.

This makes future Hebrew UI easy.

Example Hebrew display labels can be added:

```text
Maintenance -> תחזוקה
Upgrade -> שדרוג
Backup and Restore -> גיבוי ושחזור
Migration -> מיגרציה
Decommissioning -> גריטה
Certificate Renewal -> חידוש תעודות
Incident Remediation -> טיפול בתקלה
```

These are project-defined concepts, not source ServiceNow values.

---

# 25. Percentage Constraints

For:

```text
unused_percent_actual_db
exceeded_percent_actual_db
```

Do not enforce maximum 100 unless the project semantics guarantee it.

An exceeded percentage can exceed 100 if an activity takes more than twice the planned duration.

Recommended:

```text
CHECK(value >= 0)
```

No arbitrary upper bound.

---

# 26. Duration Constraints

For:

```text
duration_actual_db
duration_delay_db
```

Prefer non-negative values.

PostgreSQL interval CHECK constraints are possible but can be awkward.

If added, test them.

Otherwise enforce non-negativity in later calculation logic and tests.

Do not store negative delay.

---

# 27. Organization Data Model

Recommended normalized structure:

```text
people
org_units
org_relationships
teams
team_memberships
```

## `people`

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

`display_name` is indexed but not unique.

Potential uniqueness:

```text
external_key
email
```

only when non-null and semantically safe.

Do not force company email uniqueness if not guaranteed.

---

# 28. `org_units`

Represents departments/organizational units.

```text
id
unit_key
display_name
parent_unit_id
active
valid_from
valid_to
created_at
updated_at
```

The CEO hierarchy may use a root organization unit.

---

# 29. `teams`

```text
id
team_key
display_name
org_unit_id
active
valid_from
valid_to
created_at
updated_at
```

Do not hard-code exactly 7 teams per manager in database constraints.

The document describes the organization, but the UI should remain editable.

---

# 30. `team_memberships`

```text
id
team_id
person_id
role
valid_from
valid_to
created_at
updated_at
```

Role examples:

```text
member
team_leader
```

Do not create one TeamLeader table.

---

# 31. `org_relationships`

Used for management reporting relationships.

```text
id
person_id
org_unit_id
relationship_type
valid_from
valid_to
created_at
updated_at
```

Examples:

```text
manager
executive_owner
```

A CEO can be modeled as an executive relationship at the root.

The same person can hold different roles over time.

---

# 32. DCI Data Model

## `dci_sites`

```text
id
site_key
display_name
active
metadata
created_at
updated_at
```

Unique:

```text
site_key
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
created_at
updated_at
```

Unique:

```text
link_key
```

Do not use:

```text
UNIQUE(site_a_id, site_b_id)
```

because multiple physical/logical links may exist between the same sites.

If directional links matter later, document orientation.

---

# 33. DCI Link Pair Canonicalization

To avoid representing the same undirected link as both A-B and B-A accidentally, choose a policy.

Recommended:

- `link_key` is authoritative
- `site_a_id` and `site_b_id` preserve discovered orientation
- later ingestion dedupes according to Grafana source identity

Do not enforce `site_a_id < site_b_id` unless the source is definitely undirected.

---

# 34. `dci_observations`

Recommended:

```text
id
dci_link_id
observed_at
status
source_name
source_observation_key
payload_hash
metadata
created_at
```

If the source provides a stable observation key:

```text
UNIQUE(source_name, source_observation_key)
```

Otherwise:

```text
UNIQUE(dci_link_id, observed_at)
```

can be the initial constraint.

The later Grafana phase may refine this.

---

# 35. Data Dictionary Generation

Create a manually maintained or generated Markdown data dictionary.

Required entry example:

```markdown
## change_request

Ownership: ServiceNow mirror

### Source fields
| Column | Source | Type | Purpose |
...

### CloudVision-derived fields
| Column | Type | Purpose |
...
```

Do this using the actual resolved activity table name.

---

# 36. Database Model Documentation

Create `docs/DATABASE_MODEL.md`.

Include:

- design principles
- source-vs-derived distinction
- dedupe principles
- Mermaid ER diagram
- table-scoped ServiceNow identity
- WhatsApp canonical/occurrence explanation
- pair-level correlation uniqueness
- people/roles explanation
- DCI multiple-link explanation

This documentation is important because these choices affect all future phases.

---

# 37. SQLAlchemy Naming Convention

Use a deterministic metadata naming convention for:

```text
ix
uq
ck
fk
pk
```

Example:

```python
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
```

This improves Alembic reliability.

If Phase 01 already established a convention, preserve it.

---

# 38. IDs

Use either:

- UUID
- BIGSERIAL/BIGINT identity

for CloudVision-local tables.

Be consistent.

For source mirror tables:

```text
sys_id
```

remains the natural source identity.

Do not convert ServiceNow `sys_id` to UUID unless it is truly valid UUID format; ServiceNow sys_ids are commonly 32-character identifiers.

Use string-compatible type.

---

# 39. Audit Columns

Local CloudVision tables should generally use:

```text
created_at
updated_at
```

Use server/database defaults where practical.

Do not overwrite source timestamps with local audit timestamps.

---

# 40. Soft Delete / Active State

Do not invent deletion semantics for ServiceNow mirrors.

ServiceNow state/active fields are source facts.

For CloudVision-local organization tables, use:

```text
active
valid_from
valid_to
```

rather than hard deletion where historical structure may matter.

---

# 41. Initial Lookup Migration

If using lookup tables such as `change_type_values`, insert only stable project-defined lookup values.

Use Alembic data migration or explicit seed function.

The migration must be idempotent at the database revision level.

---

# 42. Testing Database

Use an isolated PostgreSQL database.

SQLite is not sufficient for the full Phase 03 schema because the project depends on:

- PostgreSQL JSONB
- INTERVAL
- pgvector readiness
- PostgreSQL constraints/behavior

Unit tests that do not touch DB may remain database-free.

Schema/integration tests should use PostgreSQL.

---

# 43. Test Fixtures

Create fixture factories for:

```text
sync_run
source_import
source_record
whatsapp_message
whatsapp_occurrence
message_record_link
person
org_unit
team
dci_site
dci_link
```

Use obviously fake data.

Do not use the user's real company content.

---

# 44. Duplicate Tests — ServiceNow

Test:

```text
insert same sys_id twice -> uniqueness violation
```

For cross-table identity:

```text
problem sys_id = abc
incident sys_id = abc
```

must be representable in `source_records` because source_table differs.

---

# 45. Duplicate Tests — WhatsApp

Test:

```text
fingerprint=fp1
```

twice -> rejected.

Then:

```text
canonical message fp1
occurrence exportA index10
occurrence exportB index12
```

-> allowed.

Then duplicate:

```text
exportA index10
```

-> rejected.

---

# 46. Duplicate Tests — Correlation

Create one message and one source record.

Insert:

```text
message_record_links(message1, record1, evidence A)
```

Then attempt:

```text
message_record_links(message1, record1, evidence B)
```

-> rejected.

The later service should update/merge evidence into the original row instead.

This protects analytics from duplicate link rows.

---

# 47. Organization Tests

Test:

```text
Person A display_name = "Daniel Cohen"
Person B display_name = "Daniel Cohen"
```

-> both allowed.

Test same person can be:

- team leader in one validity period
- manager in another relationship

without duplicate person records.

---

# 48. DCI Tests

Create:

```text
Site A
Site B
```

Then create:

```text
data-link-1 A<->B
data-link-2 A<->B
oob-link-1 A<->B
```

All must be allowed if link keys differ.

This is required by the project requirement that multiple DCI links may connect the same data centers.

---

# 49. Alembic Migration Organization

Recommended logical revisions:

### Revision A

ServiceNow mirror tables and change local columns.

### Revision B

Sync/provenance/source record tables.

### Revision C

WhatsApp/correlation/conversation tables.

### Revision D

Organization/DCI/lookup tables.

The exact number is flexible.

Keep dependencies linear and clear.

---

# 50. Migration Rollback

Downgrade should remove only CloudVision-created schema objects.

Do not drop the `vector` extension created in Phase 01 unless that was already the established downgrade policy.

Do not perform destructive operations outside the CloudVision DB schema.

---

# 51. Model Registry

Ensure all SQLAlchemy models are imported into metadata before Alembic autogeneration.

Avoid a hidden situation where a model exists in source code but not in migrations.

Add a model registry/import module if needed.

---

# 52. Circular Dependency Avoidance

Do not make:

```text
models -> services -> models
```

cycles.

Suggested layering:

```text
models
schemas
repositories/services
api
```

Database models should not call ServiceNow.

---

# 53. Repository Layer

A minimal generic repository layer is optional.

Do not create dozens of abstract repository classes.

If added, keep only helpers needed for later idempotent upsert.

Possible future-friendly helper:

```text
upsert_by_source_identity
```

but do not implement actual ServiceNow import yet.

---

# 54. Upsert Foundation

It is acceptable to add tested utility functions that later Phase 04 will use for PostgreSQL upsert, but only if they are generic and schema-focused.

Do not fetch any real source data.

Prefer PostgreSQL:

```text
INSERT ... ON CONFLICT ... DO UPDATE
```

over read-before-write.

---

# 55. No AI Logic Yet

Do not call an LLM.

Do not embed records.

Do not classify change text.

Only schema support for later classification may exist.

---

# 56. No WhatsApp Parser Yet

Do not parse the `export-input` directory.

Only create the canonical/provenance schema.

---

# 57. No Grafana Queries Yet

Do not contact Grafana.

Only create the DCI data model.

---

# 58. No Business Dashboard Queries Yet

Do not implement statistics APIs.

Only indexes should anticipate common future queries where obvious.

---

# 59. README Changes

Add:

```text
## Database Model
```

Explain:

- ServiceNow mirror names come from discovery
- source fields retain ServiceNow internal names
- local fields are explicitly marked
- PostgreSQL constraints enforce duplicate protection
- WhatsApp canonical messages differ from import occurrences
- cross-source correlations have one row per pair
- ServiceNow is still read-only

---

# 60. Phase 03 Manual Verification

From a clean local DB:

1. Start PostgreSQL.
2. Run all Alembic migrations.
3. Inspect tables.
4. Confirm ServiceNow mirror table names match discovery.
5. Confirm source column names match discovery.
6. Confirm `sys_updated_on`.
7. Confirm change local columns.
8. Insert duplicate ServiceNow sys_id -> rejected.
9. Insert same source_record_id under two different tables -> allowed.
10. Insert duplicate WhatsApp fingerprint -> rejected.
11. Insert same message in two imports -> allowed via occurrences.
12. Insert duplicate message-record pair -> rejected.
13. Insert two people with same display name -> allowed.
14. Insert multiple DCI links between same sites -> allowed.
15. Run test suite.
16. Run lint.

---

# 61. Required Documentation Output

At minimum:

```text
docs/DATA_DICTIONARY.md
docs/DATABASE_MODEL.md
```

If ServiceNow-specific schema docs from Phase 02 already exist, reference them instead of duplicating all discovery detail.

---

# 62. Acceptance Matrix

| Area | Requirement | Expected |
|---|---|---|
| ServiceNow | Mirror table names | Match discovery |
| ServiceNow | Source field names | Match discovery |
| ServiceNow | `sys_id` uniqueness | DB enforced |
| ServiceNow | `sys_updated_on` | Present |
| Changes | Local derived columns | Present |
| Changes | State history foundation | Present |
| Sync | Watermark table | Present |
| Sync | Run audit table | Present |
| WhatsApp | Canonical message table | Present |
| WhatsApp | Occurrence table | Present |
| WhatsApp | Fingerprint uniqueness | Enforced |
| Correlation | One row per pair | Enforced |
| Source identity | Table-scoped sys_id | Supported |
| Organization | One person table | Present |
| Organization | Duplicate display name | Allowed |
| DCI | Multiple links same sites | Allowed |
| DCI | Observation history | Present |
| Docs | Data dictionary | Present |
| Docs | DB model/ERD | Present |
| Tests | PostgreSQL integration | Pass |
| Scope | Historical import | Not implemented |

---

# 63. Completion Report Format

Claude Code must report:

```markdown
## Phase 03 completed

### Implemented
...

### ServiceNow mirror tables
...

### Source vs derived field decisions
...

### Duplicate protection
...

### Provenance model
...

### WhatsApp model
...

### Correlation model
...

### Organization model
...

### DCI foundation
...

### Migrations
...

### Tests
...

### Documentation
...

### Deferred to Phase 04
...

### Blockers / assumptions
...
```

---

# 64. Definition of Done

Phase 03 is accepted when CloudVision has a migration-controlled canonical schema that can safely receive source data in the next phase without losing provenance or creating duplicates.

The next phase is:

**Phase 04 — One-Time ServiceNow Historical Import**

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
