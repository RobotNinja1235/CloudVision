# CLOUDVISION — PHASE 15.3 IMPLEMENTATION SPECIFICATION

## 1. Purpose

Phase 15.3 creates the normalized database foundation for CloudVision's company-specific knowledge graph.

The long-term goal is that the Assistant can understand not only operational records, but also the structure of the private cloud:

- what each service is
- which team owns it
- which customers exist
- which systems belong to them
- which cloud services those systems consume
- which services depend on other services
- how each service is used inside the company

This phase establishes the **authoritative relational model**.

It does not yet implement the full knowledge-management UI or the offline external-knowledge ingestion pack.

---

## 2. Accepted baseline

Expected starting commit:

`0829e0b50f7fbfaca29f9ab5ad1a60aa8b164cdc`

Phase 15.2 is accepted as the working baseline.

Before edits:

```powershell
cd "C:\VSCode Projects\CloudVision"
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
git status --short
git diff --check
```

Require:

- `main`
- `HEAD == origin/main`
- clean worktree

If unexpected unrelated work exists, stop and report before editing.

---

## 3. Binding business semantics

### 3.1 `cmdb_ci_service`

`cmdb_ci_service` is the authoritative ServiceNow table containing the company's cloud services.

A service must not be independently recreated as a second CloudVision-owned catalog row.

CloudVision may store **local knowledge attached to a service**, but the service's source identity remains the mirrored ServiceNow service.

### 3.2 Team ownership

Each cloud team / assignment group may own multiple cloud services.

The implementation must inspect the real ServiceNow service fields and existing local team/group normalization before choosing the exact relationship.

Do not assume the column name blindly.

Prefer an authoritative source-backed relationship where one already exists.

### 3.3 Customers/projects

CloudVision needs a local normalized entity for customers/projects.

One customer/project may own multiple systems.

Do not model a customer simply as free text copied onto every system if a normalized relation is practical.

### 3.4 Customer systems

A system is a customer-owned application/platform/system that consumes one or more cloud services.

Each system belongs to exactly one customer/project in the Phase 15.3 model unless the existing project architecture already has a stronger, justified multi-owner concept.

### 3.5 System-service relation

A customer system can use many cloud services.

A cloud service can be used by many systems.

This is a many-to-many relation and should have its own association model/table if required by SQLAlchemy/project conventions.

### 3.6 Service-service dependency

Services may depend on other services.

The relationship is directional:

`service A -> depends on -> service B`

Prevent trivial self-dependency.

Prevent duplicate identical edges.

Do not force the relation to be symmetric.

### 3.7 Internal service knowledge

The service catalog itself is source-owned.

Internal explanatory knowledge is CloudVision-owned.

CloudVision must be able to store human-maintained knowledge attached to a `cmdb_ci_service` record without duplicating the service's identity.

---

## 4. Required repository audit

Before deciding table names or migrations, inspect at minimum:

### ServiceNow

- SQLAlchemy models for `cmdb_ci_service`
- sync contracts/table registry
- discovery/field contract
- local source identity/provenance
- assignment group/team normalization
- current indexes/constraints
- test coverage

### Existing organization model

Inspect:

- teams
- org units
- people
- ServiceNow groups if mirrored/normalized
- any existing customer/project concepts
- any existing system/application concepts
- any existing service dependency tables
- any existing knowledge tables

### Documentation

Inspect:

- `docs/PROJECT_SPEC.md`
- `docs/PHASES.md`
- database model documentation
- generated data dictionary workflow

Do not trust planning assumptions when the actual repository already contains a suitable primitive.

---

## 5. `cmdb_ci_service` decision gate

### Case A — complete mirror exists

If the local mirror already has enough information:

- reuse it
- do not create a replacement service table
- do not duplicate its rows
- link all CloudVision-owned knowledge by the local service primary key/sys_id relationship used by the project

### Case B — mirror exists but lacks required ownership/source fields

Extend the existing GET-only contract minimally.

Only add fields justified by Phase 15.3.

### Case C — no local mirror exists

Add `cmdb_ci_service` to the existing ServiceNow mirror infrastructure following the same patterns as other ServiceNow tables.

Requirements:

- GET-only
- source field allowlist/contract
- normal pagination
- source identity/provenance
- sync state
- tests
- no writes

Do not introduce a special one-off synchronization architecture.

---

## 6. Recommended normalized model

Exact names may adapt to existing repository conventions, but the semantics below are binding.

### 6.1 Customer / Project

A CloudVision-owned table representing a customer/project.

Suggested semantics:

- primary key
- `name`
- optional `description`
- optional stable short code if genuinely useful
- `created_at`
- `updated_at`

Constraints:

- sensible uniqueness for the chosen canonical identifier
- no fake seeds

If the repo already has an authoritative equivalent entity, reuse it.

### 6.2 Customer System

CloudVision-owned system/application entity.

Minimum semantics:

- primary key
- customer/project foreign key
- `name`
- optional `description`
- optional owner/contact text only if justified
- created/updated timestamps

Constraints:

- one system belongs to one customer/project
- unique naming should be scoped sensibly, usually within customer rather than globally

### 6.3 System-Service Association

Many-to-many association.

Minimum semantics:

- system FK
- `cmdb_ci_service` FK / authoritative local service identity
- optional relation/use description if justified
- created/updated timestamp if association metadata is maintained

Constraints:

- unique `(system, service)`
- cascade behavior must not accidentally delete source ServiceNow services

### 6.4 Service Dependency

Directional self-referential relation over services.

Minimum semantics:

- dependent service
- required/upstream service
- optional relation description
- timestamps if consistent with project style

Constraints:

- unique directed edge
- no self-reference
- deleting CloudVision-owned relation must never delete the ServiceNow mirror record

### 6.5 Service Knowledge

CloudVision-owned explanatory knowledge associated with one authoritative service.

Prefer structured fields rather than one giant opaque blob.

Support at least these concepts, either as columns or a clearly versionable structured design:

- internal purpose / summary
- internal description
- customer-facing usage
- common use cases
- operational notes
- architecture/behavior notes
- support/ownership context
- optional source/provenance note for human-entered content

Do not duplicate the authoritative service name/sys_id into an unrelated independent catalog.

If a one-to-one service profile table is cleaner than many arbitrary knowledge rows, use it.

If the repository already has a generic knowledge-document abstraction suitable for later indexing, reuse it only if doing so does not pull Phase 15.4 forward.

---

## 7. General knowledge vs company knowledge

The user's long-term requirement is for CloudVision to know:

1. how a technology/service works in general
2. how that service specifically works inside this private cloud

Phase 15.3 should store the **company-specific structured layer**.

Do not web-scrape or import external internet content in this phase.

Phase 15.4 will prepare the offline/general knowledge pack before the final closed-network cutover.

The Phase 15.3 schema may include clean provenance/type fields that allow future knowledge sources to be distinguished, but do not implement the external knowledge ingestion pipeline yet.

---

## 8. Example relationship model

Conceptually:

```text
Cloud Team
    |
    | owns
    v
cmdb_ci_service
    ^
    |
    | used by
    |
Customer System ---> Customer / Project
    |
    | uses many
    v
cmdb_ci_service

cmdb_ci_service A
    |
    | depends on
    v
cmdb_ci_service B

cmdb_ci_service
    |
    | has local company knowledge
    v
Service Knowledge/Profile
```

This is conceptual only. Use the repository's real key types and naming conventions.

---

## 9. Integrity requirements

At minimum protect against:

- customerless systems
- duplicate system-service links
- duplicate service dependency edges
- service depending on itself
- local knowledge pointing at nonexistent service
- accidental service deletion through CloudVision-owned relationship cascades
- duplicate customer identity according to chosen canonical rule
- duplicate system identity inside the same customer if the chosen model requires uniqueness

Use database constraints where practical, not application code alone.

---

## 10. Delete semantics

ServiceNow mirrored services are source facts.

CloudVision must not delete a ServiceNow source record because a customer/system/dependency/knowledge record is deleted.

For CloudVision-owned records:

- choose explicit, predictable cascade/restrict semantics
- document them
- test them

Prefer deleting association rows when their owning local entity is removed, without crossing the source boundary.

---

## 11. Timestamps

Use the project's established timestamp conventions.

Do not invent timezone labels in the UI because there is no Phase 15.3 UI.

Do not tie these local knowledge timestamps to ServiceNow's timezone interpretation.

ServiceNow source timestamps retain source semantics; CloudVision-owned knowledge timestamps use the application's own DB timestamp conventions.

---

## 12. No production demo seeding

Migrations must not insert fabricated:

- customers
- customer systems
- service dependencies
- system-service mappings
- internal service descriptions

Testing fixtures may use synthetic records.

The operator will add real company information later via the Phase 15.5 Knowledge Management UI or supported data-loading path.

---

## 13. Documentation / operator map

Phase 15.3 must make the data model understandable.

Update/generate project documentation following current conventions.

At minimum document:

### To add a customer/project
Create one row in the customer/project entity.

### To add a system
Create a system linked to the owning customer/project.

### To say which cloud services the system uses
Create system-service association rows referencing authoritative `cmdb_ci_service` records.

### To add internal knowledge about a service
Create/update the local service knowledge/profile associated with that service.

### To describe service dependency
Create a directional service-dependency edge.

### To change the service itself or its owning ServiceNow team
Do **not** edit the ServiceNow-sourced mirror locally; those facts come from ServiceNow sync.

This guide is conceptual. Do not instruct operators to manually modify production PostgreSQL if the project already has safer administration conventions.

---

## 14. Indexes

Add indexes based on expected access paths, especially:

- systems by customer
- customer lookup by canonical name/code
- system lookup by name/customer
- services for a system
- systems for a service
- dependencies from a service
- reverse dependents of a service
- service knowledge by service

Avoid speculative excessive indexing.

---

## 15. API

A management UI is Phase 15.5.

Do not build the full CRUD API prematurely.

Only add minimal read/service-layer APIs in Phase 15.3 if they are genuinely required to validate/use the model or if the repository's architecture requires service abstractions alongside models.

Do not build frontend forms.

---

## 16. RAG / AI indexing boundary

Do not silently add the new knowledge tables to the active RAG generation in Phase 15.3 unless the phase plan explicitly requires it and the compatibility/versioning story is handled.

Preferred sequencing:

- 15.3 = normalized knowledge model
- 15.4 = prepare/import offline/general knowledge
- 15.5 = Knowledge Management UI
- later integration checkpoint = expose the combined knowledge to AI in the explicitly planned way

If the current architecture already requires document builders for new persistent knowledge, report the dependency before pulling it forward.

Expected default:

`RAG REBUILD NOT REQUIRED`

---

## 17. ServiceNow sync boundary

Phase 15.3 may extend ServiceNow synchronization **only** for `cmdb_ci_service` if audit proves required.

Do not start the broader Phase 15.7 optimization that changes all tables to watermark-based incremental fetching.

If `cmdb_ci_service` needs sync support now, use the existing accepted sync mechanism.

The later `sys_updated_on` optimization remains deferred.

---

## 18. Tests

### 18.1 Model/schema tests

Cover:

- customer creation
- customer uniqueness
- multiple systems under one customer
- same system name policy across different customers, according to chosen rule
- system requires customer
- system-service many-to-many
- duplicate system-service rejected
- multiple systems can use same service
- one system can use multiple services
- directional service dependency
- reverse dependency query
- duplicate dependency rejected
- self-dependency rejected
- service knowledge/profile linked to service
- source service not deleted by local relationship deletion
- cascade/restrict behavior for local entities

### 18.2 `cmdb_ci_service`

If reused:

- prove the local authoritative service model exists and relationships target it

If sync extended:

- GET-only transport
- field contract
- transformation
- pagination/incremental behavior according to existing infrastructure
- no POST/PUT/PATCH/DELETE

### 18.3 Documentation/model registry

Update tests/generation checks for:

- migration head
- model imports
- data dictionary if generated
- phase boundary guards where present

---

## 19. Migration

Use Alembic.

Migration must be:

- additive
- minimal
- reversible according to project conventions
- non-destructive
- safe for existing DEVELOPMENT data

Do not reset DEVELOPMENT.

If existing tables are reused and no migration is required, report that clearly.

---

## 20. Validation

Run focused tests first.

Then run the standard backend validation.

Suggested commands, adjusted to actual repository scripts:

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

If backend schema generation scripts exist, run the required generated-document verification.

Frontend should not change.

If no frontend file changed, a full frontend suite is not required by this phase; state that explicitly.

Repository:

```powershell
git diff --check
```

Do not claim any result that was not actually run.

---

## 21. Commit and push

After validation:

1. inspect the final diff
2. confirm scope is Phase 15.3 only
3. confirm ServiceNow remains GET-only
4. confirm no demo seeds
5. confirm no Phase 15.4+ code
6. commit
7. push
8. confirm `HEAD == origin/main`
9. confirm clean worktree

Suggested commit:

`feat: add phase 15.3 cloud knowledge model`

---

## 22. Required final report

Return exactly:

# CLOUDVISION PHASE 15.3 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## cmdb_ci_service audit
- local mirror status
- fields
- team ownership
- sync changes, if any

## Existing models reused
List all reused tables/entities.

## New knowledge model
For every new table:
- purpose
- ownership
- important columns
- constraints
- indexes

## Relationships
Explain:
- team -> services
- customer -> systems
- system <-> services
- service -> service dependencies
- service -> internal knowledge

## Source boundaries
Explicitly identify:
- ServiceNow source facts
- CloudVision-owned knowledge

## Migration
- migration id/file
- upgrade/downgrade
- data backfill
- destructive changes: yes/no

## Operator guide
Explain simply how the model will be populated later.

## API
State any API/service additions and why they were necessary.

## RAG
State whether indexing changed.
Expected default:

`RAG REBUILD NOT REQUIRED`

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- no DEVELOPMENT reset
- no production demo seeds
- no WhatsApp import
- no Grafana/DCI ingestion
- no Phase 15.4+
- no Phase 16
- no model retraining
- Phase 15.1/15.2 preserved

## Tests
Exact commands and exact results.

## Final status

End exactly with:

`CLOUDVISION PHASE 15.3 COMPLETE — CLOUD KNOWLEDGE MODEL READY`
