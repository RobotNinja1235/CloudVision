# CLOUDVISION — PHASE 15.3 REMEDIATION PROMPT

## Status

Phase 15.3 is **NOT accepted yet**.

Current repository HEAD reported by the implementation agent:

`d83df9a136a1b538f3c5a5f14fe8c863e2d7a1ef`

The Phase 15.3 report explicitly states that the required `cmdb_ci_service` mirror was not implemented because ServiceNow discovery returned HTTP 401.

At the same time, the implementation created a separate `cloud_services` catalog with local/serviceNow source modes.

That violates the binding Phase 15.3 source-of-truth rule.

This remediation must correct that architecture before Phase 15.4 begins.

Repository:

`C:\VSCode Projects\CloudVision`

Read the companion remediation contract completely before changing code:

`PHASE_15.3_REMEDIATION_PROMPT.implementation.md`

---

## Primary blocker

The Phase 15.3 contract says:

- ServiceNow `cmdb_ci_service` is the authoritative service catalog.
- CloudVision must not create a second independent service catalog.
- If the mirror does not exist, add `cmdb_ci_service` to the existing GET-only ServiceNow mirror infrastructure.
- Company-owned knowledge may point to that mirror, but it must not replace it.

The current implementation instead created:

`cloud_services`

with fields/semantics including:

- local service identity
- ServiceNow reconciliation id
- `source = servicenow | local`
- locally created placeholder services

This must be removed as the canonical service catalog.

---

## Authentication gate

Before changing the ServiceNow field contract:

1. Verify current repository/branch/worktree.
2. Verify ServiceNow credentials/configuration without printing secrets.
3. Run the project's existing **read-only** discovery path.
4. If ServiceNow still returns 401:
   - STOP the ServiceNow-contract portion.
   - Do NOT guess field names.
   - Do NOT invent a `cmdb_ci_service` schema.
   - Report `BLOCKED BY SERVICENOW AUTHENTICATION`.
   - Do not claim Phase 15.3 complete.

Do not print:
- passwords
- tokens
- Authorization headers
- secret environment values

The user may need to restore the credentials manually.

---

## Required end state

After working ServiceNow authentication is restored:

1. Discover the real `cmdb_ci_service` contract using the repository's accepted discovery flow.
2. Add `cmdb_ci_service` to the existing ServiceNow mirror/sync architecture.
3. Preserve the physical ServiceNow table name locally.
4. Preserve source facts as source facts.
5. Keep ServiceNow transport GET-only.
6. Remove the separate canonical `cloud_services` catalog.
7. Point all Phase 15.3 knowledge relationships directly at the mirrored `cmdb_ci_service` identity:
   - customer system -> service
   - service -> service dependency
   - service -> internal knowledge
8. Remove local-placeholder service semantics.
9. Never allow CloudVision to create a fake source service when ServiceNow has no matching service.
10. Preserve customers, customer systems, dependencies, and knowledge as CloudVision-owned data.

---

## Team ownership

Do not guess how service ownership is represented.

Use the discovered `cmdb_ci_service` field contract.

If the source exposes a stable assignment-group reference/sys_id and the existing `teams` model provides a valid normalization seam, use it.

If the source only exposes a display value under the accepted sync contract, preserve that source fact and do not fabricate a normalized FK.

The authoritative ownership fact must remain traceable to ServiceNow.

---

## Migration rule

Do not rewrite already-applied migration history silently.

Create a corrective migration after `0018` if required.

Before choosing the migration strategy:

- inspect row counts in all Phase 15.3 tables
- confirm whether `cloud_services` or its association tables contain any user data

If all affected service tables are empty, a targeted schema correction is acceptable.

If non-empty data exists:
- do not silently discard it
- reconcile only rows that can be proven against discovered ServiceNow service identities
- fail clearly on unverifiable local placeholder services

No database reset.

---

## Preserve

Do not disturb:

- customers
- customer systems
- valid system/service relationship semantics
- directional service dependencies
- internal service knowledge fields
- Phase 15.1 AI contracts
- Phase 15.2 sessions/history/status UI
- current RAG generation
- Change semantics
- problem/incident semantics

No RAG rebuild is expected.

---

## Boundaries

Do NOT start:

- Phase 15.4
- Phase 15.5
- Phase 15.6
- Phase 15.7
- Phase 15.8
- Phase 16

Do not import WhatsApp.

Do not implement Grafana/DCI ingestion.

Do not build the Knowledge Management UI.

Do not implement broad ServiceNow watermark optimization.

Do not retrain/fine-tune models.

---

## Required validation

Focused tests must prove:

- `cmdb_ci_service` is the authoritative mirrored service entity
- no canonical `cloud_services` duplicate remains at migration head
- no local placeholder service creation path exists
- customer-system/service associations reference the mirrored service
- service dependencies reference the mirrored service
- service knowledge references the mirrored service
- source service records cannot be deleted by CloudVision-owned relationship cascades
- ServiceNow remains GET-only
- discovery/sync contract is based on real discovered fields
- no POST/PUT/PATCH/DELETE ServiceNow transport exists

Then run:

- relevant focused pytest
- `pytest -m "not integration"`
- full backend pytest if practical
- `ruff check .`
- `ruff format --check .`
- generated data-dictionary verification
- Alembic upgrade/downgrade checks as appropriate
- `git diff --check`

Frontend should remain untouched.

---

## Commit / push

Only when the authentication gate is satisfied and the required architecture is complete:

1. review final diff
2. verify Phase 15.3 only
3. commit
4. push
5. confirm `HEAD == origin/main`
6. confirm clean worktree

Suggested commit:

`fix: align phase 15.3 services with cmdb source`

---

## Final report

Return:

# CLOUDVISION PHASE 15.3 REMEDIATION REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## ServiceNow authentication gate
- discovery result
- no secrets printed
- whether Phase 15.3 was blocked or unblocked

## cmdb_ci_service
- discovered fields
- mirror/model
- sync integration
- ownership semantics
- GET-only proof

## Duplicate catalog correction
- what happened to `cloud_services`
- migration strategy
- whether any existing data required reconciliation

## Knowledge relationships
Explain:
- customer -> systems
- system <-> cmdb_ci_service
- cmdb_ci_service -> cmdb_ci_service dependency
- cmdb_ci_service -> internal knowledge
- team/assignment-group ownership

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- no duplicate service catalog
- no local placeholder services
- no DEVELOPMENT reset
- no WhatsApp import
- no Grafana ingestion
- no Phase 15.4+
- no Phase 16
- no RAG rebuild
- Phase 15.1/15.2 preserved

## Tests
Exact commands and exact results.

## Final status

If complete, end exactly:

`CLOUDVISION PHASE 15.3 REMEDIATION COMPLETE — CMDB SERVICE AUTHORITY RESTORED`

If authentication still blocks the work, end exactly:

`CLOUDVISION PHASE 15.3 BLOCKED — RESTORE SERVICENOW AUTHENTICATION`
