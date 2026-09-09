# CLOUDVISION — PHASE 15.3 REMEDIATION IMPLEMENTATION CONTRACT

## 1. Why remediation is required

The initial Phase 15.3 implementation correctly created useful CloudVision-owned entities for customers, customer systems, system/service usage, service dependencies and service knowledge.

However, it did not complete the binding service source-of-truth requirement.

The implementation report states:

- no local `cmdb_ci_service` mirror existed
- live ServiceNow discovery failed with HTTP 401
- a separate `cloud_services` table was created
- that table permits both `source='servicenow'` and `source='local'`
- operators may create local placeholder services until ServiceNow confirms them

This is not the accepted architecture.

`cmdb_ci_service` itself must be the authoritative mirrored service entity.

A second independently editable service catalog creates split-brain identity and allows CloudVision to believe in services that ServiceNow does not contain.

Phase 15.4 must not start until this is corrected.

---

## 2. Repository baseline

Expected starting HEAD:

`d83df9a136a1b538f3c5a5f14fe8c863e2d7a1ef`

Before editing:

```powershell
cd "C:\VSCode Projects\CloudVision"
git branch --show-current
git rev-parse HEAD
git rev-parse origin/main
git status --short
git diff --check
```

Require:

- branch `main`
- HEAD == origin/main
- clean worktree

---

## 3. Authentication is a hard gate

The repository's ServiceNow mirror contracts are discovery-derived.

Therefore:

### Do not invent the table contract.

Before adding `cmdb_ci_service`, run the existing read-only discovery flow with valid configuration.

If authentication returns 401:

- do not guess fields
- do not use generic ServiceNow assumptions
- do not create a speculative model
- do not claim remediation complete

The remediation may only finish once the real field contract is discoverable.

Never expose the credential values in logs/reports.

---

## 4. Authoritative service identity

The final model must use the mirrored ServiceNow `cmdb_ci_service` row as the canonical service identity.

This means:

```text
ServiceNow cmdb_ci_service
        |
        +---- source service identity
        |
        +---- used by customer systems
        |
        +---- participates in service dependencies
        |
        +---- has CloudVision-owned internal knowledge
```

There must not be a second canonical `cloud_services` entity representing the same real-world service.

---

## 5. `cmdb_ci_service` mirror requirements

Follow the repository's existing ServiceNow mirror architecture.

Do not create a one-off client.

The implementation must include whatever the accepted mirror infrastructure normally requires, such as:

- dataset/contract registration
- discovery artifact
- SQLAlchemy mirror model
- migration
- conversion/normalization
- sync integration
- source identity/provenance
- indexes
- tests

Only use fields actually discovered and accepted.

At minimum the downstream Phase 15.3 model needs enough discovered facts to identify and display the service and represent ownership if ServiceNow exposes it.

Do not predeclare exact field names beyond those the discovery confirms.

---

## 6. Ownership

The owner/team of a service is a source fact.

Do not replace it with a locally authored owner.

After discovery, choose one of these valid patterns based on the real data:

### Pattern A — stable reference

If `cmdb_ci_service` exposes a stable assignment-group/group reference and CloudVision already has a compatible normalized `teams` mapping, a derived/local relationship may resolve that group to `teams`.

The source reference must remain present and authoritative.

### Pattern B — display-only source fact

If only a display value is available in the accepted mirror contract, preserve it as the source ownership fact.

Do not invent a team FK just to satisfy the model.

Any future mapping can be explicit and separately provenance-aware.

---

## 7. Replace `cloud_services`

At migration head, `cloud_services` must no longer be the canonical service catalog.

The preferred end state is:

- `cmdb_ci_service` = source service table
- CloudVision-owned tables FK directly to it

Remove semantics that permit local source services:

- `source='local'`
- local service creation
- placeholder service creation
- independent `service_key` identity if it is merely duplicating the source catalog

If a service needs a CloudVision-local alias or metadata later, that belongs in a separate local profile/alias structure attached to `cmdb_ci_service`, not a duplicate service entity.

---

## 8. Corrective migration

Because migration `0018` was already committed/applied, do not edit history as if it never happened.

Create a new corrective migration.

Before writing it:

1. count rows in:
   - `cloud_services`
   - `customer_system_services`
   - `cloud_service_dependencies`
   - `cloud_service_knowledge`
2. inspect whether any user-entered data exists

### If empty

A targeted replacement is allowed:

- create/mirror `cmdb_ci_service`
- repoint/recreate FKs
- remove `cloud_services`

No database reset.

### If non-empty

Do not discard data.

For each old `cloud_services` row:

- only migrate it if its ServiceNow identity can be proven against the newly mirrored `cmdb_ci_service`
- map relationship rows to the discovered source service identity
- fail/report any local-only/unverifiable service

Do not silently convert a fabricated local service into a source fact.

---

## 9. Customer model remains local

Keep the useful local structures from Phase 15.3 where valid:

### Customer/project

CloudVision-owned.

### Customer system

CloudVision-owned.

### System-service association

CloudVision-owned relation, but its service FK must point to `cmdb_ci_service`.

### Service dependency

CloudVision-owned relation between two source service rows:

```text
dependent cmdb_ci_service -> required cmdb_ci_service
```

### Service knowledge

CloudVision-owned profile attached to a source service row.

The explanatory knowledge is local; the service identity is not.

---

## 10. FK/delete behavior

CloudVision-owned deletion must never delete a source service row.

Use FK behavior that prevents crossing the source boundary.

Examples:

- deleting a customer may cascade to its systems if that is the accepted local rule
- deleting a system may cascade its association rows
- deleting a knowledge profile deletes only the profile
- deleting a dependency deletes only the edge
- deleting local relations never deletes `cmdb_ci_service`

If ServiceNow mirror lifecycle handles source rows specially, follow existing mirror conventions.

---

## 11. API/UI boundary

Do not add management CRUD UI.

Do not add local "create service" API.

Phase 15.5 will own the Knowledge Management UI.

When that phase arrives, it should choose services from the mirrored `cmdb_ci_service` catalog, not create service identities.

---

## 12. RAG boundary

Do not add these knowledge tables to active RAG in this remediation.

Do not rebuild generation 4.

Expected:

`RAG REBUILD NOT REQUIRED`

---

## 13. Tests

Add/adjust tests to prove the corrected architecture.

### Required model tests

- `cmdb_ci_service` mirror model exists
- system-service relation points to it
- multiple systems can reference one service
- one system can reference multiple services
- duplicate association rejected
- dependency endpoints both reference it
- self dependency rejected
- duplicate directed dependency rejected
- service knowledge points to it
- local relation deletion cannot delete source service

### Required source-of-truth tests

- no canonical `cloud_services` table remains at migration head
- no `source='local'` service path exists
- no local service placeholder creation path exists
- no independent service identity is required to attach knowledge

### Required ServiceNow tests

- discovery/contract is real, not guessed
- sync uses existing ServiceNow service
- network transport remains GET-only
- no POST
- no PUT
- no PATCH
- no DELETE

### Migration tests

- `0018 -> corrective migration -> head`
- downgrade/upgrade according to project conventions
- DEVELOPMENT not reset
- no data loss if there was valid relationship data

---

## 14. Documentation

Update:

- database model docs
- data dictionary
- Phase 15.3/operator notes

The documentation must say clearly:

### Service identity
Comes from ServiceNow `cmdb_ci_service`.

### Ownership
Comes from the discovered ServiceNow service ownership/assignment-group source fact.

### Customer/project/system
CloudVision-owned.

### Usage/dependencies/knowledge
CloudVision-owned relations attached to source service identity.

### Operators
May add:
- customers
- systems
- system/service links
- service dependencies
- internal knowledge

Operators must not create the service catalog locally.

---

## 15. Phase boundaries

Do not implement:

- WhatsApp ingestion changes
- external/offline knowledge pack
- Knowledge Management UI
- dashboard redesign
- ServiceNow global watermark optimization
- Grafana/DCI ingestion
- Phase 16
- AI model retraining

Preserve Phase 15.1 and 15.2 behavior.

---

## 16. Validation

Run focused tests first.

Then:

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
python scripts/generate_data_dictionary.py
git diff --check
```

Also run the repository's migration verification.

Frontend should remain unchanged.

---

## 17. Acceptance criteria

Phase 15.3 remediation is accepted only if all are true:

- working ServiceNow discovery completed
- real `cmdb_ci_service` contract exists
- it participates in the accepted GET-only mirror/sync architecture
- no duplicate canonical `cloud_services` catalog remains
- no local placeholder service path remains
- all Phase 15.3 knowledge relationships reference the source service
- ownership remains source-traceable
- migrations preserve existing data or explicitly block unsafe migration
- full backend validation passes
- no RAG rebuild
- no later-phase work

If authentication is still broken, the correct result is **BLOCKED**, not COMPLETE.
