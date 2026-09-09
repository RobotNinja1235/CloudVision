# CLOUDVISION — PHASE 15.5 REMEDIATION 2 PROMPT

## Status

The narrow independent Codex re-review after the first Phase 15.5 remediation returned:

`CORRECTIONS REQUIRED — DO NOT START PHASE 15.6`

The following are now CLOSED and must remain preserved:

- `CV-15.5-001` — stale company-document publisher ordering
- `CV-15.5-002` — shared source-publication/cutover coordination

Two P1 defects remain:

- `CV-15.5-003` — dependency-connected service profiles do not receive revision/refresh propagation when a referenced `cmdb_ci_service` changes
- `CV-15.5-RR-001` — targeted service-profile materialization can render dependency sys_ids while full materialization renders names, producing permanently conflicting documents at the same revision

This is an implementation remediation task.

Do not start Phase 15.6.

---

## Repository

`C:\VSCode Projects\CloudVision`

Expected baseline HEAD:

`e4bab1aa6ccb5a034bca7a4babcbee81165984fa`

Before editing:

- verify repository root
- branch `main`
- `HEAD == origin/main`
- tracked worktree clean
- review docs/remediation docs under `docs/phases/15.5/` may be intentionally untracked/added artifacts; do not treat them as product regressions
- do not rewrite the Codex findings as if they never happened

Read the companion implementation contract completely before changing code:

`docs/phases/15.5/PHASE_15.5_REMEDIATION_2_PROMPT.implementation.md`

---

# PRIMARY GOAL

Close both remaining P1 findings without weakening the already accepted protections.

The final architecture must guarantee:

1. every service profile whose rendered text changes because a referenced service changes receives an authoritative revision advance
2. targeted and full materialization of the same company document are byte/semantic/hash equivalent for the same database state
3. strict equal-revision/different-content rejection remains in place
4. stale-worker protection remains in place
5. source-publication barrier integration remains in place
6. missed hooks/restarts remain repairable from persisted state

---

# CV-15.5-003 — DEPENDENCY-AWARE REVISION PROPAGATION

## Current failure

`cmdb_ci_service` sync now bumps and refreshes:

- the changed service profile
- consuming customer/system profiles

but it does not traverse `CloudServiceDependency`.

If service B is renamed and service A depends on B, A's service profile text changes because it renders B's name.

If service C depends on A and C is renamed, A's reverse-dependency text may also change.

The affected profile(s) keep their previous company revision.

Because equal revision + different content is correctly rejected, reconciliation cannot fix them later.

## Required end state

When a source service changes, calculate the complete set of **company search-document identities whose rendered content changes**.

For service-profile documents, dependency closure must include both directions required by the actual builder:

- service → required dependency
- reverse dependents → service

Do not blindly recurse transitively unless the rendered document actually includes transitive dependency facts.

The closure must be derived from the actual search-document representation.

### Required invariant

If a field used in document X changes, the authoritative revision for X must advance in the same source-publication transaction that commits the source fact that changed it, or via another persisted mechanism proven restart-safe with no gap.

### Required tests

Add DB-backed tests for at least:

1. A depends on B; B renamed via normal ServiceNow sync → A profile revision advances and A's indexed dependency name changes
2. A depends on B; A renamed via normal ServiceNow sync → B's reverse-dependent text changes if B renders reverse dependents
3. process dies / no post-commit indexing hook after the source change → fresh reconciliation repairs all dependency-connected profiles
4. repeated reconciliation converges to zero owed work
5. no direct `servicenow/cmdb_ci_service` RAG document is introduced

---

# CV-15.5-RR-001 — TARGETED/FULL MATERIALIZATION MUST BE IDENTICAL

## Current failure

`load_service_profile_documents()` builds a dependency-name lookup from only the selected output service subset.

During a targeted refresh, a dependency outside the target subset can render as raw `sys_id`.

During a full refresh, the same dependency renders as the service name.

Therefore the same document identity and same authoritative revision can materialize to different content.

The strict equal-revision/different-content guard then correctly refuses the later correction, leaving the wrong targeted content persistent.

## Required end state

For any fixed database state:

```text
materialize(document_key, targeted=True)
==
materialize(document_key, full_corpus=True)
```

for:
- document body
- normalized semantic fields
- metadata that participates in the content/document hash
- dependency labels/names

The selected output subset may limit which documents are returned.

It must NOT limit the lookup data required to render those documents correctly.

## Preferred implementation direction

Inspect the actual loader and use the smallest deterministic solution.

Examples:

- first load target service rows
- collect all dependency endpoint sys_ids needed to render those target rows
- fetch names/required display fields for those referenced services independently of output selection

or

- use joins/batched lookup that includes referenced dependency endpoints even if they are not target documents

Avoid N+1 queries.

Do not load the entire service catalog unnecessarily if a bounded batched dependency lookup is sufficient.

## Required tests

Add tests proving:

1. targeted materialization and full materialization of the same service profile are identical
2. dependency names never degrade to raw sys_id only because the referenced service is outside the target subset
3. a targeted knowledge-profile edit followed by full reconciliation converges to zero owed work
4. two repeated full reconciliations remain no-op/idempotent
5. both outgoing and reverse dependency rendering are covered

---

# EXISTING BAD-DOCUMENT REPAIR

This is mandatory.

The bug may already have produced a document with:

- newest authoritative revision
- incorrect targeted dependency text
- same revision as the correct full materialization

After fixing the loader, strict equality protection would still reject the correction unless the authoritative revision advances.

Therefore inspect actual current state and implement a safe one-time repair strategy.

Acceptable approach:

- identify live service-profile documents whose content can depend on dependency-name rendering
- advance their persisted company revision once
- let normal incremental reconciliation republish the corrected canonical content

Prefer targeting dependency-connected profiles rather than touching unrelated company documents.

This may be implemented by:
- a small additive/backfill migration, OR
- an explicit idempotent remediation/backfill job that is run and documented during this phase

Choose the repository-consistent approach.

Requirements:
- no DEVELOPMENT reset
- no search compatibility bump solely to hide the defect
- no full generation rebuild unless genuinely required
- repair is idempotent / safe to rerun
- after repair, `outstanding_knowledge == {}`

If current DEVELOPMENT has no dependency edges and therefore no polluted profile is possible, still ensure the deployment/backfill path is safe for an environment that does.

---

# CLOSURE CONSISTENCY

Audit the company-document closure logic globally.

The same logical relationship graph should drive:

1. which authoritative document revisions are advanced
2. which document identities are targeted for post-commit refresh

Do not maintain two subtly different hand-written closure rules.

At minimum verify closure for:

### Service source change
Potentially:
- service profile
- consuming system profiles
- related customer profiles
- dependency-connected service profiles

### Customer change
Potentially:
- customer profile
- child system profiles
- consuming service profiles

### System change
Potentially:
- system profile
- customer profile
- used service profiles

### Usage-link change
Potentially:
- system profile
- customer profile
- service profile

### Dependency change
Potentially:
- dependent service profile
- required service profile if reverse dependents are rendered

### Service-knowledge change
- that service profile

If the actual builders render additional relationships, include them.

---

# DO NOT WEAKEN ACCEPTED FIXES

The following must remain unchanged in principle:

## Stale publisher protection

- incoming revision < indexed revision → reject
- incoming revision == indexed revision + different content → reject
- incoming revision == indexed revision + identical content → idempotent
- incoming revision > indexed revision → eligible

Do not "fix" RR-001 by allowing equal-revision different-content overwrite.

## Source publication barrier

All CloudVision-owned searchable writes remain enrolled in the same shared source-publication coordination domain.

Do not remove or bypass it.

## Post-commit indexing

Authoritative DB writes remain committed before embedding/indexing.

Indexing failure must not roll back authoritative data.

---

# RAG / GENERATION

Expected current state before remediation:

- generation 5 active
- `search-documents-v2`
- `retrieval-e5-instruct-v1`
- `intfloat/multilingual-e5-large-instruct`
- 1024 dimensions
- 125 documents
- 125 chunks

Verify actual state.

Prefer:
- no document-compatibility bump
- no new generation
- no rebuild

if only loader correctness/revision propagation changes.

If a one-time repair advances revisions, use incremental reconciliation/touch/embed as required.

Report exact counts and whether any embedding calls were needed.

---

# SERVICENOW BOUNDARY

Preserve:

- GET-only ServiceNow transport
- `cmdb_ci_service` as authoritative catalog
- no direct generic `cmdb_ci_service` RAG source document
- no `cloud_services`
- no local placeholder service
- no create-service endpoint

No ServiceNow mutation is allowed.

---

# PHASE BOUNDARIES

Do NOT start:

- Phase 15.6
- Phase 15.7
- Phase 15.8
- Phase 16
- Phase 21 team/org management

Do not:
- redesign frontend
- retrain models
- ingest Grafana/DCI
- reset DEVELOPMENT

Frontend should remain untouched unless an actual API contract change requires a minimal adjustment.

---

# REQUIRED TESTS

At minimum add/run DB-backed tests for:

## Dependency propagation
- source service rename propagates to outgoing dependency-connected profile
- source service rename propagates to reverse-dependent rendered profile when applicable
- restart/no-hook recovery
- repeated reconciliation convergence

## Materialization consistency
- targeted == full for the same service profile
- external dependency name resolved in targeted mode
- outgoing dependency label consistency
- reverse dependency label consistency
- targeted edit → full reconcile → zero outstanding
- repeated reconcile idempotency

## Existing protections
- stale A-late/B-new still passes
- equal-revision/different-content still rejected
- publication barrier/cutover race still passes
- rollback freshness still passes
- delete recovery still passes
- ServiceNow GET-only still passes

Then run:

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```

Run the full PostgreSQL-backed suite using the repository's correct test DB environment:

- `DATABASE_URL`
- `TEST_DATABASE_URL`

Then:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

If schema/migration changes:
- migration tests/round-trip
- regenerate data dictionary

Repository:

```powershell
git diff --check
```

If no frontend files changed, state that explicitly.

Do not claim tests that were not run.

---

# COMMIT / PUSH

Only after both remaining P1s are closed:

1. inspect final diff
2. verify CV-15.5-003 resolved
3. verify CV-15.5-RR-001 resolved
4. verify CV-15.5-001 and CV-15.5-002 remain closed
5. verify ServiceNow GET-only
6. verify no later-phase leakage
7. commit
8. push
9. confirm `HEAD == origin/main`
10. confirm worktree clean

Suggested commit:

`fix: close phase 15.5 dependency freshness gaps`

---

# REQUIRED FINAL REPORT

Return exactly:

# CLOUDVISION PHASE 15.5 REMEDIATION 2 REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- branch
- worktree

## CV-15.5-003
- root cause
- dependency-aware closure
- revision propagation
- sync behavior
- restart/reconciliation behavior
- tests
- status: RESOLVED / OPEN

## CV-15.5-RR-001
- root cause
- targeted/full materialization fix
- dependency lookup behavior
- canonical hash/content equivalence
- existing-bad-document repair
- tests
- status: RESOLVED / OPEN

## Preserved fixes
- CV-15.5-001 status
- CV-15.5-002 status
- stale-worker rule
- source-publication barrier

## Company-document closure
Describe the final authoritative closure rules for:
- service changes
- customer changes
- system changes
- usage-link changes
- dependency changes
- service-knowledge changes

## Existing-state repair
- whether polluted documents were possible in current DEVELOPMENT
- repair mechanism
- revisions advanced
- documents refreshed/touched/embedded
- outstanding work after repair

## RAG / generation
- active generation
- compatibility
- rebuild yes/no
- documents
- chunks
- embedding model/dimension

## Boundaries
PASS/FAIL:
- ServiceNow GET-only
- cmdb_ci_service authoritative
- no direct cmdb service RAG document
- no cloud_services
- no local placeholder service
- no create-service path
- no Phase 15.6+
- no Phase 16
- no Phase 21
- no model retraining
- no DEVELOPMENT reset
- Phase 15.1–15.4 preserved
- accepted Phase 15.5 UI/API boundaries preserved

## Tests
Exact commands and exact results.

## Final status

If both remaining P1s are resolved and no new P0/P1/P2 remains:

`CLOUDVISION PHASE 15.5 REMEDIATION 2 COMPLETE — DEPENDENCY FRESHNESS GUARANTEED`

Otherwise:

`CLOUDVISION PHASE 15.5 REMEDIATION 2 INCOMPLETE — DO NOT START PHASE 15.6`
