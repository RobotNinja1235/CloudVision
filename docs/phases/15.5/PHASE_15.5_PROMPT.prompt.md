# CLOUDVISION — PHASE 15.5 PROMPT

## Phase
**15.5 — Knowledge Management UI**

## Repository
`C:\VSCode Projects\CloudVision`

## Accepted baseline
Phase 15.4 is complete.

Expected baseline commit before starting Phase 15.5:

`2fd5918c6bee8edf0c38b63418844d8d45450f2f`

Before modifying anything, confirm:
- repository is `C:/VSCode Projects/CloudVision`
- branch is `main`
- `HEAD == origin/main`
- worktree is clean
- current HEAD matches the accepted Phase 15.4 baseline, unless a newer explicitly approved commit exists

Read the companion implementation specification completely before writing code:

`PHASE_15.5_PROMPT.implementation.md`

---

## Objective

Build the human-facing **Knowledge Management** surface for CloudVision.

The UI must live toward the **bottom of the existing `לצוותי הענן` page**.

This phase lets operators maintain **CloudVision-owned company knowledge** while keeping ServiceNow-owned source facts strictly read-only.

The management experience must cover:
- customers / projects
- customer systems
- system ↔ cloud-service relationships
- service ↔ service dependencies
- internal service knowledge
- visibility into general/offline knowledge imported in Phase 15.4

Use the authoritative `cmdb_ci_service` mirror for service identity.
Never recreate or locally author the service catalog.

---

## Source-of-truth rule

### ServiceNow-owned — read-only
Display, but never edit:
- `cmdb_ci_service` identity
- service name / number
- `short_description`
- `operational_status`
- `assignment_group`
- source timestamps / `sys_id`

### CloudVision-owned — editable
Operators may manage:
- customers/projects
- customer systems
- system ↔ service links
- service ↔ service dependency edges
- internal service knowledge/profile

The distinction must be visually obvious and enforced by backend routes.

---

## Required UI location

Add a Knowledge Management section near the bottom of:

`לצוותי הענן`

Do not create a new top-level nav item.
Do not redesign the whole Cloud Teams page.
Do not start the Phase 15.6 full visual redesign.

---

## Visual references

The repository contains:
- `visual-references/page-ai.png`
- `visual-references/page-changes.png`

There is no dedicated Knowledge Management golden reference.
Use these only for shared CloudVision visual language:
- header/nav
- RTL conventions
- typography
- spacing
- cards
- borders/shadows

---

## Required management capabilities

### Customers/projects
- list/search
- create/edit
- delete with deliberate confirmation
- open details
- see systems belonging to customer

### Customer systems
- create/edit/delete
- exactly one customer/project
- description
- manage services used by the system

### Cloud services
- browse/search real mirrored `cmdb_ci_service`
- show source facts read-only
- show assignment group/owner source fact
- show consuming customer systems
- show dependencies in both directions
- edit CloudVision internal knowledge only

### System ↔ service usage
- add/remove relation
- optional usage note if schema supports it
- no duplicates
- service selector must use real `cmdb_ci_service`
- no free-text service creation

### Service dependencies
- directional relation
- show separately:
  - `השירות תלוי ב...`
  - `שירותים שתלויים בשירות הזה`
- prevent self dependency
- prevent duplicate edge

### Internal service knowledge
Edit the structured Phase 15.3 fields separately. Do not collapse them into one giant textarea.

### General/offline knowledge
Show Phase 15.4 general knowledge in a clearly separated reference section.
At minimum show:
- title
- topic/technology
- source/provenance
- license
- current/superseded/retired state
- version/import date

Do not present general knowledge as editable company truth.

---

## RAG update behavior

Company-knowledge edits must become searchable through the accepted Phase 15.4 incremental indexing/reconciliation path.

Do not rebuild the whole index for each save.

Required order:
1. authoritative DB write commits
2. affected search document becomes refresh/reconciliation candidate
3. indexing succeeds or fails independently
4. failure is visible/logged/retryable
5. active generation remains valid/fail-closed

Do not change E5 query semantics.

---

## API

Create/reuse backend CRUD APIs only for CloudVision-owned knowledge.

Required operations:
- customers list/search/create/read/update/delete
- systems list/create/read/update/delete
- system-service link add/remove
- service browse/search/read only
- dependency add/remove/list
- service knowledge read/create/update
- general knowledge list/read metadata

Do not create any endpoint that writes ServiceNow source fields.
Do not create a `create service` endpoint.

---

## UX

Required:
- RTL
- keyboard-accessible controls
- searchable service selector
- clear `מקור: ServiceNow` read-only source-fact presentation
- deliberate delete confirmations
- loading/empty/error/success states
- responsive layout
- no fake data

---

## Preserve Phase 15.2 status truth

Do not redesign the knowledge-source popup.
It must remain truthful:
- WhatsApp now has a real successful import/freshness state
- ServiceNow status comes from sync state
- Grafana DCI remains `לא מחובר` if still unavailable

---

## Boundaries

Do NOT start:
- Phase 15.6 full visual redesign
- Phase 15.7 ServiceNow watermark optimization
- Phase 15.8 integration closure
- Phase 16

Do not:
- write to ServiceNow
- create local cloud-service identities
- reintroduce `cloud_services`
- implement Grafana/DCI ingestion
- retrain/fine-tune models
- reset DEVELOPMENT
- redesign unrelated dashboards

Preserve all accepted Phase 15.1–15.4 contracts.

---

## Required validation

Backend tests must cover:
- CRUD/validation for CloudVision-owned knowledge
- no ServiceNow mutation endpoint
- service browse read-only
- association/dependency constraints
- knowledge writes create incremental search refresh/reconciliation candidates correctly
- failed indexing does not undo committed authoritative writes
- general knowledge remains reference/read-only
- no secret leakage

Frontend tests must cover:
- Knowledge Management appears under Cloud Teams
- customers CRUD
- systems CRUD
- service selector
- ServiceNow source facts visibly read-only
- system-service add/remove
- dependency add/remove
- structured service knowledge form
- general knowledge reference list
- delete confirmations
- RTL/accessibility
- loading/error/empty states

Then run normal full backend/frontend validation.

---

## Commit / push

After validation:
1. inspect final diff
2. confirm Phase 15.5 scope only
3. confirm ServiceNow GET-only
4. confirm no service creation path
5. confirm no Phase 15.6+ work
6. commit
7. push
8. confirm `HEAD == origin/main`
9. confirm clean worktree

Suggested commit:

`feat: add phase 15.5 knowledge management UI`

---

## Required final report

Return:

# CLOUDVISION PHASE 15.5 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## Backend API
List all new/reused routes and what is editable vs read-only.

## Customers/projects
- list/search
- create/edit/delete
- validation

## Customer systems
- create/edit/delete
- customer relation
- service usage relation

## Services
- authoritative source
- displayed ServiceNow fields
- proof no create/update/delete ServiceNow behavior exists
- consuming systems

## Dependencies
- directional behavior
- validation
- reverse dependents

## Service knowledge
- structured fields
- edit behavior
- provenance
- indexing behavior

## General knowledge
- read-only/reference presentation
- provenance/version/license state

## RAG refresh
- post-commit behavior
- incremental refresh/reconciliation
- failure isolation/retry
- proof no full rebuild per edit

## Frontend
- location under Cloud Teams
- RTL
- forms/selectors
- loading/error/empty states
- accessibility/responsiveness

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- no local service catalog
- no create-service endpoint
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
