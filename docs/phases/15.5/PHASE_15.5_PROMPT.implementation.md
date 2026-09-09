# CLOUDVISION — PHASE 15.5 IMPLEMENTATION SPECIFICATION

## 1. Purpose

Phase 15.5 provides the human administration surface for CloudVision's knowledge model.

Foundations already exist:
- Phase 15.3: `cmdb_ci_service`, customers, customer systems, system-service links, service dependencies, service knowledge
- Phase 15.4: WhatsApp ingestion, general/offline knowledge, company/general source taxonomy, RAG publication and precedence

Phase 15.5 makes the **CloudVision-owned** parts maintainable by a human operator.

It must never turn source facts into editable local copies.

---

## 2. Baseline

Expected starting commit:

`2fd5918c6bee8edf0c38b63418844d8d45450f2f`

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

---

## 3. UI location

Knowledge Management belongs near the bottom of the existing `לצוותי הענן` page.

Do not create a new primary navigation item.
A nested route/detail view is acceptable if required, but the entry point remains under Cloud Teams.
Do not perform the Phase 15.6 full visual redesign.

---

## 4. Source boundary

### Editable CloudVision-owned data
- customers
- customer systems
- customer-system/service links
- service dependency edges
- service knowledge

### Read-only ServiceNow data
- `cmdb_ci_service`
- name
- number
- `short_description`
- `operational_status`
- `assignment_group`
- `sys_id`
- ServiceNow source timestamps

The backend must enforce this boundary. There must be no create/update/delete route for `cmdb_ci_service`.

---

## 5. Customers API

Implement/reuse endpoints for:
- list
- search
- create
- read
- update
- delete

Expected behavior:
- canonical key uniqueness
- name validation
- optional description
- predictable conflict/validation errors
- accepted local cascade semantics
- no ServiceNow side effects

---

## 6. Customer systems API

Required:
- list by customer
- create
- read
- update
- delete

Validation:
- customer required
- customer exists
- uniqueness follows Phase 15.3 DB rule

Deleting a system may remove its local service-usage associations according to accepted schema behavior.

---

## 7. Service browse API

Provide read-only access to `cmdb_ci_service`.

Required:
- paginated list
- debounced-search friendly query
- search by name/number/short description where practical
- read one service
- include `assignment_group`
- include `operational_status`
- include consuming systems
- include outgoing dependencies
- include reverse dependents
- include CloudVision service knowledge

No service write routes.

---

## 8. System-service relation API

Required:
- add service to system
- remove service from system
- update `usage_note` only if schema supports it

Validation:
- system exists
- service exists in `cmdb_ci_service`
- duplicate rejected
- no arbitrary/free-text service creation

---

## 9. Dependency API

Directional relation:

`dependent service -> required service`

Required:
- list outgoing dependencies
- list reverse dependents
- add dependency
- remove dependency

Validation:
- both services exist
- no self-dependency
- no duplicate edge

Do not imply symmetry.

---

## 10. Service knowledge API

Expose the structured `cloud_service_knowledge` profile.

Required:
- read by service
- create if absent
- update existing profile

Use the actual Phase 15.3 fields.
Do not merge them into one opaque blob.

Responses may include associated ServiceNow metadata for context, but writes affect only the local knowledge profile.

---

## 11. General/offline knowledge API

Provide read-only list/detail metadata from Phase 15.4:
- title
- topic
- technology
- source title/reference
- author/organization
- license/license note
- current/superseded/retired state
- import/version timestamps
- canonical key

Avoid returning every full body in collection endpoints.
Load large bodies only in detail view if needed.

Do not add an editor that turns general knowledge into company truth.

---

## 12. RAG refresh after company-knowledge writes

Authoritative DB writes and indexing must be decoupled correctly.

Required order:

```text
DB transaction commit
    ↓
mark/reconcile/refresh affected search document(s)
    ↓
success OR isolated indexing failure
```

Do not keep user DB transactions open across embedding/model network calls.
Do not rebuild the full corpus for one edit.
Reuse Phase 15.4 incremental refresh/reconciliation.

If indexing fails after a successful DB commit:
- the saved knowledge remains saved
- failure is logged safely
- indexing remains retryable
- the active generation remains valid
- later reconciliation can repair it

---

## 13. Persistent candidate semantics

A restart must not permanently lose owed indexing work.

Ensure changes are discoverable for refresh when:
- service knowledge changes
- customer changes
- system changes
- system-service link changes
- dependency changes

Use persisted revision/timestamp/reconciliation semantics rather than process-local hooks alone.

---

## 14. Frontend structure

At the bottom of `לצוותי הענן`, add a clearly titled section such as `ניהול ידע`, unless an accepted exact label already exists in the repo.

Suggested subsections/tabs:
- `לקוחות ופרויקטים`
- `מערכות`
- `שירותי ענן`
- `ידע כללי`

Do not add them to global navigation.

### Customers/projects
- search/list
- create/edit modal/drawer
- delete confirmation
- system count

### Systems
- filter by customer
- edit details
- service links
- add/remove service

### Cloud services
- searchable mirrored list
- source-facts read-only card
- consuming systems
- dependency lists
- editable company-knowledge panel

### General knowledge
- searchable reference list
- provenance/version/license metadata
- state badge

---

## 15. Service source-fact presentation

Make the boundary obvious.

Recommended cues:
- `מקור: ServiceNow`
- lock/read-only icon
- helper text such as `נתוני מקור — מתעדכנים מ-ServiceNow`

Do not make source facts look like editable fields.

---

## 16. Customer/system forms

Use current project form patterns.

Required:
- validation
- save/cancel
- pending state
- error display
- success feedback
- deliberate delete confirmation

Use existing dialog components rather than browser-native `confirm()` when available.

---

## 17. Service selector

Use a searchable selector backed by the service browse API.

Requirements:
- debounce
- pagination
- show name/number/assignment group where useful
- no arbitrary free-text creation
- no duplicate selected relation

---

## 18. Dependency editor

For selected service show separately:

### `השירות תלוי ב`
Outgoing required services.

### `שירותים שתלויים בשירות הזה`
Reverse dependents.

Prevent selecting the current service itself.

---

## 19. Structured service knowledge form

Use the exact persisted Phase 15.3 fields as separate inputs/sections.

Do not auto-generate text with the LLM in this phase.
Do not collapse fields into one giant textarea.

---

## 20. General knowledge UI

General/offline documents are reference material, not company configuration.

Show:
- `ידע כללי`
- technology/topic
- title
- provenance
- license
- current/version state
- import timestamp

If body is shown, label it clearly as general reference material.

---

## 21. Efficiency

Avoid:
- N+1 relation loading
- returning all knowledge bodies in list endpoints
- loading every service at once for selectors

Use pagination, batched relation loading and query-count tests where appropriate.

---

## 22. Integrity and conflicts

Handle DB constraint errors predictably.

At minimum:
- duplicate customer/system constraints return understandable errors
- duplicate service link/dependency errors are mapped cleanly
- stale writes must not silently corrupt data if the repo already has an optimistic concurrency convention

---

## 23. Secret safety

Never expose:
- ServiceNow URL
- username/password
- Authorization headers
- API keys/tokens
- local knowledge-pack filesystem paths
- hidden infrastructure config

---

## 24. Backend tests

Cover at minimum:

### Customers
- list/search/create/update/delete
- duplicate validation

### Systems
- create/update/delete
- customer scoping
- missing customer
- uniqueness

### Services
- list/search/read
- read-only route contract
- no write routes
- consuming systems

### Usage
- add/remove
- duplicate rejected
- missing service rejected

### Dependencies
- add/remove
- self rejected
- duplicate rejected
- reverse lookup

### Service knowledge
- create/update
- ServiceNow source row unchanged
- post-commit refresh candidate created/discovered

### General knowledge
- list/detail metadata
- current/superseded/retired behavior
- no company-write behavior

### RAG
- company edit becomes discoverable
- indexing failure does not undo DB write
- no full-generation rebuild on normal edit

---

## 25. Frontend tests

Cover at minimum:
- Knowledge Management appears under Cloud Teams
- no new global nav item
- customer list/search/create/edit/delete
- system management
- service search selector
- ServiceNow source fields visibly read-only
- no create-service affordance
- add/remove system-service
- outgoing/reverse dependency presentation
- self dependency prevented
- structured service knowledge editor
- general knowledge reference list
- delete confirmations
- loading state
- empty state
- API error state
- RTL
- keyboard accessibility
- responsive behavior where practical

---

## 26. Visual verification

Use the current Cloud Teams page and:
- `visual-references/page-ai.png`
- `visual-references/page-changes.png`

for consistency only.

Do not perform Phase 15.6 broad redesign.

Verify:
- RTL
- section alignment
- card spacing
- button hierarchy
- read-only source distinction
- modal/drawer sizing
- smaller-width usability

---

## 27. Migration

No migration is expected by default.

If schema is genuinely missing:
- explain why 15.3/15.4 schema is insufficient
- use additive Alembic migration
- no reset
- no destructive rewrite

---

## 28. Validation

Run focused tests first.

Then:

### Backend
```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

### Frontend
Use the actual `package.json` scripts, expected to include:
- Vitest
- TypeScript check
- lint
- production build

### Repository
```powershell
git diff --check
```

Do not claim tests that did not run.

---

## 29. Commit / push

After validation:
1. inspect final diff
2. confirm no ServiceNow mutation route
3. confirm no local service creation path
4. confirm no Phase 15.6+ work
5. commit
6. push
7. confirm `HEAD == origin/main`
8. confirm clean worktree

Suggested commit:

`feat: add phase 15.5 knowledge management UI`

---

## 30. Required final report

Return exactly:

# CLOUDVISION PHASE 15.5 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## Backend API
List all routes.

## Customers/projects
- behavior
- validation

## Customer systems
- behavior
- validation
- service linking

## Services
- read-only source fields
- search/browse
- consuming systems
- proof no write endpoint

## Dependencies
- outgoing
- reverse
- add/remove
- validation

## Service knowledge
- structured fields
- editing
- post-commit indexing

## General knowledge
- reference UI/API
- provenance/version/license

## RAG refresh
- candidate/change detection
- refresh mechanism
- failure behavior
- proof no full rebuild per edit

## Frontend
- location under Cloud Teams
- sections/tabs
- forms
- service selector
- source-fact read-only UX
- RTL/accessibility/responsive behavior

## Migration
- none, or explain any required migration

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- no local service catalog
- no create-service path
- no Grafana ingestion
- no model retraining
- no DEVELOPMENT reset
- no Phase 15.6+
- no Phase 16
- Phase 15.1–15.4 preserved
- no secrets exposed

## Tests
Exact commands and exact results.

## Final status

End exactly:

`CLOUDVISION PHASE 15.5 COMPLETE — KNOWLEDGE MANAGEMENT READY`
