# CLOUDVISION — PHASE 15.5 REMEDIATION 2 IMPLEMENTATION CONTRACT

## 1. Purpose

This remediation closes the two remaining P1 defects found by the second independent Codex review.

The accepted first remediation already established:

- persisted `company_search_revisions`
- strict stale-publisher rejection
- shared source-publication barrier enrollment for company writes
- restart-safe owed-work detection
- rollback/delete recovery for covered relationships

Do not replace those mechanisms.

The remaining work is to make the **dependency graph and materialization semantics fully consistent** with that freshness model.

---

## 2. Findings

### CV-15.5-003
A `cmdb_ci_service` source change does not advance revisions for service profiles that reference the changed service through `CloudServiceDependency`.

### CV-15.5-RR-001
Targeted profile materialization uses an incomplete dependency-name lookup, so the same profile can render raw sys_ids in targeted mode and names in full-corpus mode.

Both are P1.

---

## 3. Canonical materialization invariant

For a fixed committed database state and a fixed company document identity:

```text
targeted_materialization(document_key)
==
full_materialization(document_key)
```

This equality must hold for every field that contributes to:

- rendered document text
- semantic/document hash
- source metadata relevant to publication equality

Target selection determines **which documents are returned**, never **which reference data is available to render them**.

---

## 4. Service-profile loader repair

Audit:

`backend/app/services/search/knowledge_sources.py`

especially:
- `load_service_profile_documents()`
- dependency lookup construction
- reverse dependency lookup construction

The loader should:

1. resolve the output target service ids
2. load the dependency edges needed to render those target profiles
3. collect every referenced endpoint service id needed for display
4. fetch required display fields for those endpoints in one/batched queries
5. render names consistently regardless of whether the referenced service is itself in the output subset

Avoid N+1.

Do not substitute raw sys_id when the referenced source service exists and its display name is available.

If a referenced service truly does not exist in `cmdb_ci_service`, follow existing broken-reference semantics deliberately and test them.

---

## 5. Outgoing and reverse dependencies

Determine the actual builder semantics.

For each target service profile:

### Outgoing
If A depends on B, A may render B's name.

### Reverse
If C depends on A, A may render C's name as a dependent.

Targeted rendering must resolve names for both sets.

Tests must cover both directions.

---

## 6. Dependency-aware affected closure

Audit:

`resolve_company_closure()`

and all callers that mark/touch authoritative revisions and refresh documents.

The closure must identify every document whose text is affected by a changed source service.

For a source-service field update to S:

At minimum:
- S service profile
- consuming system profiles that render S's identity
- related customer profiles that render those systems/services
- each service profile that directly references S as an outgoing dependency
- each service profile that directly references S as a reverse dependent

Do not recursively include dependency-of-dependency unless the builder renders transitive facts.

The rule should match the builder, not an abstract graph traversal preference.

---

## 7. Revision closure equals refresh closure

A key acceptance property:

```text
documents whose content can change
==
documents whose authoritative revisions advance
==
documents targeted for post-commit refresh
```

It is acceptable for refresh targeting to include a harmless superset.

It is not acceptable for revision advancement to omit a document whose content changes.

Centralize/derive closure where possible.

Do not duplicate divergent relationship logic between:
- revision marking
- post-commit refresh
- outstanding reconciliation

---

## 8. ServiceNow sync transaction

For `cmdb_ci_service` sync:

1. determine writable/changed services using the existing sync path
2. inside the same source-publication/DB transaction:
   - write mirror facts
   - advance company revisions for the complete affected closure
3. commit
4. after commit:
   - refresh the same closure incrementally
5. on refresh failure:
   - persisted revisions make work owed

No gap may exist where mirror facts commit but required dependency-connected profile revisions do not.

---

## 9. Historical import path

The first remediation also marked profiles during the historical service import.

Audit that path too.

If service data can enter/update through both:
- historical import
- incremental sync

both must use the same dependency-aware revision closure semantics.

Do not leave one path stale.

---

## 10. Existing bad-document recovery

### Why needed

Before the fix, targeted refresh could publish:

```text
Depends on: <raw sys_id>
```

at revision R.

Correct full materialization would produce:

```text
Depends on: Redis
```

also at revision R.

Strict equality protection correctly refuses the second one.

Therefore code correction alone is insufficient for already polluted states.

### Required repair

Create a safe one-time mechanism that increments revision for potentially affected live service-profile identities.

Prefer:
- profiles that participate in at least one dependency edge, including both endpoints

Then run normal reconciliation.

Possible implementations:

#### Migration
An additive Alembic migration may atomically increment/create revision rows for dependency-connected service-profile identities.

Pros:
- guaranteed deployment execution

Cons:
- migration contains data backfill logic

#### Explicit remediation job
A versioned idempotent local job can touch affected revisions once and report counts.

Pros:
- operationally explicit

Cons:
- deployment must guarantee it is run

Choose based on repository conventions.

Whichever is chosen must be:
- deterministic
- safe to rerun
- secret-safe
- no reset
- no full corpus rebuild

Report exactly what was touched.

---

## 11. No compatibility bump by default

The canonical full materialization was already intended to use service names.

This remediation makes targeted materialization match it.

Therefore, unless actual document schema/text contract changes globally, do not bump:
- `INDEX_DOCUMENT_VERSION`
- query semantics
- embedding compatibility

A revision touch/backfill is the correct mechanism for polluted same-revision docs.

---

## 12. Reconciliation convergence

Add a test sequence:

1. construct dependency graph
2. publish a profile via targeted refresh
3. run full reconciliation
4. assert no content/hash conflict
5. assert `outstanding_knowledge == {}`
6. run full reconciliation again
7. assert no extra embedding/write work

This directly closes the RR-001 failure.

---

## 13. Restart recovery

Add a test:

1. dependency-connected source service changes
2. source transaction commits and revisions advance
3. suppress/kill post-commit refresh
4. create fresh service/repository instances
5. run reconciliation
6. all affected profiles converge
7. no outstanding work remains

This directly closes the remaining CV-15.5-003 recovery gap.

---

## 14. Stale-worker regression

Re-run the first remediation's stale-worker tests unchanged.

Do not weaken:
- older revision rejection
- equal revision different hash rejection

If any test is updated, explain why it remains at least as strict.

---

## 15. Publication barrier regression

Re-run the cutover/source-publication tests.

The new dependency closure must not:
- take embedding calls while holding source barrier
- introduce lock ordering cycles
- move refresh before commit

---

## 16. Database query efficiency

Dependency-aware rendering/closure should be batched.

Add query-count tests if existing conventions support them.

Avoid:
- one query per dependency
- one query per service reference
- full-table load on every single targeted service edit unless the catalog size and existing architecture explicitly justify it

Correctness first, then bounded query behavior.

---

## 17. Broken-reference handling

Although FK constraints should normally prevent missing dependency endpoints, audit delete/restrict behavior.

If broken data can exist through migration/import edge cases:
- render a deterministic safe fallback
- do not silently alternate between name and sys_id depending on load mode

Targeted/full equivalence still applies.

---

## 18. Current DEVELOPMENT verification

Before/after code changes, inspect read-only:

- number of `cloud_service_dependencies`
- service-profile documents
- current revision rows for dependency-connected profiles
- current outstanding knowledge

Do not invent dependency test data in DEVELOPMENT merely to demonstrate correctness.

Use `cloudvision_test` for test graphs.

If DEVELOPMENT currently has zero dependency edges, state that explicitly.

---

## 19. Tests required

Create/extend focused tests with explicit names for:

### Materialization
- `test_targeted_profile_matches_full_profile_with_outgoing_dependency`
- `test_targeted_profile_matches_full_profile_with_reverse_dependency`
- `test_targeted_refresh_never_renders_existing_dependency_as_raw_sys_id`
- `test_targeted_then_full_reconciliation_converges`

### ServiceNow sync
- `test_cmdb_service_rename_advances_dependent_profile_revision`
- `test_cmdb_service_rename_advances_reverse_dependency_profile_revision`
- `test_cmdb_dependency_refresh_survives_missing_post_commit_hook`
- `test_repeated_reconciliation_reaches_zero_outstanding`

Exact test names may follow repository conventions.

Also retain/re-run:
- stale worker
- equal revision conflict
- cutover race
- rollback freshness
- delete recovery
- ServiceNow GET-only

---

## 20. Validation

Focused suites first.

Then:

```powershell
cd "C:\VSCode Projects\CloudVision\backend"
.\.venv\Scripts\python.exe -m pytest -m "not integration"
```

Full DB suite with:
- `DATABASE_URL`
- `TEST_DATABASE_URL`

both pointing at the accepted isolated test DB per repository convention.

Then:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
```

If migration:
- migration suite
- downgrade/upgrade checks where repository requires
- regenerate data dictionary

Finally:

```powershell
git diff --check
```

Frontend should remain unchanged; if it does, report zero frontend files changed.

---

## 21. Acceptance

The phase remediation is complete only if:

- `CV-15.5-003` RESOLVED
- `CV-15.5-RR-001` RESOLVED
- `CV-15.5-001` remains CLOSED
- `CV-15.5-002` remains CLOSED
- no new P0/P1/P2
- full backend regression passes
- ServiceNow GET-only remains intact
- no later-phase leakage

After Claude completes, return to Codex for one final narrow re-review before Phase 15.6.
