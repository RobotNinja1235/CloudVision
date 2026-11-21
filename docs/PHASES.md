# CloudVision — PHASES.md

> **Planning update — 2026-09-29:** The [Phases 18–20 amendment](#phases-18-20-planning-amendment-2026-09-29) below is the current consolidated contract for those planned phases. Earlier wording is retained as history; the amendment names the specific superseded rules and does not claim implementation or acceptance.

## How to Use This File

CloudVision should be implemented in strict phases.

Each phase gets two dedicated files. **The naming convention changed at Phase
15**, and both forms are live in the repository:

**Phases 01–14 — historical, unchanged:**

```text
PHASE_XX_PROMPT.md
PHASE_XX_IMPLEMENTATION.md
```

These files are **not renamed**. Every existing cross-reference to them stays
valid.

**Phase 15 onward — binding for every new phase:**

> **Explicit exception for Phases 18–20:** Use the six descriptive package filenames listed in the [current amendment](#phases-18-20-planning-amendment-2026-09-29). Keep the generic convention below for other applicable phases and preserve all historical filenames.

```text
PHASE_<NUMBER>_PROMPT.implementation.md
PHASE_<NUMBER>_PROMPT.prompt.md
```

For example `PHASE_15_PROMPT.implementation.md` and
`PHASE_15_PROMPT.prompt.md`; the next phase uses
`PHASE_16_PROMPT.implementation.md` and `PHASE_16_PROMPT.prompt.md`.

**Do not create `PHASE_16_IMPLEMENTATION.md` or `PHASE_16_PROMPT.md`**, or any
other pre-Phase-15 form, for a phase from 15 onward.

The prompt file tells Claude Code exactly what to build in that phase.

The implementation file defines the expected architecture, files, migrations, APIs, tests, acceptance criteria, and verification steps.

Do not implement future-phase features early unless they are required foundations.

Every phase must finish with tests and a working repository before starting the next phase.

## Amendments to completed phases

A completed phase is not rewritten as though it never happened. If a later architectural requirement changes a completed phase, add a named amendment, verify the existing phase still passes, and complete the amendment before any future phase that depends on it.

The AI deployment requirement was clarified after Phase 09. The execution order from this point is:

```text
Phase 01 AI Gateway Amendment
→ Phase 07 LiteLLM Amendment
→ Phase 10
→ Phase 11
→ Phases 12–24
→ Phase 25 Company Network & AI Platform Cutover
```

Phases 01–09 remain historically completed; the amendments extend the relevant foundations without erasing that history.

A second clarification followed, after Phase 09 and the Phase 01 amendment
were accepted: CloudVision's operational database is **continuously mutable**,
so the search index is refreshed incrementally and the model is never
retrained. `PROJECT_SPEC.md` §2.6 and §7.4 hold the contract; Phase 10 owns
the implementation, Phase 24 the end-to-end freshness scenarios, and Phase 25
the final controlled re-embed.

## Current implementation status

> **Status-reading note — 2026-09-29:** The entries below preserve their historical statements and later amendments. This update adds planning for 18–20 only; it does not independently verify current branch integration or promote a planned phase to FINAL. See the [entry-gate clarification](#phases-18-20-planning-amendment-2026-09-29).

As of the current repository state:

- **Phases 01–16 are completed and FINAL for product execution.**
- **Phase 17 — Big Project Timeline — is the next implementation phase.**
- Phase 01 AI Gateway Amendment is completed and FINAL.
- The Incremental RAG Architecture Amendment is completed and FINAL.
- Phase 07 LiteLLM Classification Backend Amendment is completed and FINAL.
- Phase 10 remains FINAL; its search-generation, freshness, reconciliation and publication contracts were preserved through Phase 11.
- Phase 11 — Hebrew AI Assistant / AI Home — is FINAL. Its final independent Codex acceptance returned **READY FOR PHASE 12**, with `CV-11-001` through `CV-11-010` resolved.
- Phase 11 implementation commit: `6791379` (`Complete Phase 11 Hebrew AI assistant`).
- Phase 11 closure commit: `63578cd` (`Mark Phase 11 final`).
- Claude Code is the primary implementer and Codex is the independent read-only reviewer for significant future phases.
- Phase 12 Shared Web Layout, Navigation, and Time Filter is completed and FINAL.
  Its final independent Codex acceptance returned **READY FOR PHASE 13**, with
  `CV-12-001` through `CV-12-004` resolved.
- **Phase 13 — Change Activity Statistics Dashboard — is FINAL.** Its final
  independent Codex acceptance returned **READY FOR CLOSURE**, with
  `CV-13-001` through `CV-13-012` resolved and no blocking correctness findings
  remaining.
  - Specified by `phases/13/PHASE_13_PROMPT.md` and
    `phases/13/PHASE_13_IMPLEMENTATION.md`.
  - Six read-only endpoints under `/api/analytics/changes`, all aggregating in
    PostgreSQL, all taking the Phase 12 `{from,to,timezone}` contract.
  - **No Phase 13 migration was required.** The one unindexed filter column was
    measured rather than argued about; `alembic/` is untouched by this phase.
  - Phase 13 implementation commit: `96fccd5`
    (`Complete Phase 13 change activity dashboard`).
  - Phase 13 closure commit: `Mark Phase 13 final`.
- **Phase 14 — Incident / Ticket Dashboard — is FINAL.** Its final
  independent acceptance returned **PHASE 14 READY**, with `CV-14-001` through
  `CV-14-007` resolved and no blocking correctness findings remaining.
  - Specified by `phases/14/PHASE_14_PROMPT.md` and
    `phases/14/PHASE_14_IMPLEMENTATION.md`.
  - The shape of the phase followed from the real schema rather than from what
    ServiceNow usually has: there is no incident state history, so
    backlog-over-time is not knowable; there is no catalogue for service,
    customer or caller, so those dimensions are deferred; and `priority` has no
    choice metadata, so it is shown as a number and never as a severity name.
  - Six read-only endpoints under `/api/analytics/incidents`, split into
    range-scoped metrics on two axes (`opened_at`, `resolved_at`) and a clearly
    separated current-state snapshot whose endpoints take no time parameters at
    all. Each snapshot answers from one coherent PostgreSQL statement, so its
    capture instant describes the state it actually returned.
  - **No Phase 14 migration was required.** A candidate `resolved_at` index was
    measured rather than argued about and was slower at every 500,000-row run;
    `alembic/` is untouched by this phase.
  - Phase 14 implementation commit: `514a97c`
    (`Complete Phase 14 incident dashboard`).
  - Phase 14 closure commit: `Mark Phase 14 final`.
- **Phase 15 — Request Dashboard — is FINAL.**
  - Planning commit: `eeb938c` (`Plan Phase 15 request dashboard`), accepted
    independently with `CV-15-PLAN-001` through `CV-15-PLAN-008` resolved.
  - Specified by `phases/15/PHASE_15_PROMPT.prompt.md` and
    `phases/15/PHASE_15_PROMPT.implementation.md`. **Phase 15 introduces a new
    filename convention** — `PHASE_<N>_PROMPT.implementation.md` and
    `PHASE_<N>_PROMPT.prompt.md` — binding from this phase onward. Historical
    Phase 14 and earlier filenames are unchanged.
  - **Implementation complete**, and independently reviewed at every stage: the
    planning package was **accepted** with `CV-15-PLAN-001` through
    `CV-15-PLAN-008` resolved, the implementation **passed independent review**
    with `CV-15-001` through `CV-15-004` resolved, and **closure verification
    passed** with `CV-15-CLOSE-001` and `CV-15-CLOSE-002` resolved. No BLOCKER,
    P1 or P2 finding remains.
  - Phase 15 implementation **committed** as `5b40bed`
    (`Complete Phase 15 request dashboard`).
  - Phase 15 closure-preparation commit: `6cdb1e6`
    (`Align Phase 15 pre-closure lifecycle`).
  - Phase 15 closure commit: `Mark Phase 15 final`.
  - Planning was done against the real `sc_req_item` mirror, and the shape of
    the phase follows from it: there is no completion timestamp of any kind, so
    fulfilment duration and closure throughput are not knowable; there is no
    request state history, so no completion *event* exists; and request state
    choices were captured from samples rather than choice metadata, so states
    are shown as numbers and never as invented labels.
  - **The stated goal of urgent-priority misuse detection is DEFERRED**, and the
    plan says so first rather than quietly dropping it. Deciding that a request
    should not have been urgent is a classification judgement; there is no
    outcome signal, `impact` is not mirrored, and Phase 15 analytics are
    AI-independent. Customer-level rates are deferred because `company` and
    `requested_for` are raw sys_ids with no local catalogue. Phase 15 delivers
    the deterministic foundation instead: how much of the intake is marked
    urgent, by which team, and how that moves over time.
  - **Seven required metrics served by exactly seven read-only endpoints** under
    `/api/analytics/requests`: **five range metrics** (opened count, by team, by
    urgency, by priority, and a one-series trend) on the single `opened_at`
    axis, plus **two current-state snapshots** (open by state, oldest open)
    whose endpoints take no time parameters at all.
  - **Raw integers are the identity; labels are neutral and fixed.** `state`,
    `urgency` and `priority` render as `מצב <n>`, `דחיפות <n>` and
    `עדיפות <n>`, or `ללא מצב` / `ללא דחיפות` / `ללא עדיפות` when NULL. The
    sampled values are never promoted to labels, in English or translation, and
    no value maps to a severity name.
  - No migration expected. **Three** index candidates are recorded as benchmark
    questions rather than decisions: `(assignment_group)`;
    `(state) WHERE active IS TRUE`; and
    `(opened_at, sys_id) WHERE active IS TRUE AND opened_at IS NOT NULL`. Each
    must be measured independently before any migration is proposed.
- **Phase 16 — Problem Dashboard — is FINAL for product execution.**
  - Core Problem implementation: `77e8c5a`.
  - Consolidated cross-dashboard stabilization and visual remediation landed on
    `phase-16.1-stabilization`; the final branch cleanup/push is `303244f`.
  - The stabilization closed the remaining Phase 15 lifecycle/atomicity gaps,
    both independent Phase 16 correctness findings, the stale-backend runtime
    fault, Changes ranking/UI defects, cross-dashboard team identity, official
    source logos, chart-motion consistency, and the accepted AI/Changes visual
    redesign.
  - The last independent re-review left only a narrow 900×1000 AI background
    composition preference. The product owner explicitly accepted the current
    responsive background and waived another Codex gate for that preference.
    No backend/data-correctness finding remains open.
  - **Integration gate for Phase 17:** Phase 17 must be based on a commit that
    contains `303244f`. If `main` has not yet absorbed it, do not branch Phase 17
    from stale `main`; use the pushed stabilization head or stop and report the
    integration gap.
- **ChangeForge — ServiceNow Change Lifecycle & Intelligence Amendment — is
  ACCEPTED and IMPLEMENTED; development closure is PENDING REMEDIATION, and
  the Change source contract has since been realigned onto the instance's
  custom `u_state` / `u_type` fields (migration `0015`).**
  Planning passed independent review with `CV-CF-PLAN-001` through
  `CV-CF-PLAN-008` resolved, implementation passed with `CV-CF-IMPL-001`
  through `CV-CF-IMPL-010` resolved, and the runtime landed in migrations
  `0013_changeforge_change_contract` and `0014_changeforge_source_exact`, and
  the `app.services.changeforge` package. It supersedes specific Change
  contracts inside Phases 03, 04, 05, 06, 07, 10, 11 and 13, which remain
  historically FINAL. The controlled cutover was **run against development
  only, on 2026-09-02**, and reached `COMPLETED` — but final closure review
  then found `CV-CF-CLOSE-001` and `CV-CF-CLOSE-002`, so that run was **not
  accepted**. Development was subsequently rebuilt clean rather than repaired:
  the old cutover backup was deliberately **not** restored, because restoring
  it would have carried the retired contract's data forward under the new
  column names. No production environment exists to run any of this against;
  Phase 23 is where one is built. See the amendment section below.
  - Source realignment: `5bce031`, `c8908ba`, `f5c7806`.
  - Change dashboard redesign and its analytics backend: `0861076`, `9aab8b6`.

### Phase 01–10 audit corrections

Phase 10 was accepted only after four independent review rounds. The trail is
kept deliberately: each finding was real, and the record of what was wrong is
more useful than a clean-looking history.

1. An independent Codex audit of Phases 01–10 raised **five** findings.
2. A second review (GPT-5.6 Sol) confirmed three resolved and found **two**
   blockers remaining, plus one operator-documentation defect.
3. A third confirmed the boundary-recapture correction and left **one**
   blocker: the privileged write capability was still forgeable and revivable.
4. Two further product-correctness findings followed — `CV-FINAL-10-001`
   (classification-derived freshness) and `CV-FINAL-10-002` (two-sided
   completeness was documented but not binding).

All are **RESOLVED**. None was a new phase, and none re-specified accepted work.

| Phase | Correction | Status |
|---|---|---|
| 05 | original phase remains implemented as accepted; joins the shared source-publication barrier ([record](phases/5/PHASE_05_CORRECTION.md)) | **FINAL** |
| 07 | classification correctness unchanged; CLI success semantics and obsolete operator wording corrected ([record](phases/7/PHASE_07_CLI_CORRECTION.md)) | **FINAL** |
| 09 | original phase remains implemented as accepted; projection publication joins the same barrier ([record](phases/9/PHASE_09_CORRECTION.md)) | **FINAL** |
| 10 | retrieval linearization, cross-phase activation serialization, boundary recapture under the exclusive barrier, guard-scoped write capability, CLI partial-failure status, classification-derived freshness, two-sided completeness ([record](phases/10/PHASE_10_CORRECTIONS.md)) | **FINAL** |

Phases 02, 03, 04, 06 and 08 were not modified.

The cross-phase concurrency contract these corrections establish is recorded in
`PROJECT_SPEC.md` §7.5, and the search freshness contract in the same section.

The next execution sequence is:

```text
Phases 13–22 Product dashboards, pages and analytics
→ Phase 23 Closed-Network Hardening
→ Phase 24 End-to-End Verification and Handover
→ Phase 25 Company Network & AI Platform Cutover
```

---

# Phase 01 — Repository Foundation and Architecture

## Goal

Create the project foundation without implementing business-specific ingestion.

## Deliverables

- Backend project structure.
- Frontend project structure.
- PostgreSQL connection.
- Alembic.
- Base FastAPI app.
- React/TypeScript app.
- Environment configuration.
- Structured logging.
- Health endpoint.
- Docker/local development setup if useful.
- Testing foundations.
- Documentation skeleton.

## Key decisions

- FastAPI backend.
- PostgreSQL + pgvector-ready database.
- React + TypeScript frontend.
- Local-only production architecture.
- No ServiceNow write operations.
- No hard-coded secrets.

## Acceptance criteria

- Backend starts.
- Frontend starts.
- Database migrations run.
- `/api/health` works.
- Tests run in one command.
- `.env.example` contains placeholders only.

## Phase 01 Amendment — AI Deployment Profiles and Gateway Foundation

**Execution note:** introduced after Phase 09 and completed before the Phase 07 LiteLLM amendment and Phase 10.

### Goal

Add environment-aware AI configuration without performing inference yet.

### Scope

- `DEPLOYMENT_PROFILE` with at least `development` and `company`.
- Separate LLM-gateway configuration from embedding-backend configuration.
- LiteLLM-compatible LLM gateway contract.
- Development profile may use an explicitly enabled external LiteLLM-compatible endpoint for synthetic/test data only. *(Superseded by Phase 15.1: `AI_ALLOW_EXTERNAL_DEV` is the whole of the opt-in. `AI_DATA_POLICY` and `AI_DEVELOPMENT_DATA_IS_SYNTHETIC` are declarations about a deployment's records and are consulted by no runtime path.)*
- Company profile permits only approved internal AI endpoints and must be able to operate without public internet.
- External development AI access is disabled by default and requires explicit opt-in.
- AI gateway credentials remain environment/secrets only.
- Sanitized configuration diagnostics must never reveal tokens.
- No model inference or embedding requests in this amendment.
- No database migration is expected.

### Architectural rule

```text
CloudVision
├─ LLMGateway
│  └─ LiteLLM-compatible endpoint
└─ EmbeddingBackend
   └─ pluggable backend implemented in Phase 10
```

The LLM gateway and embedding backend are different capabilities. In the intended company deployment, LLMs are exposed through the company's internal LiteLLM service while `Multilingual-e5-Large-Instruct` is provided locally as the planned text embedding backend.

### Acceptance criteria

- Development and company profiles validate deterministically.
- Company profile rejects accidental public/external AI endpoints.
- Development external AI requires explicit opt-in and a synthetic/test-only policy. *(Superseded by Phase 15.1: `AI_ALLOW_EXTERNAL_DEV` is the whole of the opt-in. `AI_DATA_POLICY` and `AI_DEVELOPMENT_DATA_IS_SYNTHETIC` are declarations about a deployment's records and are consulted by no runtime path.)*
- No AI network request occurs during settings import, application startup, or `/api/health`.
- Existing ServiceNow GET-only protections are unchanged; AI gateway POST semantics must never weaken or broaden ServiceNow permissions.
- Existing Phase 01–09 regressions remain green.
- `DATA_DICTIONARY.md` remains generated from SQLAlchemy models and is unchanged when no schema changes occur.

---

# Phase 02 — ServiceNow Schema Discovery and Read-Only Adapter

## Goal

Discover and validate the actual internal ServiceNow table and field names before building the mirror schema.

This phase exists because the planning document refers to activity/request tables with inconsistent names.

## Scope

Validate the exact internal identities of the intended datasets:

- problems
- change activities
- incidents
- request items

Inspect:

- internal table names
- `sys_id`
- `sys_updated_on`
- state field
- planned start field
- planned end field
- duration field
- team/assignment fields
- title/short description
- full description
- implementation/details fields
- customer/service references needed later

## Deliverables

- Read-only `ServiceNowAdapter`.
- Metadata discovery command.
- Source schema report.
- Explicit source table configuration.
- Unit tests using fixtures.
- Guardrails preventing POST/PATCH/PUT/DELETE.

## Acceptance criteria

- Exact table/field names are recorded.
- No schema is guessed.
- Adapter can fetch records with pagination.
- Adapter can filter by date/update timestamp.
- Any write method is absent or explicitly blocked.

---

# Phase 03 — Canonical Database Schema and Provenance

## Goal

Create the database model that separates source facts, provenance, correlation, derived values, and analytics.

## Scope

- ServiceNow mirror schema.
- Sync metadata.
- WhatsApp canonical messages and import occurrences.
- Cross-source correlation records.
- Organization model foundation.
- State transition history foundation.
- AI classification metadata foundation.

## Important rules

- ServiceNow table and field names stay internal-name accurate.
- `sys_id` is the stable source identity.
- Duplicates are prevented by database constraints.
- WhatsApp canonical message identity is separate from import occurrence.
- One human = one person record; roles are relationships.
- ServiceNow and WhatsApp provenance remain traceable.

## Acceptance criteria

- Migrations create all foundation tables.
- Duplicate constraints are database-enforced.
- Tests prove repeated imports do not create duplicate logical records.

---

# Phase 04 — One-Time ServiceNow Historical Import

## Goal

Implement the manual, one-time, previous-one-year ServiceNow import.

## Scope

- Manual command.
- One-year filter.
- Pagination.
- Upsert by `sys_id`.
- Import audit record.
- Safe retry/idempotency.
- Transaction boundaries.
- Error reporting.

## Guardrails

- Never auto-run on application startup.
- Never modify ServiceNow.
- Never advance an import success marker after partial failure.
- Require explicit confirmation in non-test environments.

## Acceptance criteria

- All configured source tables import.
- Re-running does not duplicate records.
- Failed imports are visible and recoverable.

---

# Phase 05 — Incremental 30-Minute ServiceNow Synchronization

## Goal

Keep PostgreSQL synchronized with ServiceNow.

## Scope

- `SyncOrchestrator`.
- Per-table watermarks.
- Every-30-minute schedule.
- Insert new records.
- Update changed records.
- Sync run audit.
- Retry behavior.
- Locking so two runs cannot overlap.
- Derived-field trigger hooks.

## Correctness rule

Do not use only `now - 30 minutes`.

Persist the last successful watermark and query from that point.

## Acceptance criteria

- No missed records after a temporary outage.
- No duplicates.
- A failed table does not silently advance its watermark.
- Sync can also be executed manually for debugging.

---

# Phase 06 — Change State History and Actual Timing Metrics

## Goal

Implement reliable actual start/end tracking and derived activity metrics.

## Scope

- Detect state transitions.
- Store local state history.
- Populate:
  - `date_start_actual_db`
  - `date_end_actual_db`
  - `duration_actual_db`
  - `unused_percent_actual_db`
  - `exceeded_percent_actual_db`
  - `duration_delay_db`

## Special cases

- Implement/in-progress transition.
- Closed transition.
- Reopened activity.
- Null planned times.
- Zero duration.
- Early completion.
- Late completion.
- Delayed end.

## Acceptance criteria

All formulas are covered by tests and use native datetime/interval values instead of formatted strings.

---

# Phase 07 — AI Change-Type Classification

## Goal

Classify change activities into the configured operational types.

## Allowed values

- Maintenance
- Upgrade
- Backup and Restore
- Migration
- Decommissioning
- Certificate Renewal
- Incident Remediation

## Scope

- Deterministic pre-rules where obvious.
- Local LLM classifier for ambiguous text.
- Confidence.
- Explanation/evidence.
- Model/version metadata.
- Reclassification command.
- Low-confidence review state.

## Acceptance criteria

- Original ServiceNow fields remain untouched.
- Classification can be reproduced.
- Low-confidence output is distinguishable from verified classifications.

## Phase 07 Amendment — LiteLLM Classification Backend

**Execution note:** completed after the Phase 01 AI Gateway Amendment and before Phase 10. This amendment is FINAL.

### Goal

Adapt the existing Phase 07 classifier to the shared LiteLLM-compatible gateway without changing classification semantics, taxonomy, provenance, confidence rules, or ServiceNow isolation.

### Scope

- Replace the runtime assumption "model must be local/private on the same environment" with "model must be reachable through an approved deployment-profile AI gateway".
- Reuse the shared LLM gateway configuration from the Phase 01 amendment.
- Development may use the external development LiteLLM gateway only with synthetic/test data. *(Superseded by Phase 15.1: `AI_ALLOW_EXTERNAL_DEV` is the whole of the opt-in. `AI_DATA_POLICY` and `AI_DEVELOPMENT_DATA_IS_SYNTHETIC` are declarations about a deployment's records and are consulted by no runtime path.)*
- Company profile uses the internal company LiteLLM gateway.
- Keep classifier failures isolated from ServiceNow synchronization.
- Preserve structured output validation, prompt-injection boundaries, model/prompt/input fingerprints, and reclassification policy.
- Do not introduce embeddings or RAG here.

### Planned company role

The intended classifier model is `qwen3.6-27B-FP8`, subject to actual LiteLLM model-alias validation during Phase 25. Do not hard-code the alias into business logic.

---

# Phase 08 — WhatsApp Export Ingestion and Duplicate Protection

## Goal

Import the newest WhatsApp export safely without logical duplicates.

## Scope

- `input-export/` discovery.
- Latest-valid-export selection.
- Parser.
- Canonical message fingerprint. *(Superseded by Phase 17.1: identity is
  `source_key = (epoch_seconds << 20) | ordinal_within_second`, and migration
  `0027` removed the `fingerprint` and `fingerprint_version` columns with the
  scheme. `fingerprint_version` survives only as a label inside
  `source_imports.source_identifier`.)*
- Import occurrence records. *(Superseded by Phase 17.1: an import writes
  occurrences only for the messages it introduced, so no single import holds the
  whole conversation and the projection is the canonical stream up to
  `published_source_key` rather than one import's snapshot.)*
- Sender/timestamp/message normalization.
- Import audit.
- Safe cleanup/archive behavior.

## Important behavior

Do not delete old export files before the newest export is successfully parsed and committed.

## Acceptance criteria

- Same export twice does not duplicate canonical messages.
- Overlapping exports do not duplicate canonical messages.
- Provenance shows which imports contained each message.

---

# Phase 09 — WhatsApp Conversation Grouping and ServiceNow Correlation

## Goal

Understand multi-message operational conversations and connect them to authoritative ServiceNow records.

## Scope

- Deterministic occurrence-based conversation/session grouping.
- Exact ServiceNow record-number candidate extraction and local resolution.
- Exact `sys_id` extraction, including copied ServiceNow URL text, with local resolution only.
- One selected successful current-version WhatsApp import as the projection scope.
- Unambiguous single-record conversation-context propagation.
- Multi-record conversation ambiguity suppression.
- Repeated-canonical occurrence guard.
- Versioned correlation evidence and rebuild ownership.
- No fuzzy/semantic/AI matching in this phase.

## Key rule

Do not create two operational events merely because both WhatsApp and ServiceNow mention the same event.

## Acceptance criteria

- Correlation links are explainable.
- WhatsApp context can enrich a ServiceNow event.
- Analytics can avoid double-counting.

---

# Phase 10 — Incremental Search Index and RAG Foundation

**Status:** FINAL. The final independent product-correctness acceptance review
returned READY FOR PHASE 11 (Phase 10 scorecard 33/33, no blockers remaining).

The delivered scope below is unchanged. Four of the five Phase 01–10 audit
findings landed here and are recorded in
[`phases/10/PHASE_10_CORRECTIONS.md`](phases/10/PHASE_10_CORRECTIONS.md):
retrieval now linearizes with activation in a single statement, generation
activation is serialized against authoritative Phase 05 and Phase 09 commits
through a shared source-publication barrier, every write primitive verifies
generation writability in SQL under a capability rather than a caller flag, and
the refresh and reconciliation CLIs no longer report success while records
remain unindexed.

Delivered: `search_index_generations`, `search_documents` and `search_chunks`
(migration `0011_search_index`); deterministic per-source document builders and
a versioned SHA-256 document hash; the `EmbeddingBackend` contract with a
deterministic local test backend and full response validation; generation
lifecycle with a frozen source boundary, a completeness proof and atomic
activation and rollback; bidirectional reconciliation; exact-scan top-k
retrieval scoped to the active generation; three CLIs and a post-commit sync
hook that cannot fail a sync.

The company embedding backend (`Multilingual-e5-Large-Instruct` over HTTP) is
deliberately not implemented here — it arrives in Phase 25, against a service
that exists. See `docs/operations/SEARCH_INDEX.md`.

## Goal

Make operational records searchable, and keep the index correct against a
database that never stops changing - while leaving the embedding
implementation replaceable between development and the company environment.

The framing that matters: **the model is never retrained.** What is refreshed
is the index. See `PROJECT_SPEC.md` §2.6 and §7.4 for the contract this phase
implements.

## Scope

**Foundation**

- pgvector.
- `EmbeddingBackend` abstraction, independent of the LLM gateway.
- Development/test backend using synthetic/non-company data where an external
  service is involved.
- Company target backend: local `Multilingual-e5-Large-Instruct`.
- Searchable-document builder, defining per table exactly which fields
  contribute.
- Record chunking.
- Metadata filters.
- Retrieval API returning internal source references.

**Indexing the four ServiceNow tables**

- `change_request`, `incident`, `problem`, `sc_req_item`.
- Initial index build.
- Incremental refresh after each synchronisation cycle.

**Freshness**

- Per-record source/index provenance: source table, record identity, source
  `sys_updated_on`, document hash, embedding model, model/service version,
  dimension, index/document semantic version, `indexed_at`, status.
- Document hashing, so an embedding call happens only when the searchable text
  actually changed.
- Embedding/index versioning; retrieval reads within one compatible space and
  never mixes two.
- Retry and failure state.
- **Bidirectional reconciliation**: build representations that are missing,
  and tombstone/remove representations whose source is no longer current -
  deleted records, deselected WhatsApp projections, superseded documents,
  hash-mismatched leftovers.
- **Idempotent chunk identity and transactional publication**, so replacing a
  multi-chunk document is atomic and a retry converges rather than
  duplicating.
- **Index generations** with an explicit lifecycle (`building`, `complete`,
  `active`, `superseded`, `failed`), retrieval bound to exactly one active
  generation, activation only after completeness is proven, and the previous
  generation retained for rollback.
- Controlled full rebuild / re-embed path built on that lifecycle.

**WhatsApp**

- Searchable representation built on the accepted Phase 09 projection - the
  selected current-version import - not on every historical import and
  duplicate occurrence. Provenance, import/version boundaries, duplicate
  protection, occurrence-aware grouping and correlation ownership all survive.

## Correctness rules

- **Absence of compatible index state is what "not indexed" means.** Not a
  global `last_indexed_at` watermark, which catches new records and silently
  loses records missed by a failed run, imported late, or needing rebuild
  after a version change.
- **Indexing failure never rolls back a synchronisation.** The database stays
  authoritative; index work is marked pending or failed and retried.
- **Partial synchronisation is respected.** A cycle where `incident` failed
  while the others succeeded must not leave `incident` marked current.
- **No incompatible vector mixing**, ever, in any retrieval path.
- **An incomplete generation is never active**, and completeness is proven
  against an immutable source boundary rather than a moving one. Per-record
  compatibility stops two spaces being compared; it does not stop a rebuild
  being half-finished, and a half-finished active generation loses records
  silently rather than raising.
- **Eligibility loss is detected by inventory, not by updates.** ServiceNow
  does not hard-delete and the sync only sees `sys_updated_on > watermark`, so
  a record that stops qualifying for the index emits no signal at all.
- **No orphaned representation stays retrievable.** An index that only grows
  is an archive, not a refreshed index.
- **The embedding dimension is discovered, never hard-coded.**

## Acceptance criteria

- Search architecture depends on no single embedding vendor or transport.
- Company profile works without public internet.
- Updated records replace their old index content; obsolete representations
  are not retrievable as current.
- Results carry source identity and timestamps.
- Tests cover new, updated, unchanged, missed, failed and rebuilt records -
  see the Phase 24 freshness scenarios.

---

# Phase 11 — Hebrew AI Assistant through the Approved LLM Gateway

**Status:** FINAL. Final independent Codex acceptance returned **READY FOR PHASE 12**; `CV-11-001` through `CV-11-010` are resolved.

Implementation package:

- [`phases/11/PHASE_11_PROMPT.md`](phases/11/PHASE_11_PROMPT.md)
- [`phases/11/PHASE_11_IMPLEMENTATION.md`](phases/11/PHASE_11_IMPLEMENTATION.md)

Delivered implementation includes:

- Hebrew RTL AI/Home chat experience;
- typed `structured`, `semantic`, `hybrid` and `clarification` routing;
- authoritative PostgreSQL structured counts/averages/groupings;
- Phase 10 semantic retrieval with database-native eligibility filtering before vector ranking/limit;
- deterministic exact CHG/INC/PRB/RITM handling with no global fallback for unresolved exact identifiers;
- typed conversation context that carries intent constraints while current DB/index facts remain authoritative;
- application-owned evidence/citation validation;
- explicit answer states for no evidence, record-not-found, retrieval/model unavailability, partial answers and invalid model output;
- deterministic rendering of structured facts when optional LLM phrasing is unavailable;
- per-turn IANA timezone support;
- local conversation/message/source persistence through migration `0012_ai_conversations`;
- AI/Home frontend tests and backend/PostgreSQL regressions.

Phase 11 deliberately does not implement the shared application shell, global dashboard time filter, dashboard analytics, Big Project, DCI or Cloud Teams. Those remain later-phase work.

### Final correction history

Independent product-correctness review produced `CV-11-001` through `CV-11-010`. The accepted corrections covered planner metric/dimension semantics, HYBRID population equality, unresolved exact identifiers, typed multi-turn context, malformed model output, retrieval-unavailable state, timezone handling, documentation, structured graceful degradation when the gateway is unavailable, and the distinction between `unused_percent_actual_db` and utilization percentage. All are **RESOLVED**.

- Implementation commit: `6791379`
- Closure commit: `63578cd`

---

# Phase 12 — Shared Web Layout, Navigation, and Time Filter

**Status:** FINAL. The final independent product-correctness acceptance review
returned READY FOR PHASE 13, with `CV-12-001` through `CV-12-004` resolved and
no blocking correctness findings remaining.

The delivered scope below is unchanged. Phase 12 was accepted after one
independent review round; what it found is recorded at the end of this phase.

Implementation package:

- [`phases/12/PHASE_12_PROMPT.md`](phases/12/PHASE_12_PROMPT.md)
- [`phases/12/PHASE_12_IMPLEMENTATION.md`](phases/12/PHASE_12_IMPLEMENTATION.md)

## Goal

Create the common CloudVision web shell around the already-FINAL AI/Home page, add consistent Hebrew navigation, and establish one timezone-correct shared dashboard time-range contract for the later product pages.

## Scope

### Shared application shell

- Hebrew RTL header/navigation around routed page content.
- Preserve Phase 11 AI/Home behavior instead of rewriting it.
- Reusable page frame/toolbar composition for future pages.
- Responsive desktop-first navigation with keyboard-usable controls.
- Truthful placeholders for future routes only where needed; no future feature data or fake metrics.

### Navigation

- AI / Home.
- Cloud Statistics, with destinations for Change Activity, Ticket/Incident, Request and Problem dashboards.
- Big Project.
- Activity Coordination.
- DCI.
- Cloud Teams.

Actual product labels are Hebrew. Current/active route state must be clear.

### Shared dashboard time filter

Required options:

- Custom.
- Today.
- Yesterday.
- Last week.
- Last month.
- Last 2 months.
- Last 3 months.
- Last 6 months.
- Last year.

Normalized API/query representation:

```json
{
  "from": "ISO-8601 timestamp",
  "to": "ISO-8601 timestamp",
  "timezone": "IANA application timezone"
}
```

All later dashboard queries use half-open semantics:

```text
from <= timestamp < to
```

Preset boundaries are calculated in the configured application timezone, not the browser timezone. Custom UI dates are inclusive to the user but normalize to an exclusive next-day upper boundary. DST behavior must not assume 24-hour days.

## Correctness rules

- **Phase 11 stays intact.** Shell wrapping must not alter assistant routing, conversation, source, status or per-turn timezone behavior.
- **Dashboard time state is not assistant context.** Do not silently inject the shared filter into AI/Home questions.
- **One time contract.** Future dashboards must not invent page-specific `from/to` semantics.
- **Application timezone is authoritative.** The frontend must learn it from an application-owned safe runtime source, not from browser locale assumptions.
- **No secrets in UI config.** If Phase 12 adds a runtime UI-config endpoint, it is strictly allow-listed and must never expose the full backend settings object.
- **No Phase 13+ implementation.** Navigation/placeholders are allowed; analytics, calendars, DCI data and organization editing are not.
- **No migration expected.** Shared shell/time-range behavior is application code unless actual repository evidence proves otherwise.

## Acceptance criteria

- Existing AI/Home runs inside one shared RTL shell with its Phase 11 regressions green.
- Required navigation and Cloud Statistics submenu are consistent, responsive and keyboard-usable.
- Future pages are represented truthfully without fake implementation.
- One reusable shared time-range component/domain model exists.
- Every required preset has deterministic, fixed-clock tests.
- Week semantics are Sunday through Saturday; `Last week` is the previous completed week.
- `Last month` is the previous completed calendar month.
- API/query bounds are consistently `>= from` and `< to`.
- Custom end-date handling is inclusive in the UI and exclusive at the API boundary.
- DST, month/year rollover and application-vs-browser-timezone differences are tested.
- Future backend dashboard endpoints can reuse one validated `{from,to,timezone}` contract.
- Any UI runtime configuration exposes only safe allow-listed fields.
- No dashboard analytics or Phase 13+ source calls are implemented.
- Relevant backend/frontend tests, lint/typecheck/format/build and `git diff --check` pass.
- Phase 12 remains not FINAL until independent product-correctness review accepts it.
  **Satisfied:** independent acceptance returned READY FOR PHASE 13.


## Delivered implementation

Written from the code rather than from the plan.

**One shell, one navigation source.** `AppShell` is a React Router layout route
holding the RTL header, the navigation and an opt-in toolbar slot; routed pages
render into its outlet. `navigation/routes.ts` is the single source of route
metadata - path, Hebrew label, `implemented`, owning `phase`, `usesTimeFilter` -
and both the router and the header are built from it, so the two cannot
disagree about what exists.

The shell contributes chrome only and deliberately does **not** render a
`<main>`: every page already provides its own landmark, AI/Home since Phase 11,
and nesting one inside another is invalid. The shell's `<header>` is labelled,
because the accepted Phase 11 page renders its own header inside its main and
some accessibility mappings still treat that as a second banner.

**Future destinations are links to a truthful placeholder.** `ComingSoonPage`
names the feature and the phase that will build it. It fetches nothing, renders
no chart and shows no number: a placeholder with plausible demo metrics looks
finished, and someone eventually decides from a figure that was never real. The
navigation marks planned destinations rather than presenting six built areas.

**Root resolves to AI/Home.** It is the first navigation item and the page a
person opening CloudVision wants. The Phase 01 infrastructure view stays
reachable at `/system`, outside the product navigation - it reports on the
deployment, not on the cloud estate. Unknown paths render the not-found page
inside the shell, so the navigation is there to leave by.

**Time ranges are computed in the configured zone, never the browser's.**
`features/time-range/zonedTime.ts` does the calendar arithmetic against a named
IANA zone using `Intl`, which is part of the JavaScript engine - no timezone
database is fetched and no date library was added, which matters for the
closed-network target. `presets.ts` is pure functions over an explicit clock,
so every boundary is testable at a fixed instant.

A local day is never assumed to be 24 hours. The tests assert 23- and 25-hour
days across both Israeli transitions, and a week containing one at 167 hours.

**The frontend learns the zone from the application.** `GET /api/ui-config`
returns one allow-listed field, `timezone` - which is exactly what the
frontend reads. It is an allow-list rather than a filtered dump: `Settings`
carries the database DSN, the ServiceNow password, the Grafana token and the
AI gateway key, and a response built by excluding known-bad names would
publish whichever credential is added next. It opens no database session, so
the shell still knows what "today" means while the database is degraded.

`APP_TIMEZONE` is validated against the platform's IANA database when
`Settings` is constructed, so an unusable zone cannot reach a running
application. The frontend validates the response anyway - an unrecognised
zone reaching `Intl` throws, and that would take the shell down over a
configuration typo. If the value is unusable or the request fails, the
product fallback is used and the browser's zone never is.

Custom dates are reconciled when the authoritative zone arrives. The shell
renders before `/api/ui-config` answers, so the first defaults come from the
fallback; presets recompute on their own, but those dates are state and do
not. Untouched defaults follow the authoritative zone, and a date the user
edited is left exactly as they typed it - tracked with an explicit flag
rather than by comparing against whatever a default would have been, which
would overwrite a deliberate choice whenever it happened to match today.

**One backend contract for every future dashboard.** `app/schemas/time_range.py`
provides `TimeRange` and a `TimeRangeDep` dependency validating that both
bounds are timezone-aware, that `from < to` strictly, and that the zone is real.
`TimeRange.applies_to(column)` builds the `>= from` / `< to` predicates, so the
half-open bracket lives in one place instead of at each dashboard's call site.
No migration: it is a query contract, not stored state.

**Phase 11 is untouched.** No file under `app/services/assistant/` or
`features/ai/` changed. The dashboard filter is not mounted on AI/Home, is not
injected into assistant requests, and is not conversation state; the assistant
keeps its own per-turn timezone contract. Activity Coordination is likewise
excluded, since Phase 18 owns its week navigation.

### Preset semantics as implemented

| Preset | Window |
|---|---|
| Today | start of the current local day → start of the next |
| Yesterday | start of the previous local day → start of the current |
| Last week | previous completed Sunday→Saturday; previous Sunday start → current Sunday start |
| Last month | previous completed calendar month |
| Last 2/3/6 months | start of the local day N calendar months before today → start of tomorrow |
| Last year | start of the corresponding local day one year before today → start of tomorrow |
| Custom | start of the first selected day → start of the day *after* the last |

Month arithmetic clamps rather than overflows: 31 March minus one month is
28 February, not 3 March. `Last month` is the previous completed month and not
a rolling 30 days; the 2/3/6-month and year windows are rolling and do run up
to today, because that is what those words mean.

### Phase 12 independent acceptance

The final independent product-correctness review returned **READY FOR PHASE 13**.
`CV-12-001` through `CV-12-004` are verified resolved, Phase 11's accepted
AI/Home behaviour is preserved, and no blocking Phase 12 correctness findings
remain.

- Implementation commit: `a7236a8` (`Complete Phase 12 shared application foundation`)
- Closure commit: `33312d7` (`Mark Phase 12 final`)

### Phase 12 independent review, round one

The first independent review accepted the architecture and returned four
findings, all corrected.

| Finding | What was wrong |
|---|---|
| CV-12-001 | Custom-date defaults were initialised under the temporary fallback timezone and never reconciled, so an untouched custom range stayed anchored to a day the application was not on once `/api/ui-config` resolved to a zone on a different local date. |
| CV-12-002 | `APP_TIMEZONE` was an unvalidated string. A typo reached the browser and threw a `RangeError` in `Intl`, taking the shared shell down - a broken web application caused by an environment variable several layers away. |
| CV-12-003 | `PHASE_12_IMPLEMENTATION.md` still claimed the phase was planned and not started. |
| CV-12-004 | `/api/ui-config` exposed and documented an `environment` field the frontend never rendered. |

Fixing CV-12-002 also exposed that the frontend would pass an unvalidated
timezone straight into `Intl`; it now validates at the parsing boundary and
falls back explicitly, and there are direct tests for a failed and a malformed
UI-config response.

### Known limitations and deferred work

- No dashboard analytics exist. Every Cloud Statistics destination, Big
  Project, Activity Coordination, DCI and Cloud Teams is a placeholder owned by
  Phases 13-21.
- The navigation collapses to a horizontally scrolling strip on narrow screens
  rather than a hamburger drawer. It stays usable and the page itself never
  scrolls sideways; a drawer is a Phase 13+ refinement if one is wanted.
- `TimeRangeDep` has no production consumer yet - the first real dashboard is
  Phase 13. It is proved against a test-only endpoint rather than by shipping
  an analytics route early.
- The time filter's state is per shell mount. It is not reflected in the URL,
  so a filtered dashboard view is not yet shareable as a link; that becomes
  worth doing when there is a dashboard to share.

---

# Phase 13 — Change Activity Statistics Dashboard

**Status:** FINAL.

Implementation commit `96fccd5` (`Complete Phase 13 change activity dashboard`).

Accepted after four independent review rounds. The trail is kept because each
finding was real, and the record of what was wrong is more useful than a
clean-looking history:

1. The first review accepted the analytics architecture and raised ten
   findings, `CV-13-001` through `CV-13-010`, all corrected in one pass.
2. The second verified `CV-13-001`..`CV-13-008` and `CV-13-010`, and left
   `CV-13-009` — contradictory lifecycle and mapping documentation.
3. A focused pass resolved `CV-13-009` and raised `CV-13-011`: a test file
   destroyed by a tooling mistake had been rebuilt with guards weak enough to
   permit real regressions. They were rewritten to bind to compiled SQL rather
   than to source tokens.
4. `CV-13-012` completed the Phase 10/11 owned-table guard, which had covered
   three of the six tables. The set is now derived from the model classes.

All twelve are resolved.

Implementation package:

- [`phases/13/PHASE_13_PROMPT.md`](phases/13/PHASE_13_PROMPT.md)
- [`phases/13/PHASE_13_IMPLEMENTATION.md`](phases/13/PHASE_13_IMPLEMENTATION.md)

## Endpoints

Six read-only endpoints, all taking the Phase 12 `{from,to,timezone}` contract
through the shared `TimeRangeDep`, all aggregating in PostgreSQL:

| Endpoint | Axis | Answers |
|---|---|---|
| `GET /api/analytics/changes/summary` | both | headline counts and averages across all teams |
| `GET /api/analytics/changes/by-team` | `db_actual_end_date` | execution-quality averages per team |
| `GET /api/analytics/changes/by-type` | `start_date` | scheduled counts per change type |
| `GET /api/analytics/changes/volume` | `start_date` | scheduled volume per team |
| `GET /api/analytics/changes/trend` | `start_date` | change-type mix over time |
| `GET /api/analytics/changes/longest-delayed` | `db_actual_end_date` | the delayed records behind the averages |

> The axis column named `date_end_actual_db` until the ChangeForge rename; the
> column is `db_actual_end_date` and always was the same column. The endpoints
> themselves are unchanged.

`by-team` and `volume` are both "per team" and are deliberately not merged.
They describe different populations on different axes: `by-team` reports how
executions that *finished* in the range went, `volume` reports how much work
was *scheduled* to start in it. Most of the corpus has no observed execution
history, so folding volume into `by-team` would silently discard it - and the
merged endpoint would have to pick one axis, which is exactly the confusion the
two-axis rule exists to prevent.

`summary` reports both populations as separately labelled counts rather than
one total, for the same reason.

## Goal

Build analytics for operational change activities, as the first real Cloud
Statistics page inside the Phase 12 shell. Every number is computed in
PostgreSQL from Phase 06 derived columns and the Phase 07 accepted
classification; the browser receives aggregates, never rows to add up.

## Required metrics

- Average unused percentage by team.
- Average exceeded percentage by team.
- Average delay duration by team.
- Count by change type.

## Additional analytics

Planning accepted: planned vs actual duration, on-time completion rate,
activity volume by team, change-type trend, longest delayed activities.

Planning **deferred**, with reasons recorded in the implementation contract:

- **Top changed services.** `business_service` is a raw ServiceNow sys_id and
  CloudVision holds no local catalogue for it - the same limitation Phase 11
  documented when it made service terms a clarification. A chart of 32-character
  identities answers nothing, and inventing names is worse.
- **Reopened activity rate.** Detectable from `change_state_history`, but the
  denominator is not yet truthful: history exists only for transitions
  CloudVision observed, and the historical import produces none. The figure
  would read as a rate over all changes while being a rate over the watched
  subset.

## Settled semantics

Planning resolved the ambiguities that would otherwise have been decided
silently during implementation:

- **Two time axes.** Execution-quality metrics (unused %, exceeded %, delay,
  on-time, planned vs actual) are filtered on `date_end_actual_db`, because
  those values do not exist until a change closes. Volume and mix metrics
  (count by type, volume by team, trend) are filtered on planned `start_date`,
  because most of the corpus has no observed history and would otherwise
  vanish. Each panel states its axis.
- **Point membership, not overlap.** An activity spanning the selected range
  but starting before it does not appear. Overlap semantics belong to the
  Phase 18 calendar.
- **A missing metric is not zero.** NULL is excluded from an average and never
  coerced; an empty group returns `null`; every average reports qualifying and
  contributing counts.
- **No range-scoped count of records "excluded for a missing axis".** A record
  whose axis timestamp is NULL has no position on that axis, so no window
  includes or excludes it; a corpus-wide count of such rows presented beside
  range-scoped metrics asserted otherwise, and never changed when the range
  changed. Per-metric `qualifying`/`contributing` counts remain, because those
  describe the selected population and do move with it. *(CV-13-002)*
- **Team grouping is by `assignment_group` identity**, never display-name text.
  Names are resolved after aggregation, because `teams.servicenow_group_sys_id`
  has no unique constraint and a naive join would inflate every number.
  *(Superseded for Change by the `u_state`/`u_type` amendment below:
  `assignment_group` now holds the display name and is grouped on as stored,
  with no `teams` lookup. Still current for Incident, Problem and Request
  Item.)*
- **A contested team mapping is reported, not resolved by tie-break.**
  *(Change no longer reaches this resolver at all; it applies to the three
  mirrors that still store reference identities.)* Each
  group carries a four-state `mapping_status`. `mapped` means the group
  resolves to one unambiguous display name - from a single active team, or from
  several active teams that all carry the same name; it does **not** claim a
  unique `teams` row was identified, which the schema cannot guarantee.
  `unmapped` means no active team claims the group; `ambiguous` means two or
  more active teams claim it under **differing** names, and no name is shown;
  `none` means ServiceNow never assigned the work. No lowest-`teams.id` or
  other canonical-row selection occurs: it would be deterministic but unfounded,
  and a wrong team name is invisible to the reader in a way an admitted
  ambiguity is not. *(CV-13-001)*
- **Scheduled volume and mix include cancelled activities**, and the page says
  so. A change that was booked and then called off was still planned, so it
  belongs in a question about planning - but nobody would infer that from a bar
  chart, so the affected panels carry the disclosure
  "הנתונים כוללים פעילויות מתוכננות שבוטלו." *(CV-13-003)*
- **Change type comes from `change_request.change_type_db`**, which only an
  accepted Phase 07 classification sets; NULL is an explicit unclassified
  bucket, and rendering triggers no classification work. *(The column is
  `db_change_type` under ChangeForge; the rule is unchanged.)*
- **Trend buckets are application-local and Sunday-aligned.** PostgreSQL's
  `date_trunc('week')` starts on Monday, which would silently disagree by one
  day with the Phase 12 `Last week` preset that produced the range.

## Presentation contract

- **A failed request never renders as an empty result.** The summary cards and
  every panel distinguish pending, loaded-and-empty, and failed-with-retry.
  Em dashes for a failure would be indistinguishable from a successful query
  over a quiet period. *(CV-13-004)*
- **Every chart carries its exact numbers.** Each chart family is accompanied
  by a real `<table>` behind a "הצג נתונים" disclosure, holding labels, exact
  values, units and the counts that qualify an average. An SVG is a picture of
  the data, unreadable to a screen reader and approximate to everyone else.
  *(CV-13-005)*
- **An entirely quiet trend shows an empty state, not an empty chart frame.**
  Emptiness is decided by whether any series exists, not by whether buckets
  were emitted - the backend always emits zero-filled buckets, and that
  zero-fill is preserved so a quiet week inside a busy month stays a visible
  zero. *(CV-13-006)*
- **A malformed response fails its own panel.** Responses are shape-checked at
  the API boundary before they are cached, because a shape error discovered
  during render throws inside React and unmounts the whole page. Invalid values
  are rejected, never repaired into zeroes. *(CV-13-008)*

## Performance

No migration. The one unindexed filter column, `date_end_actual_db`, was
measured rather than argued about: at a deliberately pessimistic 500,000-row
corpus the candidate index saves roughly 12 ms on a ~190 ms page, against a
write cost on every ServiceNow upsert forever. Reproduce with
`scripts/benchmark_change_analytics.py --rows 500000 --compare-index`.
*(CV-13-010)*

## Acceptance criteria

All charts respond to the shared time filter and are calculated server-side from authoritative database values.

---

# Phase 14 — Incident / Ticket Dashboard

**Status:** FINAL.

Implementation commit `514a97c` (`Complete Phase 14 incident dashboard`).

Accepted after three independent review rounds. As with Phase 13 the trail is
kept, because each finding was real:

1. The first implementation review raised six findings, `CV-14-001` through
   `CV-14-006`, all corrected in one pass.
2. The re-review confirmed five and left `CV-14-003` partially resolved — the
   trend validator never checked a series total against the points it claimed
   to summarise — and raised `CV-14-007`: the S2 ordering test read the first
   `ORDER BY` in the compiled SQL, which belongs to the bounded CTE, so
   deleting the outer one would have gone unnoticed.
3. A final micro-correction closed both. The two orderings are now protected
   independently, and a trend whose totals disagree with its points fails its
   own panel instead of rendering as a quiet range.

All seven are resolved, and no BLOCKER, P1 or P2 findings remain.

Implementation package:

- [`phases/14/PHASE_14_PROMPT.md`](phases/14/PHASE_14_PROMPT.md)
- [`phases/14/PHASE_14_IMPLEMENTATION.md`](phases/14/PHASE_14_IMPLEMENTATION.md)

## What the data supports

Planning inspected the `incident` mirror, the Phase 02 discovery record and the
live table before choosing any metric. Three findings shaped the phase:

- **No incident state history exists.** `change_state_history` has no incident
  equivalent, so the state of the backlog at a past instant cannot be
  reconstructed. Backlog-over-time, reopen rate and historical age distribution
  are deferred rather than approximated.
- **`opened_at` and `resolved_at` are real business timestamps**, mirrored and
  internally consistent (no resolved-before-opened rows, no resolved-but-active
  rows). They give two honest range axes. `sys_updated_on` is the sync watermark
  and is never used as a business event.
- **Reference fields have no local catalogue.** `business_service` is not
  populated at all; `company` and `caller_id` are raw ServiceNow sysids. Those
  dimensions are deferred rather than rendered as identifiers pretending to be
  names.

## Settled semantics

- **Two range axes and one snapshot.** Arrival is filtered on `opened_at`,
  completion on `resolved_at`, and "what is open now" is a current-state
  snapshot whose endpoints accept no time parameters — so it cannot be served
  under a date filter by accident.
- **State labels come from verified discovery choices** (New, In Progress, On
  Hold, Resolved, Closed, Canceled) as a code constant beside the existing
  `CHANGE_STATE_LABELS`. An unrecognised state survives as its raw number.
- **Open/closed is decided by `active`**, the field the sync contract documents
  as "whether the record is open", not by a hardcoded state list.
- **Priority is displayed as the stored number.** Discovery captured no choice
  metadata for it, so no severity names are asserted.
- **Team grouping reuses the Phase 13 contract**: aggregate by
  `assignment_group` first, four-state `mapping_status`, and no canonical-row
  tie-break.

## Goal

Answer operational incident questions from mirrored ServiceNow facts, computed
in PostgreSQL.

## Required metrics — the binding set

Range-scoped, each stating its axis:

- **R1** Incidents opened — `opened_at`.
- **R2** Incidents resolved — `resolved_at`, as currently mirrored.
- **R3** Average resolution duration — `resolved_at - opened_at`, over the
  `resolved_at` population.
- **R4** Opened by team — `opened_at`, grouped by `assignment_group`.
- **R5** Opened by priority — `opened_at`, grouped by the raw `priority` integer.
- **R6** Opened versus resolved trend — two series, each on its own axis.

Current-state snapshot, not filtered by the time range:

- **S1** Currently open by state — `active IS TRUE`.
- **S2** Oldest currently open — bounded list.

Optional, and optional until explicitly promoted: currently open by team, and
currently open by priority.

## Scope

Deterministic analytics only. No AI, no classification, no retrieval, no
WhatsApp correlation. ServiceNow stays read-only.

## Acceptance criteria

Every number is computed by PostgreSQL from a stated source column, with a
stated population, axis, null rule and unit. No metric is presented that the
mirrored data cannot support.

## Superseded earlier concept

An earlier draft of this phase asked for average first meaningful response time
by team, slowest-response teams, suspected incorrect urgent priority, customers
with the highest incorrect-urgent rate, an AI-derived priority assessment stored
alongside the original, and ServiceNow/WhatsApp evidence correlation.

**That concept is historical and non-binding.** It is recorded here because the
questions are good ones and worth returning to, not because Phase 14 implements
them. It was superseded when planning checked the mirror against what those
metrics require:

- **Response time** needs a first-response timestamp. None is stored. The
  `comments` and `work_notes` columns are `journal_input` fields carrying only
  the most recent entry; the full journal is out of scope from Phase 02.
- **Incorrect-urgent detection** is a classification judgement, not a stored
  fact, and Phase 14 is deterministic by contract.
- **Customer-level rates** need a customer identity that can be displayed.
  `company` is a raw ServiceNow sysid and CloudVision holds no catalogue for it.
- **AI-derived priority assessment** belongs to whatever phase owns incident AI
  analysis. It is not Phase 14.

The binding Phase 14 scope is the R1–R6 and S1–S2 set above, and nothing else.

---

# Phase 15 — Request Dashboard

**Status:** FINAL.

Accepted after three independent reviews, and the trail is kept because each
found something real:

1. The **planning** review raised `CV-15-PLAN-001` through `CV-15-PLAN-008` -
   contradictory metric and route counts, a filename rule that had gone false,
   an underspecified display contract, grouped totals stated as an inequality
   where the partition is exhaustive, two missing semantic mutations,
   underspecified index candidates, PostgreSQL `INTEGER` described as
   unbounded, and a misreading of `sys_created_on`. All resolved; committed as
   `eeb938c` (`Plan Phase 15 request dashboard`).
2. The **implementation** review raised `CV-15-001` through `CV-15-004` - the
   frontend accepted any label string rather than the deterministic function of
   the raw value, lifecycle documentation had gone stale, the benchmark reused
   one baseline across all three candidates and defaulted to a single run, and
   the S2 future-timestamp validator had no regression test. All resolved;
   committed as `5b40bed` (`Complete Phase 15 request dashboard`).
3. **Closure** verification raised `CV-15-CLOSE-001` and `CV-15-CLOSE-002` -
   the PostgreSQL suites skipped because `TEST_DATABASE_URL` was blank in the
   verifying shell, and the lifecycle documentation had not caught up with the
   implementation commit. Both resolved; committed as `6cdb1e6` (`Align Phase
   15 pre-closure lifecycle`). Re-verification then executed the database
   suites with **zero** missing-database skips.

Closure verification passed and no BLOCKER, P1 or P2 finding remains.

**No Phase 15 migration was required.** Three index candidates were measured as
independent experiments - a fresh repeated baseline before each, five runs per
side, medians and plans recorded - and at 500,000 rows none showed material
reproducible benefit on its intended workload. `alembic/` is untouched by this
phase.

Phase 15 closure commit: `Mark Phase 15 final`.

Planning package:

- [`phases/15/PHASE_15_PROMPT.implementation.md`](phases/15/PHASE_15_PROMPT.implementation.md)
- [`phases/15/PHASE_15_PROMPT.prompt.md`](phases/15/PHASE_15_PROMPT.prompt.md)

## Original goal

Analyze customer resource requests and urgent-priority misuse:

- Suspected urgent requests that should be normal/non-urgent.
- Customers with highest misuse count/rate.
- Time trends.
- Additional useful statistics.

## What the mirror supports

Planning inspected the `sc_req_item` model, the Phase 02 discovery record and
the live table before choosing any metric. Four findings shaped the phase:

1. **No completion timestamp exists.** `Incident` carries `resolved_at`;
   `RequestItem` carries no `closed_at`, `resolved_at` or `completed_at`.
   Fulfilment duration and closure throughput are therefore deferred, and
   nothing may derive them from `sys_updated_on` or from `active = false`.
2. **No request state history.** `change_state_history` is the only history
   table and is keyed by `change_sys_id`. Only the current row exists, so no
   completion *event* and no past backlog are knowable.
3. **Request state choices came from samples, not choice metadata.** Discovery
   records three sampled values with `source: "sample"` and unknown `inactive`
   flags, against six and eight `choice_metadata` values for incidents and
   changes. The set contains no terminal state, which is itself evidence that
   unsampled states exist. Phase 15 therefore ships **no** label map and renders
   raw integers, exactly as Phase 14 renders an unknown incident state.
4. **Reference fields have no local catalogue.** `cat_item`, `company`,
   `requested_for`, `opened_by` and `assigned_to` are raw sys_ids. `teams` maps
   assignment groups only, so team grouping is supported and the rest are
   deferred rather than rendered as hex strings.

## The misuse goal, answered directly

**Deferred, with reasons that are properties of the mirror.** Judging that a
request should not have been urgent requires knowing what it needed: there is no
outcome signal because no completion timestamp exists, `impact` is not mirrored
so ServiceNow's own derivation cannot be re-checked, and the only remaining
route is a classifier — while Phase 15 analytics are required to stay
independent of AI, RAG and classification. `PROJECT_SPEC.md` §11 recorded the
identical judgement when the same requirement was raised against Phase 14.

Customer-level misuse rates are deferred for the separate reason that no
displayable customer identity exists.

Phase 15 delivers the deterministic foundation the question rests on — the
urgency distribution of the intake, its team dimension and its movement over
time — while asserting nothing about whether any individual request was
misclassified.

## Binding scope

**Seven required metrics, served by exactly seven endpoints.**

**Five range metrics** on the single `opened_at` axis — R1 opened count, R2 by
team, R3 by urgency, R4 by priority, R5 a one-series trend. R2, R3 and R4 are
exhaustive partitions of R1: NULL is an explicit bucket, so each one's bucket
counts sum to exactly its reported total.

**Two current-state snapshots** — S1 open by state (`active IS TRUE`) and S2 the
oldest currently open, each answered from one coherent statement with one
capture clock, and neither affected by the dashboard time filter.

Range metrics select on `opened_at` alone. A request's current `active` flag or
`state` never filters them: having since closed does not erase the fact that it
opened in the range.

## Acceptance criteria

No original ServiceNow priority or urgency is modified. CloudVision does not
write to ServiceNow at all, and both are displayed as the numbers they are.

---

---

# ChangeForge — ServiceNow Change Lifecycle & Intelligence Amendment

**Status: ACCEPTED / IMPLEMENTED. Development closure PENDING REMEDIATION.**

Planning passed independent review with `CV-CF-PLAN-001` through
`CV-CF-PLAN-008` resolved and no BLOCKER, P1 or P2 finding remaining.
Implementation passed a second independent review with `CV-CF-IMPL-001`
through `CV-CF-IMPL-010` resolved, on the same standard. The runtime
followed:

- `0013_changeforge_change_contract` - the schema half: seven derived renames,
  `u_duration` and `db_duration`, the six Change-only drops, the Hebrew
  taxonomy with the legacy keys retired, and the cutover control row.
- `0014_changeforge_source_exact` - `work_start` and `work_end` dropped from
  Change. The amendment's source contract is stated positively and is
  exhaustive at thirteen fields; reading its six-item removal list as the
  authority on what goes had left the mirror carrying fifteen.
- `app/services/changeforge/` - duration decoding, the calculation engine, the
  OLD-versus-NEW lifecycle state machine, classification eligibility and the
  atomic acceptance guard, the population cleanup, and cutover coordination.
- `app/jobs/changeforge_cutover.py` - the controlled maintenance operation.

## The development cutover, and why it is not closure

**Run against development only, on 2026-09-02. State `COMPLETED`, and not
accepted.**

It is destructive by design - it removes out-of-baseline Change rows and resets
derived values - so it was run as a controlled operation, once, behind a
`pg_dump` of the development database taken first and kept outside this
repository. Production was not touched, and there is nothing to touch: no
production environment exists yet, which is Phase 23's work.

What the run did, from the persisted stage record:

| Stage | Result |
| --- | --- |
| maintenance entered | global ServiceNow sync lock held; state `IN_PROGRESS` |
| population synchronized | one authoritative year fetched from the source, GET-only |
| out-of-baseline removed | 5 Changes and 5 source records; 0 classifications, 0 state history, 0 message links |
| baseline reset | 73 rows, `db_*` to NULL, once |
| legacy classifications retired | 0 demoted - development had none |
| search reconciled | generation 1 built complete, then activated |

`cutover_at` and `baseline_cutoff_at` are fixed exactly one year apart, and
`bootstrap_completed_at` is set. Development finished at 73 Changes, all inside
the baseline, every `db_*` column NULL, the seven Hebrew taxonomy values active
with the legacy English keys retired, and one active search generation holding
73 Change documents and no removed field.

Normal synchronisation resumed afterwards through the ordinary scheduler path -
one global twenty-minute interval, one `SYNC_ORDER`, all four tables, per-table
watermarks intact - and a post-cutover cycle ran incrementally without
re-entering bootstrap.

What this is not: a production deployment. Production was not touched, and
still has nothing to touch.

### Closure review found two P1 defects

The run above completed, and completing was not the same as being right.

`CV-CF-CLOSE-001` — the authoritative import fetched the closed interval
`baseline_cutoff_at <= sys_created_on <= cutover_at`, and the local cleanup
enforced only the lower bound. Six Changes that were already local and created
after the frozen instant survived cleanup and became documents in the search
generation the cutover activated. The bootstrap population was therefore the
authoritative window plus whatever happened to be newer, which is not what
"authoritative" claims.

`CV-CF-CLOSE-002` — `schema_prepared` was declared in `CUTOVER_STAGES` and
never written by anything, and `complete()` checked only the maintenance state.
`COMPLETED` recorded that someone called it, not that the cutover had happened.
A test meant to catch exactly this subtracted the offending stage from its own
assertion.

Both are fixed in the code. The upper bound and the undated-row rule now live
in one predicate shared by the cleanup and a pre-completion invariant, and
`complete()` refuses to leave `IN_PROGRESS` until every declared stage is
recorded. The bootstrap bound is deliberately confined to the bootstrap:
`partition_baseline` still admits genuinely new Changes created after
`cutover_at`, because `cutover_at` defines a historical population and is not a
ceiling on the system.

**Development still holds the results of the unaccepted run** - 73 Changes, six
of them outside the window, and a generation built from that population. It has
not been repaired, and repairing it is a separate controlled operation to be
run after this remediation passes independent review. A pre-migration `pg_dump`
of the development database is kept outside this repository.

ChangeForge is not closed.

## The redesigned Change dashboard

Seven endpoints beside the Phase 13 six, which are unchanged. All take the same
`{from,to,timezone}` contract and an optional `team`.

| Endpoint | Axis | Completed only | Answers |
|---|---|---|---|
| `GET /api/analytics/changes/teams` | none | no | the team names the filter offers |
| `GET /api/analytics/changes/lifecycle` | `start_date` | **no** | how many activities sit in each status |
| `GET /api/analytics/changes/completed/delay-by-team` | `db_actual_end_date` | yes | average delay per team |
| `GET /api/analytics/changes/completed/overrun-by-team` | `db_actual_end_date` | yes | average percentage overrun per team |
| `GET /api/analytics/changes/completed/top-delay` | `db_actual_end_date` | yes | the ten most delayed |
| `GET /api/analytics/changes/completed/top-overrun` | `db_actual_end_date` | yes | the ten that overran most |
| `GET /api/analytics/changes/completed/types-by-team` | `db_actual_end_date` | yes | `db_change_type` mix per team |

**Completed means `u_state = 3`.** Not a non-null `db_actual_end_date`, not an
`end_date` in the past - those correlate with completion and are not it. The
filter lives in the query layer and is declared in the response
(`completed_only`, `completed_u_state`), so it is an API guarantee rather than a
frontend convention. It combines with the range and team filters; it never
replaces them.

**The lifecycle strip is deliberately not completed-only**, and is the one
endpoint filtered on `start_date`. Counting the non-completed statuses is its
entire purpose, and an unfinished activity has no value on `db_actual_end_date`
- filtering it by that axis would leave every status but the last one empty.
Canceled (`u_state = 4`) is absent from the strip: it is an exit from the path,
not a stage on it.

**The range for the completed-only endpoints means "finished during this
window"** - `db_actual_end_date`, the axis the accepted delay metrics already
use. Shared by all five so a chart and its Top-10 table cannot disagree about
which activities they describe.

**The team is `assignment_group`, compared as stored.** The Change source
contract keeps the ServiceNow reference's display value, so `team=Software`
matches directly and no mapping table is involved. The older Change endpoints
resolved that column through `teams.servicenow_group_sys_id`, which was correct
while it held identities and silently wrong once it held names - every team
resolved to unmapped and the page rendered "צוות לא ממופה" over real data.
Incident, Problem and Request Item still store identities and still resolve.



## Amendment: the Change source is `u_state` and `u_type`

Superseding the thirteen-field contract recorded above, and everything in
Phases 03-13 that named ServiceNow's built-in `state` or `type` as a Change
source. Those phase records stand as written - they were accurate when the
instance was read that way - and this section is the authority from here.

The instance keeps the company's Change lifecycle in custom fields. `state` and
`type` still exist on `change_request`; they are ServiceNow's own, they are not
what the business runs on, and the built-in state ladder is close enough to the
company's to be mistaken for it. CloudVision now reads:

| Was | Is | Values |
| --- | --- | --- |
| `state` | `u_state` | -5 נפתח · -3 ממתין לביצוע · -2 ממתין לאישור · -1 בביצוע · 3 הסתיים · 4 בוטל |
| `type` | `u_type` | 0 תיאום פעילות יחידתי · 1 פעילות מתפרצת · 2 נוהל תקלה |

The number is the authority; the Hebrew is a label. The exact thirteen physical
fields are now:

`sys_id`, `number`, `sys_created_on`, `sys_updated_on`, `u_state`,
`short_description`, `description`, `u_type`, `start_date`, `end_date`,
`assignment_group`, `business_service`, `u_duration`.

`u_state` and `u_type` each declare exactly one candidate. There is deliberately
no `("state", "u_state")` fallback: a fallback here would not be a fallback, it
would resolve a real column of the same type holding a different enumeration,
and every lifecycle decision would come from the wrong ladder with nothing
failing.

**`u_type` is not `db_change_type`.** One is a ServiceNow fact about the kind of
activity; the other is CloudVision's AI classification over the seven-value
Hebrew taxonomy. Both are legitimately groupable and they are never derived from
one another. The classifier's inputs are unchanged - `short_description` and
`description` - so a `u_type` or `u_state` change alone still calls no model.

**`assignment_group` and `business_service` are stored as display values.** Both
are references, both are dashboard dimensions, and a 32-character `sys_id` is
unreadable on an axis. Change rows are fetched with
`sysparm_display_value=all`, which returns every field as
`{"value": …, "display_value": …}`, and one normalisation step keeps the display
side for exactly those two fields and the raw side for the other eleven. The
other three mirrors still fetch raw and are untouched.

**The ORM split again.** `state` left the shared mirror core into a mixin that
Incident, Problem and Request Item carry, exactly as `active` and `assigned_to`
did under ChangeForge. Those three keep the built-in field and their accepted
contracts.

**`u_duration` is unchanged in meaning.** The API returns a Glide Duration as an
offset from `1970-01-01 00:00:00`, so `1970-01-02 10:20:00` is 1 day 10 hours
20 minutes. It is decoded at the boundary into a PostgreSQL `INTERVAL`, with no
timezone conversion - it is duration arithmetic, not a 1970 timestamp. Analytics
convert intervals to numeric seconds at the query boundary
(`EXTRACT(EPOCH FROM …)`) so charts get a numeric axis while storage keeps exact
interval semantics.

Migration `0015_change_u_state_u_type` drops `state` and `type` from the mirror
and adds `u_state` and `u_type`, empty and nullable. It is **not** a rename:
copying built-in values into the custom columns would relabel one enumeration as
another, and a Change sitting at built-in `3` would arrive as company `3` and be
reported as finished. The authoritative synchronisation populates them.

ServiceNow remained GET-only throughout. The records used to verify this against
the development PDI were created manually, outside CloudVision, purely as source
data; CloudVision only reads them.

**DEVELOPMENT has not been restored, migrated or re-cut-over under this
contract.** Production remains untouched. Phase 16 has since been implemented
on its own branch and is not merged; nothing about it touches this amendment.

Binding contract:

- [`phases/fixservicenow/fixservicenow.implementation.md`](phases/fixservicenow/fixservicenow.implementation.md)
- [`phases/fixservicenow/fixservicenow.prompt.md`](phases/fixservicenow/fixservicenow.prompt.md)

**Phases 01–15 remain historically FINAL.** This amendment does not rewrite
them. It supersedes specific *Change* contracts inside some of them, and
nothing else: Incident, Problem and Request Item behaviour is preserved except
where a shared structure had to be refactored to leave them intact.

The amendment exists because Phase 02 discovery was re-run and resolved a field
that had been unresolved since the beginning: `planned_duration -> u_duration`,
verified as a custom `glide_duration` column on `change_request`. That single
verified fact is what makes a real planned-duration authority possible, and much
of what follows is the consequence.

## What each phase's contract loses and gains

| Phase | Superseded for Change | Preserved |
|---|---|---|
| **03** | Final Change schema: 13 retained source fields, six removals (`active`, `close_notes`, `assigned_to`, `implementation_plan`, `company`, `calendar_duration`), seven derived renames plus `db_duration`, and a shared ORM model split so `active`/`assigned_to` leave Change without leaving the other three mirrors. | Same-named columns on `incident`, `problem`, `sc_req_item`. |
| **04** | Change historical baseline becomes a fixed one-year `sys_created_on` cutover; local out-of-baseline Changes are removed; all retained baseline `db_*` start `NULL`. | Import mechanics, provenance, other datasets' history. |
| **05** | Global ServiceNow cadence 30 → 10 minutes for all four datasets; a Change OLD-vs-NEW derived hook is added. | One scheduler, one `run_cycle()`, per-table watermarks, fixed run upper bounds, the source-publication barrier, `SYNC_ORDER`. |
| **06** | `change_state_history` is no longer the authority for actual timing; the ChangeForge state machine is. | The history table itself, for audit. |
| **07** | Hebrew taxonomy replaces the English one; default and eligibility semantics; bootstrap classification reset and ineligibility; post-commit inference; atomic stale-result acceptance. | One-classifier architecture, gateway abstraction, failure-status vocabulary. |
| **10** | Change document schema changes, semantic version bump and rebuild, controlled generation activation. | Generation/reconciliation architecture, atomic activation, other sources' documents. |
| **11** | Renamed Change field mappings; `db_duration` planned authority; **Change customer unsupported**; **Problem customer unsupported**. | Incident and Request Item customer behaviour; clarification philosophy. |
| **13** | Canonical field names; `db_duration` planned-duration authority; `state = 4` exclusion; metric-specific NULL eligibility. | Existing accepted time axes and range semantics. |

Two entries are worth reading twice. **Phase 05's cadence change is global**,
not Change-only — the repository has a single scheduler and a single interval
setting, so there is no per-dataset cadence to change. And **Phase 11's Problem
row is a correction, not a removal**: Problem never had a `company` column, so
customer support there was never real.

# Phase 16 — Problem Dashboard

**Status:** FINAL FOR PRODUCT EXECUTION.

Core implementation landed at `77e8c5a` and the consolidated stabilization
continued on `phase-16.1-stabilization`. The final pushed stabilization head is
`303244f`. Phase 17 may start only from a base that contains that head; a stale
`main` must not be used as the next-phase base.

The independent review trail closed the Phase 15 lifecycle/atomicity findings
and both Phase 16 correctness findings. The product owner accepted the final
AI/Changes visual state, including the remaining narrow-screen AI background
composition as a design choice rather than a correctness defect.

## Goal

The operations dashboard for internal faults and outages — `תקלות` — at
`/statistics/problems`.

A **Problem** is an internal cloud fault. An **Incident** is a customer's
ticket and has its own dashboard under `טיקטים`. The two are separate tables
with separate state vocabularies, and nothing on either page counts the other.

## Source contract

`problem`, the ServiceNow mirror, is the only authority for a count. Every
field used was already in the accepted source contract; the fetch was not
widened.

**`opened_at` is the one range axis.** The KPI cards, the volume trend, all
three distributions and the resolution ranking are cuts of one population —
problems opened in the selected window — so two numbers on the page can always
be compared. `sys_created_on` and `sys_updated_on` are never substituted for
it.

**`active` decides open from closed; `state` describes the lifecycle.** The
source contract documents `active` as whether the record is open, and it cannot
drift when the instance adds a choice, which a hardcoded list of open state
numbers would. The six `state` values — 101 New, 102 Assess, 103 Root Cause
Analysis, 104 Fix in Progress, 106 Resolved, 107 Closed — come from the
instance's own choice metadata as captured by Phase 02 discovery. A value added
since is shown as its raw number, never remapped onto a neighbour.

The two disagree in real data: DEVELOPMENT holds two such rows. The
disagreement is **counted and reported** on the summary rather than resolved in
favour of one of them.

**Teams and services resolve through the seams that already exist.**
`assignment_group` is a `sys_user_group` identity, resolved against `teams` by
the shared four-state rule; `business_service` is a `cmdb_ci_service`
reference, named from the catalogue and from nowhere else. No second service
list was created and nothing is written back. A reference that resolves to no
name keeps its identity and gains a short identity suffix, so unnamed groups
stay distinguishable without inventing a name for any of them.

## WhatsApp enrichment, and why it cannot double-count

A canonical Problem count is a count of distinct `problem.sys_id`. Not one
statement behind any KPI, chart, ranking or drill-down joins
`message_record_links`, `whatsapp_messages` or `whatsapp_message_occurrences` —
a contract test reads the SQL each endpoint builds and asserts it.

Correlated messages appear on the record-detail endpoint alone, joined through
`source_records`, which is the established cross-source identity index and the
thing `message_record_links` actually points at. Canonical message identity is
used rather than import occurrence, so a message exported three times is shown
once. A rejected link is a reviewed "these are unrelated" and is not displayed
as context.

## Text-derived categories — deferred, with the corpus as the reason

**Not implemented, and deliberately not faked.**

The DEVELOPMENT corpus is 40 problems and splits in two. Roughly half are the
stock ServiceNow developer-instance sample records — "Request for a
Blackberry", "Windows XP SP2 causing errors in Enterprise", "Hang when trying
to print VISIO document" — which are generic helpdesk items with no cloud
operations meaning. The other half are genuine CloudVision faults: replication
lag, consumer lag, memory pressure, DNS resolution, API gateway 502s.

Freezing a taxonomy on roughly nineteen relevant records, with the other
twenty-one forced into it or dumped in "other", would produce a chart that
looked authoritative and meant nothing. The repository has no Problem theme
seam to reuse, and the Change taxonomy is a Change contract that the Phase 16
brief explicitly forbids copying across.

So the dashboard ships without invented classified counts, and the text-theme
requirement is recorded as **unavailable pending an explicit taxonomy
decision** on a corpus that justifies one.

## Delivered surface

Nine read-only endpoints under `/api/analytics/problems`: `summary`, `trend`,
`by-state`, `by-team`, `by-service`, `resolution/longest`, `records`,
`open/longest` and `{sys_id}`.

Seven are range-scoped and take the shared time contract. `open/longest` is a
current-state snapshot and accepts **no** time parameter — "what is still open
now" cannot be answered for a past instant, because CloudVision stores one
synchronised row per problem and no state history. `{sys_id}` is the
explainability seam and the one place correlated messages live.

The page reuses the shared time-range provider, including the corrected rolling
`last_week` / `last_month` semantics. It adds no filter of its own: with `teams`
empty, a team filter would offer only opaque identities, so drill-down is served
by `records` — filtered by identity, over the same population and predicates the
chart was counted with.

## Acceptance criteria

Every chart traces to source records: each bar carries a keyboard-reachable
drill-down to the problems behind it, and each record links to ServiceNow by
`sys_id` through the sanitised public host.

ServiceNow stayed GET-only. No migration was required — the Alembic head
remains `0023_watermark_sys_id`, and every field used was already mirrored.
DEVELOPMENT was read and never written.

---

## Phase 16.1 — cross-dashboard stabilization

One consolidated pass on `phase-16.1-stabilization`, branched from the Phase 16
commit `77e8c5a`. It closed the two Phase 15 findings still open, both Phase 16
review findings, the reported Changes defects, and a runtime fault that made
the Problem dashboard look broken while its code was correct.

### The two Phase 15 findings

**`CV-15.6-CP-001` — the lifecycle link now selects the window the dashboard
counted.** The strip resolved an exact instant and linked to a ServiceNow list
filtered on `YYYY-MM-DD`, so a count and the list behind it described different
sets. The conversion moved into the query builder beside the operators that
have to agree with it, and keeps seconds in the application timezone.

**`CV-15-TEST-001` — the atomicity guard can now see a split commit.** The
existing tests interrupt the first commit, which proves a rollback is clean and
cannot see a build that commits the mirror and the cursor separately with no
failure at all. A commit observer now asserts that no transaction publishes one
half without the other; both negative controls make it fail.

### The two Phase 16 review findings

**`CV-16-001` — a NULL bar and the list behind it agree.** "Not filtered" and
"the rows whose value is NULL" were both spelled `None`, so opening the drill-
down from a NULL bar asked for everything. A three-state narrowing now runs
from the query key to the SQL, and each dimension carries an explicit `_null`
flag at the HTTP boundary.

**`CV-16-002` — a resolution of zero is a measurement.**
`NULLIF(GREATEST(delta, 0), 0)` conflated "no endpoints", "inverted" and
"opened and resolved in the same second". The third is a measured zero; it now
ranks, averages and renders as one.

### The Changes dashboard

The Top tables rank the eligible population rather than the measured one: zero
is a rank, an unavailable metric sorts last and stays unavailable, and ten
eligible activities produce ten rows. Ordering is metric, then completion
timestamp, then `sys_id`. Canceled was and remains excluded by construction —
`u_state` 4 is not 3 — so there is no rank-then-trim order to get wrong.

The page also gained the atmosphere from `page-changes2.png`, a sticky
title-and-filter region, custom date fields that share the filter row, a
reversed type palette, two-line activity names, and a collapsed Top panel that
follows its chart instead of being pushed to the foot of a shared grid row.

### The AI page

> **Superseded visually on 2026-10-12** by the amendment "The AI page — the
> `page-ai3.png` direction" at the end of this file. What is recorded below was
> true of Phases 16.1 and 17.1 and is kept as history; the structure it
> describes (the dock as a sibling of the transcript) is unchanged.

Rebuilt around `page-ai2.png`: a broad pink-to-blue wash, a translucent hero,
a lavender history sidebar, and a bottom dock holding the suggestions and the
composer. The dock is a sibling of the scrolling transcript rather than an
overlay on it, which is what makes "no message is hidden underneath" a property
of the layout rather than a padding value.

### Team identity

Four dashboards carried four copies of one label rule and the copies had
drifted. They now share one resolver, and an unresolved group is qualified by
its identity — without which, on an instance with no local team rows, ten
owning teams render as one team drawn ten times.

### The runtime fault

The Problem endpoints answered 404 in the browser while every test passed. The
process on port 8000 was an orphaned worker of a dead uvicorn reloader, running
global Python and holding code from before Phase 16. Restarting from the
repository venv fixed it, and an application-level test now proves the routes
are registered in a freshly constructed app - which is the half of this a test
can cover.

---

# Phase 17 — Big Project Timeline

**Status:** NEXT — implementation package defined by
`phases/17/PHASE_17_PROMPT.prompt.md` and
`phases/17/PHASE_17_PROMPT.implementation.md`.

## Goal

Create one Hebrew RTL page dedicated to the long-running "Big Project" — the
organizational migration/change initiative described by `PROJECT_SPEC.md` §14.

The page is an evidence-backed history, not another statistics dashboard. It
has two clearly separated surfaces:

1. a meaningful WhatsApp progress timeline; and
2. the complete ServiceNow Change activity list that qualifies for the project.

## Phase-entry gate

The implementation base must contain the accepted Phase 16.1 head `303244f`.

- If `main` already contains that commit, branch Phase 17 from `main`.
- If it does not, do **not** build on stale `main`; branch from the pushed
  `phase-16.1-stabilization` head or stop and report the integration gap.
- Use a dedicated branch such as `phase-17-big-project-timeline`.
- ServiceNow remains GET-only and DEVELOPMENT remains read-only.
- Do not implement Phase 18+ work.

## Big Project membership authority

Membership is deterministic and explainable.

### The canonical phrase

**Canonical phrase: `הפרויקט הגדול`. Approved aliases: none.**

Settled by product decision. Source text belongs to the Big Project when it
contains those two words together as the phrase. Near neighbours are not
equivalent and must not be admitted: `Big Project`, `פרויקט גדול`,
`הפרויקט החדש הגדול`, `מיגרציה`, `Atlas`, `שדרוג`. Approving a further phrase
requires an explicit product decision.

The phrase ships with the application rather than being supplied per
deployment, so there is no "membership term unknown" state. `BIG_PROJECT_TERMS`
remains a deployment override that *replaces* the phrase; an override declaring
no terms falls back to the canonical phrase rather than emptying the
population.

Matching is literal - substring containment after Unicode normalization, with
runs of whitespace collapsed on both sides so a stray double space is not an
artificial miss. No fuzzy matching, embeddings, RAG similarity or model
classification decides membership.

The canonical whitespace set is explicit and identical on both sides of the
match: ASCII space, tab, newline, carriage return, NO-BREAK SPACE (U+00A0) and
NARROW NO-BREAK SPACE (U+202F) - the separators phone keyboards and
autocorrect actually insert between two words, indistinguishable from an
ordinary space on screen. The SQL side builds its collapsing pattern from
PostgreSQL's own explicit character-entry escapes rather than the
locale-dependent `[:space:]`/`\s` class, so the same phrase with a NO-BREAK
SPACE between its words is recognized identically in WhatsApp text and in a
Change's `short_description`/`description`, regardless of the database
server's collation.

### ServiceNow Change membership

A Change qualifies when the canonical phrase appears in the accepted searchable
source fields for `change_request`.

The term set is a product decision, not a UI guess and not an AI conclusion.

- Reuse the accepted Phase 10 searchable-field/document contract where
  practical so "searchable fields" does not acquire a second meaning.
- Parameterize matching; escape wildcard characters correctly.
- One Change is one activity, keyed by `change_request.sys_id`, regardless of
  how many fields/aliases match.
- Include cancelled Changes in the historical activity list unless a future
  explicit product rule says otherwise: cancellation is still part of project
  history.
- Original ServiceNow values are never changed.

Do not silently select a phrase from DEVELOPMENT data. If the phrase matches
nothing, the page reports an ordinary empty result - not a configuration
problem, because the phrase is never missing.

### WhatsApp membership

WhatsApp operates on the accepted Phase 09 current projection:

- canonical messages, not import occurrences;
- the selected successful current-version import;
- accepted conversation grouping;
- accepted exact-record correlation evidence;
- no reimplementation of fuzzy/semantic ServiceNow matching.

A message/conversation qualifies through the canonical Big Project phrase, plus
only the deterministic conversation context that the accepted grouping contract
can justify. One meaningful message carrying the phrase brings its accepted
group in; the surrounding messages are context for that update rather than
events of their own.

## Section A — WhatsApp progress timeline

Build a chronological project-progress timeline from qualified canonical
WhatsApp evidence.

- Group related messages using the existing Phase 09 grouping semantics.
- Do not turn boilerplate such as "activity started", "activity ended", bridge
  opened, bridge closed, or a daily roll-call/schedule into a standalone
  milestone merely because it contains the project phrase. It may enrich a
  real grouped update. The classifier strips the matched phrase and a speaker
  label before judging a message, since a message only reaches it *because* it
  names the project - an anchored boilerplate template must still match once
  the phrase is set aside. A NOC/speaker label alone must never launder real
  progress content into boilerplate.
- Each timeline item exposes its source timestamp(s), source evidence, and the
  canonical WhatsApp messages behind it, deduplicated to one entry per
  canonical message even when a group holds more than one occurrence of it.
- When accepted Phase 09 correlation points the update to one Change, link the
  card to that Change and its ServiceNow record. Correlation cardinality is
  decided before project membership is consulted: a group positively linked to
  two Changes is ambiguous regardless of whether one, both or neither of those
  Changes individually qualifies for the project, and membership never gets to
  resolve that ambiguity down to a single attachment.

### No-double-count event rule

The canonical event identity is source-backed:

- a correlated Change owns `change:<sys_id>`;
- relevant WhatsApp messages correlated to that Change are evidence on that
  event, not a second event;
- an uncorrelated relevant WhatsApp group owns one stable
  `whatsapp:<group-or-canonical-message-identity>` event;
- repeated export occurrences never create another event.

The timeline may show several genuine progress updates for the same Change only
when they are different accepted conversation groups/times and the UI makes the
single underlying Change explicit. Headline counts, if any are added, count
canonical events/Changes rather than evidence messages.

## Progress summaries

Event eligibility never depends on a generative model.

A concise progress summary may use the existing approved `LLMGateway` only when
the active deployment boundary permits the source text to be sent to that
endpoint. Real operational data is not sent to an external development gateway
merely to make this page prettier: under `development` that endpoint is
reachable only behind the `AI_ALLOW_EXTERNAL_DEV` opt-in, and under `company`
it is not an allowed endpoint at all. The deployment profile decides, as it
does everywhere else — a data-policy declaration is not a permission.

When model summarization is not permitted or unavailable:

- keep the event;
- use a deterministic, source-backed digest/excerpt;
- label it truthfully rather than pretending it is an AI summary.

Do not introduce a Phase-17-specific model alias.

## Section B — ServiceNow activities

Show the full qualifying Change list with server-side paging/filtering.

At minimum expose:

- Change number;
- activity/title;
- project match evidence (which configured term matched, without exposing
  secret configuration);
- team label using the accepted shared assignment-group resolver;
- service label using the accepted `cmdb_ci_service` authority where available;
- planned start/end when present;
- source state;
- CloudVision change type;
- direct sanitized ServiceNow link by `sys_id`.

Unknown/unmapped team/service identities remain truthful and distinguishable.
Do not invent Phase 21 organization data.

## Filtering and ordering

The Big Project page supports useful filtering without inventing a hidden time
contract.

Required:

- free-text filter over the already-qualified result set;
- team filter;
- service filter where real service labels exist;
- source/evidence filter for the timeline;
- newest/oldest chronological ordering;
- bounded server-side pagination for **both** the activity list and the
  timeline. The full qualifying population, its deterministic order and its
  total are determined before a page is sliced out of it, so `total` always
  reports the whole population regardless of `limit`/`offset`, and per-event
  detail (a correlated Change's number/description) is fetched only for the
  page actually being returned.

Every displayed instant - a WhatsApp discussion timestamp, a Change's planned
start/end - is rendered in the application timezone, never the viewer's
workstation timezone. The same instant must read as the same business
date/time to every reader regardless of where they are sitting.

If the existing route is already opted into the shared Phase 12 time-range
toolbar, preserve and reuse the accepted `{from,to,timezone}` contract rather
than creating a second date model. If it is not, do not silently make the
dashboard time filter global to this page; inspect the existing route metadata
and document the chosen behavior.

Every time-filtered section must state its natural timestamp axis. WhatsApp
discussion time and Change planned start are not interchangeable.

## UI

Replace the existing Big Project placeholder on the existing routed destination;
do not create a duplicate route.

Hebrew RTL, CloudVision design language, responsive desktop-first layout:

- page heading and short explanatory subtitle;
- clear "ציר זמן התקדמות" section;
- clear "פעילויות ServiceNow" section;
- source badges and evidence affordances;
- loading / error / empty / success states are distinct;
- keyboard-usable timeline/detail controls;
- no horizontal page overflow at ~1449×1086 and ~900×1000.

No fake/demo metric is shown as production data.

## Backend shape

Prefer a small read-only Phase 17 API surface, for example:

- `GET /api/big-project/timeline`
- `GET /api/big-project/activities`

Use repository conventions if a different prefix is already established.

Aggregation, qualification, grouping and paging are backend-owned. The browser
must not fetch whole mirror tables and reconstruct the project population.

No migration is expected by default. If a real query/index requirement is
identified, benchmark it before proposing a migration.

## Acceptance criteria

- Project term/alias configuration is explicit and tested.
- One Change is returned once even when several fields/aliases match.
- Canonical WhatsApp identity and selected-projection rules are preserved.
- A WhatsApp message correlated to a qualifying Change does not become a second
  project event.
- Repeated WhatsApp import occurrences do not duplicate timeline evidence, and
  a canonical message present more than once within one conversation group
  produces exactly one evidence entry.
- Uncorrelated relevant conversation groups remain visible as independent,
  source-backed progress events.
- A group positively correlated to more than one Change stays ambiguous and
  attaches to none of them, decided before project membership is consulted -
  membership never reduces two positive references to one by discarding a
  non-qualifying candidate.
- ServiceNow activity list is complete, paged and deterministically ordered.
- The WhatsApp timeline is complete, paged and deterministically ordered on the
  same terms as the activity list: bounded `limit`/`offset`, a `total` over the
  whole qualifying population, no event on two pages.
- Team/service display reuses accepted identity/catalogue seams.
- ServiceNow links are sanitized, `sys_id`-addressed and contain no credential.
- ServiceNow remains GET-only.
- Summary fallback never sends real company content to an unapproved external
  development model.
- Every rendered instant uses the application timezone, proven stable across
  more than one browser/process timezone context - never the viewer's
  workstation clock.
- The Unicode whitespace contract (space, tab, newline, carriage return,
  NO-BREAK SPACE, NARROW NO-BREAK SPACE) is identical in the Python and SQL
  matching paths, proven by a cross-source parity test against real
  PostgreSQL.
- Browser verification against DEVELOPMENT is read-only and uses real data or a
  truthful configuration/empty state.
- Focused + full backend/frontend regressions pass.
- Phase 18+ remains untouched.

> **Superseded in part by Phase 17.1.** The acceptance criteria above describe
> the *timeline* shape - conversation groups promoted to progress events, with a
> `total` counting those events. Phase 17.1 replaced that section of the page
> with the direct message list described below, so the criteria about event
> population and event paging now read against messages. Everything else above
> is unchanged and still binding: canonical identity, selected projection, the
> correlation-before-membership rule, the whitespace contract, the timezone
> contract, GET-only and the alias policy.

## Phase 17.1 — Site, source-data and efficiency stabilization

An explicitly authorized decimal phase. Not a correction to Phase 17: most of
its scope is work Phase 17 never covered.

### What shipped

**Statistics team identity.** `assignment_group` on Incident, Problem and
Request Item holds ServiceNow reference identities, and CloudVision had nothing
to resolve them against - `teams` is Phase 21's table and is empty, so every
owning team on three of the four dashboards rendered as `צוות לא ממופה`.
CloudVision now mirrors `sys_user_group` read-only for one fact, the group's
name, under the product owner's explicit authorization. Display identity only:
no membership, manager or hierarchy is mirrored, and Phase 21 remains the
organisation authority. Reference data is imported without a historical window,
because a group nobody has edited since 2018 is still the current answer.

**One statistics header.** Four dashboards had four headers that had drifted in
every way a header can. There is now one sticky `StatisticsHeader` carrying the
title, the source-link mark, the subtitle and the range control, with the team
filter on the one dashboard whose API supports one. The redundant
`הטווח שהוחל: …` line is gone - it restated the control directly above it.

**The exact AI background.** The owner-approved artwork replaces the Phase 16.1
CSS approximation. The rendered-background guard was re-derived from the new
artwork's own measured pixels rather than having its thresholds relaxed.

**Big Project: messages, not a timeline.** See `PROJECT_SPEC.md` §14.2. The page
shows the messages themselves, once each, in their own words; routine
boilerplate is labelled rather than hidden; and matching happens in PostgreSQL,
so the work a request does no longer grows with the corpus.

**The export arrives by upload, and nothing polls for it.** The owner replaces
`input-export/_chat.txt` in place, which produces no new filename, so the
scheduler originally learned about it from the file: first a cheap
`(mtime_ns, size)` signature deciding whether to hash, then - when a
timestamp-preserving replacement of equal length proved invisible to that -
hashing on every cycle. Both were abandoned. The Knowledge Sources upload
validates, imports, publishes and promotes the file, so the arrival announces
itself and an idle cycle reads no file at all. What the scheduler still owns is
the part an HTTP request should not hold open, and any stage a previous cycle
left owed: the import, projection and index stages are recorded separately, so a
failure resumes on the next ordinary cycle.

The trade is deliberate and worth stating: a file dropped into `input-export/`
by hand is no longer discovered automatically, and
`python -m app.jobs.ingest_whatsapp_export --confirm` is how it gets imported.

**A narrow noise policy, and a way to apply it backwards.** Three kinds of line
that are artefacts of the medium rather than anything a person said - the
encryption banner, the deletion tombstone and group membership notices - are
dropped before canonical persistence. Operational routine is explicitly *not*
noise; whether a real message is a meaningful progress update is a separate,
later question that labels rather than removes.

Because the policy arrived after data already existed, it ships with a
reconciliation: `whatsapp_reconcile_noise` re-runs the shipped classifier over
the stored rows, rather than trusting counters recorded before the policy
existed, and removes what today's policy would have refused. It refuses to
delete a message carrying a correlation link - the foreign key would cascade it
away silently, and a cleanup pass is not entitled to destroy a judgement about
what a message referred to. Running it against DEVELOPMENT found one such row: a
real, pre-policy encryption banner stored as an authored message, present in the
current conversation-group projection and in the search index.

**Read-only resource diagnostics.** `resource_report` answers "what is actually
deployed, how big is the corpus, where is the disk going" without improvising a
`psql` session. It prints connection *shapes* rather than DSNs, reads
`pg_stat_activity` for counts and never for query text, and starts, changes and
prunes nothing. `docs/operations/RESOURCE_DIAGNOSTICS.md` documents the real
five-process topology (API, database, TEI embeddings, Ollama, scheduler) and
which of them failing means what.

**One scheduler, three domain jobs.** `app.jobs.cloudvision_scheduler` replaced
`servicenow_sync_scheduler`, which remains as a delegating wrapper rather than a
second loop. ServiceNow, WhatsApp and Grafana are now independent jobs with
their own intervals, their own `max_instances=1` and their own failure handling:
a WhatsApp export that fails to parse cannot roll back a committed ServiceNow
cycle, and an unconfigured Grafana cannot stop either. The WhatsApp monitor
previously ran *inside* the ServiceNow cycle, which meant it was also skipped
whenever the ServiceNow advisory lock was held elsewhere - the moment noticing a
replaced export matters most. Every ServiceNow guarantee was deliberately left
in the service and wrapped, not restated: the refactor moves scheduling, not
synchronisation logic.

**The export path stopped depending on where you stood.** `WHATSAPP_EXPORT_DIR`
was resolved against the process working directory, so starting the scheduler
from `backend/` logged `whatsapp_monitor_disabled | no_export_directory` and
silently ingested nothing, behind a message that reads like ordinary
configuration. `app.core.paths` is now the one module that decides where the
repository is; three others had each derived it with their own `parents[N]`
arithmetic. Proven identical from the repository root, from `backend/` and from
an unrelated directory - and the startup script deliberately starts the
scheduler from `backend/`, which is exactly the case that used to fail.

**Grafana, honestly disabled.** Audited rather than assumed: two settings, a
source-name constant and the DCI foundations, whose own docstring says Grafana
becomes authoritative in a later phase. No client, query contract, importer or
observation persistence exists. The domain job reports `disabled` with the
precise missing contract and never reports success, because credentials are not
a pipeline.

**One predictable startup.** `start-cloudvision.ps1` and `stop-cloudvision.ps1`
are idempotent, resolve the repository from their own location, adopt processes
that are already running instead of duplicating them, and prove readiness by
asking each component rather than sleeping. Shutdown stops only what startup
recorded, and only after confirming the recorded process is still that process -
no `Stop-Process -Name python`, no `taskkill /IM node.exe`, on a machine that
runs other Python and Node workloads. Containers are stopped, never removed.

### Boundaries this phase kept

- ServiceNow stayed GET-only; the new mirror uses the existing discovery,
  registry, importer, cursor and scheduler framework rather than a one-off
  client.
- No organisation-management data was created.
- No fabricated teams, services or knowledge.
- The active search generation was not rebuilt: no document format changed, and
  the new mirror is deliberately not an indexed source.
- Phase 18+ remains untouched.

## Phase workflow rule

Phase 17 got these two phase-start files only. Corrections discovered while it
was being implemented were handled with remediation prompts in chat rather than
with further phase-start files, and the rule as written forbade `17.1` outright.

**The product owner superseded that rule after Phase 17 closed.** Phase 17.1 is
an explicitly authorized decimal stabilization phase with its own phase-start
pair under `docs/phases/17.1/`, covering work that is not a correction to Phase
17 at all: the statistics team-identity source, the shared statistics shell, the
`_chat.txt` monitor, the WhatsApp noise policy and schema simplification, and the
database/AI utilization audits.

The rule is recorded as superseded rather than deleted, because the reasoning
behind it still holds for everything it was written about: a *correction* to a
shipped phase is a remediation prompt, not a new phase file. What changed is that
a decimal phase may now exist when the owner authorizes one for genuinely new
scope. It does not authorize `17.1.1`, `17.2`, or a phase file created because an
implementation ran long.

---

# Phase 18 — Activity Coordination Weekly Calendar

> **Superseded planning surface:** The original section is retained below. The [2026-09-29 amendment](#phases-18-20-planning-amendment-2026-09-29) and `PHASE_18_ACTIVITY_COORDINATION.*.md` now define the multi-view controls, date-scale weekly board, half-open overlap, compressed weekends, centered modal, and six related tables. Its cancellation requirement remains binding under the verified `u_state` contract.

## Goal

Build the weekly activity coordination view matching the supplied reference design.

## Visual requirements

- Hebrew RTL.
- Dark blue header.
- Centered logo region.
- Centered date picker.
- Previous/next week arrows.
- Today button.
- Sunday-to-Saturday day-header row.
- Dark blue day headers.
- Full-width weekly timeline.
- Rounded colored activity bars.
- Thin borders and clean spacing.

## Data behavior

Each activity is rendered from planned start/end.

Visible condition:

```text
start <= week_end
AND
end >= week_start
```

Clipped display range:

```text
display_start = max(start, week_start)
display_end = min(end, week_end)
```

Time of day affects horizontal position.

## Card content

At minimum:

- team name
- activity name

## Dynamic overlap algorithm

Use interval lanes so any number of overlapping activities can be displayed without covering each other.

The page height grows dynamically.

## Cancellation rule

Cancelled activities are excluded using configurable state logic.

## Acceptance criteria

Test at least:

- one activity
- multiple activities same day
- 10+ overlapping activities
- multi-day activity
- starts before visible week
- ends after visible week
- mid-day start/end
- previous/next week
- Today
- manual date selection

---

# Phase 19 — Grafana DCI Ingestion

> **Binding expansion:** Read this section together with the [2026-09-29 amendment](#phases-18-20-planning-amendment-2026-09-29) and the detailed Phase 19 package. The amendment makes complete-inventory absence, health precedence, existing scheduler/schema reuse, and source/API evidence explicit.

**Status:** PLANNED — execute only after Phase 18 is complete and accepted.

**Implementation package:** `PHASE_19_DCI_GRAFANA.prompt.md` and
`PHASE_19_DCI_GRAFANA.implementation.md`.

## Goal

Build the source-backed DCI data layer from Grafana-compatible APIs so the later
DCI page can be fully dynamic and contains no hard-coded site names, line names,
pair relationships, statuses or metrics.

The only product invariant known before reading Grafana is that the intended
deployment contains **exactly four sites**. The four site identities themselves
must be discovered from Grafana-derived data.

## Source authority

Grafana, or the configured Grafana-backed datasource route, is the operational
authority for DCI.

CloudVision remains read-only to Grafana. Credentials remain server-side and are
loaded from configuration/environment variables.

The public/demo Grafana dashboard is a discovery/reference environment, not a
schema definition. The production company dashboard may expose additional
metrics and different names.

## Dynamic topology contract

Do **not** assume a full mesh.

Four sites do not imply six pair connections.

A site pair exists in CloudVision only when Grafana exposes at least one real DCI
line between those two sites. A pair with no source-backed lines has:

- no topology edge;
- no aggregate connection tile;
- no synthetic DOWN/UNKNOWN state.

Support any number of lines between a connected pair.

Site names, peer names, line names and line identities are source-driven.

## DCI line contract

Each line must carry, when available:

- stable source identity;
- site A / site B;
- source display name;
- canonical line type `DATA` or `OOB`;
- current status `UP`, `DOWN` or `UNKNOWN`;
- observation timestamp;
- freshness/staleness;
- capacity;
- throughput/traffic;
- latency;
- utilization;
- provenance/source labels.

Unavailable measurements remain unavailable/null and are never converted to
zero merely for presentation.

## Pair-health aggregation

Phase 19 owns the deterministic aggregate status consumed by Phase 20:

- `HEALTHY` / green — all existing current lines are UP.
- `PARTIAL` / yellow — mixed UP/DOWN, while neither existing DATA nor OOB
  family is completely down.
- `CRITICAL` / red — all lines are down, **or** DATA exists and every DATA line
  is down, **or** OOB exists and every OOB line is down.
- `UNKNOWN` / gray — current evidence is missing, stale or ambiguous.

A family with zero lines does not count as “all down”.

## Historical and outage data

Persist/query enough timestamped data to support:

- current projection;
- up/down transitions;
- open/recovered outages where derivable;
- throughput trends;
- utilization trends;
- latency trends;
- failure counts;
- selected-range charts.

Reuse the accepted shared half-open time contract and application timezone.

## Sync/safety

Integrate through existing scheduler/sync conventions rather than a separate
daemon.

A failed Grafana run must not destroy the prior accepted projection. Source
failure or stale samples must be shown as stale/unknown rather than optimistic
health.

## Backend handoff to Phase 20

Expose typed, frontend-ready DCI APIs for:

- current topology: four sites plus only existing site pairs;
- pair aggregates and dynamic line counts;
- selected-pair detail with every line and DATA/OOB classification;
- bounded historical series;
- source freshness.

The browser must never require a Grafana token or query Grafana directly.

## Acceptance criteria

- No Grafana secret/token in source or frontend.
- Exactly four site identities are dynamically discovered/validated.
- No production code hard-codes demo site names or line names.
- No full-mesh assumption exists.
- A pair with zero lines is absent.
- Multiple lines between the same sites are supported.
- DATA and OOB are preserved separately.
- Stale/missing source state is distinguishable from DOWN.
- Pair-health rules are deterministically tested, including complete DATA/OOB
  family outage.
- Repeated ingestion is idempotent.
- Historical queries are bounded and time-zone correct.
- Live read-only verification is cross-checked against the configured Grafana
  source.
- Phase 20 UI work is not implemented during Phase 19.

---

# Phase 20 — DCI Topology and Statistics Page

> **Binding expansion:** The [2026-09-29 amendment](#phases-18-20-planning-amendment-2026-09-29) and detailed Phase 20 package govern deterministic geometry, all-six-pair collision coverage, the physical-right drawer, and current/history separation. Phase 18 uses a centered modal; do not merge those distinct interactions.

**Status:** PLANNED — execute only after Phase 19 is complete and accepted.

**Implementation package:** `PHASE_20_DCI_TOPOLOGY.prompt.md` and
`PHASE_20_DCI_TOPOLOGY.implementation.md`.

## Goal

Build the production Hebrew RTL DCI operations page inside the existing
CloudVision bright-mode shell, using the two owner-supplied reference images as
the visual/interaction authority.

The topology is the dominant page surface.

## Reference-image contract

The owner will attach:

1. **Default overview reference** — bright CloudVision DCI page with the
   expanded topology and historical graphs.
2. **Selected-pair reference** — the same page after clicking an aggregate
   connection tile, with a professional right-side drawer listing DATA and OOB
   lines.

The images define layout and interaction, not source data. Their demo site
names, line names, counts and metrics must not be hard-coded.

## Explicitly removed UI

Do not reintroduce the old blocks for:

- total capacity;
- average utilization;
- active sites;
- active links;
- average DCI latency;
- DCI health;
- link summary;
- active alerts.

Their space belongs to the enlarged topology.

## Topology

Render four dynamic site cards in a stable four-slot layout.

Draw connections **only** for site pairs returned by Phase 19.

For each existing pair render one aggregate connection tile showing at minimum:

- dynamic line count;
- aggregate pair state;
- throughput when available;
- latency when available.

The whole tile communicates pair health:

- green = `HEALTHY`;
- yellow = `PARTIAL`;
- red = `CRITICAL`;
- gray = `UNKNOWN`.

Use status text/accessibility in addition to color.

Do not independently recalculate the backend health rule in the frontend.

## Pair detail interaction

Clicking an aggregate tile keeps the topology visible and opens a right-side
detail drawer.

The drawer uses dynamic site names and contains all lines for that selected pair,
split into:

- `DATA`;
- `OOB`.

Every individual line displays source-backed operational details such as:

- line name;
- UP/DOWN/UNKNOWN state;
- capacity when available;
- throughput/traffic when available;
- latency when available;
- last state change/freshness when available.

Individual UP lines use green treatment, DOWN lines red, UNKNOWN/stale neutral.

## Filters and statistics

Reuse the accepted shared time-range contract.

Compact filters may include source-backed site, peer, line type and status
selection.

Below the topology, render meaningful Grafana-derived historical charts. Initial
high-value views are:

- throughput over time;
- utilization over time;
- latency over time.

The real production Grafana may expose additional useful graphs. Keep the
presentation extensible, but do not invent panels unsupported by source data.

## Dynamic-data rule

Phase 20 may assume only that the current product expects four sites.

It may not hard-code:

- site names;
- site pairs;
- line names;
- number of lines;
- DATA/OOB composition;
- status;
- capacities;
- throughput;
- latency.

Changing source names must not require a frontend code change.

## Acceptance criteria

- Bright-mode page matches the supplied CloudVision references.
- Topology occupies most of the page.
- Removed KPI/health/alerts cards remain removed.
- Only source-existing pair connections are rendered.
- Pair tiles use full-tile green/yellow/red/gray health treatment.
- Dynamic line counts match Phase 19.
- Clicking a tile opens the selected-pair drawer.
- Drawer splits all lines into DATA and OOB accurately.
- Pair with only DATA or only OOB remains valid.
- Missing metric is shown as unavailable, never fabricated.
- Stale/unknown data is visibly distinct.
- Shared time filter drives historical graphs.
- Frontend is responsive, keyboard usable and accessible.
- No Grafana credential exists in browser code.
- Frontend test suite, typecheck, lint and production build are clean.

---

# Phase 21 — Cloud Teams Organization Page

## Goal

Model and edit the company cloud-team hierarchy locally.

## Structure

- CEO
- 5 managers
- departments
- approximately 7 teams per manager
- team leaders

## Scope

- Organization database tables.
- Read API.
- Edit API.
- Validation.
- Editable visual hierarchy/table.
- Audit fields.

## Rule

Do not write organizational edits back to ServiceNow.

## Acceptance criteria

Users can edit manager/team/team-leader structure safely from the website.

---

# Phase 22 — Cross-Dashboard Analytics Enhancements

## Goal

Add high-value analytics discovered after the core data model is stable.

## Examples

- Services with unusually frequent activity.
- Teams with repeated delays.
- Change types associated with incidents.
- Problem clusters by service.
- Customer urgent-priority misuse trend.
- DCI instability vs reported problem timing.
- Big Project change volume over time.

## Rule

Do not add a graph simply because it is possible.

Each visualization must answer an operational question.

---

# Phase 23 — Production Hardening for Closed Network

## Goal

Prepare CloudVision for the intended company closed-network profile.

## Scope

- Remove accidental external dependencies.
- Local package/artifact deployment strategy.
- Enforce `DEPLOYMENT_PROFILE=company`.
- Internal LiteLLM hostname allowlist and external-AI denial.
- Company DNS / `NO_PROXY` / proxy-boundary handling as required.
- Company TLS/CA trust configuration without disabling certificate validation.
- Internal AI credential handling and rotation points.
- Local embedding-backend deployment/readiness for `Multilingual-e5-Large-Instruct`.
- AI gateway and embedding health/readiness checks.
- Timeouts, retry budgets, concurrency/rate-limit behavior.
- Security headers.
- RBAC/authentication integration point.
- Backup/restore.
- Database/vector indexes.
- Query performance.
- Log retention.
- Secret handling.
- Failure recovery documentation.

## Acceptance criteria

Core structured functionality works with public internet unavailable, and AI functionality uses only approved company-internal LLM endpoints plus the configured local embedding backend.

---

# Phase 24 — End-to-End Verification and Handover

## Goal

Verify the entire system as one product.

## End-to-end flows

1. ServiceNow record changes.
2. Incremental sync imports it.
3. Derived metrics recalculate.
4. Search index updates.
5. Calendar/dashboard reflects it.
6. AI can answer a question about it.
7. Provenance identifies the source.

## Index freshness scenarios

A moving database is where a RAG system goes quietly wrong, so these are
end-to-end requirements rather than unit concerns.

**A. Updated record.** Index a ServiceNow record; change a searchable field at
the source; sync; refresh the index; ask about it. The new value must be used,
and the obsolete representation must not be retrievable as current.

**B. New record.** Create a source record; sync; refresh; verify it becomes
searchable.

**C. Failed indexing.** Sync succeeds, embedding/indexing fails. The source
data stays current, the index work is marked failed, the next reconciliation
retries it, and no permanent knowledge gap remains.

**D. Non-semantic update.** `sys_updated_on` moves but the searchable document
hash is identical. No embedding call occurs.

**E. Embedding version change.** An index built under model/version A exists;
version B becomes active. A-vectors never enter B retrieval, and a controlled
rebuild is possible.

**F. WhatsApp projection replacement.** A newer import is selected as the
current projection. The previous projection stops being retrievable, and the
same real-world conversation is not returned twice.

**G. Failure during multi-chunk replacement.** A document producing several
chunks fails partway through re-embedding. Retrieval never sees a mixture of
old and new chunks, nor a gap; the previous representation stays current until
the replacement completes, and a retry converges without duplicating.

**H. Failed and concurrent cutover.** A generation activation fails partway.
The previous generation remains active and retrieval is unaffected; the failed
generation is not retrievable. Two concurrent rebuilds cannot both activate.

**I. Source commit during activation.** A record is committed after the
completeness count is taken and before the generation goes active. Activation
either includes it or refuses; the new active generation is never missing a
record that was current at the boundary it claims.

**J. Eligibility loss.** A record stops qualifying for the index without any
`sys_updated_on` change. Membership inventory finds it and its representation
is tombstoned; it stops being retrievable.

Also verify:

- WhatsApp duplicate prevention.
- WhatsApp correlation.
- Big Project page.
- Grafana DCI update.
- DCI topology.
- Organization edits.
- Time filters.
- Deployment-profile boundary tests.
- Development external-AI safeguards.
- Closed-network behavior.

## Final deliverables

- Complete automated test suite.
- Setup instructions.
- Operations runbook.
- Backup/restore instructions.
- Sync troubleshooting guide.
- Architecture diagram.
- Data dictionary.
- AI/RAG behavior guide.
- Security checklist.
- Release checklist.


---

# Phase 25 — Company Network & AI Platform Cutover

## Goal

Adapt the completed product to the exact company network, AI platform, security boundary, and production source instances without redesigning the application.

## Scope

- Validate the real internal LiteLLM base URL, authentication mechanism, TLS/CA chain, DNS, proxy/no-proxy behavior, and health contract.
- Validate the actual LiteLLM model aliases exposed for:
  - change classification (`qwen3.6-27B-FP8` intended)
  - Hebrew assistant/reasoning (`OpenAI gpt-oss--120b` intended)
- Validate the final company embedding model identity - the intended
  `Multilingual-e5-Large-Instruct` - its deployment contract, and its **actual
  embedding dimension**, discovered from the real backend rather than assumed.
- Benchmark the approved embedding backend on representative Hebrew/English
  operational retrieval, after the rebuild.
- Perform a **complete controlled re-embed** of all searchable material with
  the final backend as a new index generation, activate it only after
  reconciliation proves completeness, and validate index compatibility
  afterwards.
- Retain the previous generation until the new one is confirmed, so a failed
  cutover is a rollback rather than an outage.
- Confirm no development-era embedding space remains reachable by production
  retrieval, and that no orphaned representation survives the transition.
- Deliberately reclassify changes if the final classifier/model or prompt policy requires it.
- Re-run ServiceNow schema discovery against the company instance and review drift before any migration.
- Validate Grafana connectivity with company credentials/configuration.
- Replace development-only external AI settings with the company profile.
- Confirm public external AI and public web access are unavailable/unused.
- Execute closed-network end-to-end tests using approved real-company data only inside the company environment.
- Finalize operations/security runbooks with the exact company settings, while keeping secrets out of Git.

## Rules

- No automatic source-schema mutation.
- No automatic embedding/model migration without an explicit rebuild/reconciliation step.
- No production company data may be sent to the development external LiteLLM gateway.
- Model aliases, dimensions, URLs, CA paths, and authentication details are validated from the real company environment rather than guessed earlier.

## Acceptance criteria

- CloudVision operates end to end with public internet unavailable.
- LLM traffic goes only to the approved company-internal LiteLLM service.
- Embeddings are generated by the approved local company embedding backend.
- Search/RAG uses one coherent final embedding space, with no stale
  development vectors retrievable.
- Index freshness holds against live synchronisation: a record changed in the
  company instance is reflected in retrieval after the next sync and refresh.
- Classification and assistant model provenance reflect the actual company model aliases/versions.
- ServiceNow remains read-only.
- No secrets are committed.
- Full regression and closed-network E2E suites pass.

---

# Phases 18-20 Planning Amendment (2026-09-29)

**Status: PLANNED PRODUCT CONTRACT — documentation consolidation only.**

This amendment consolidates the final Phase 18 design package and the detailed
Phase 19/20 planning packages. It adds requirements and resolves obsolete
instructions while preserving every earlier phase record. It does not assert
that any of these three phases has been implemented, tested, source-verified,
reviewed, or accepted.

The original Phase 18, 19, and 20 sections remain above as planning history.
Where their earlier wording conflicts with this amendment, this amendment and
the named detailed packages control the relevant future work. Compatible
requirements remain in force, including read-only sources, cancellation
filtering, provenance, existing canonical identities, and the shared timezone
and half-open time contracts.

The paired project-level specification is `PROJECT_SPEC.md` §27. The roadmap
records ownership, sequence, deliverables, and gates; §27 records the consolidated
product and integration contract.

## A. Canonical phase packages and filename exception

The three packages below are the explicit naming exceptions for Phases 18–20
to the earlier generic Phase-15-onward `PHASE_<N>_PROMPT.*.md` convention. Keep
these already-agreed descriptive names. Do not create a competing second pair
of start files or rename historical packages.

| Phase | Implementation specification | Claude execution prompt |
| --- | --- | --- |
| 18 | `docs/phases/18/PHASE_18_ACTIVITY_COORDINATION.implementation.md` | `docs/phases/18/PHASE_18_ACTIVITY_COORDINATION.prompt.md` |
| 19 | `docs/phases/19/PHASE_19_DCI_GRAFANA.implementation.md` | `docs/phases/19/PHASE_19_DCI_GRAFANA.prompt.md` |
| 20 | `docs/phases/20/PHASE_20_DCI_TOPOLOGY.implementation.md` | `docs/phases/20/PHASE_20_DCI_TOPOLOGY.prompt.md` |

These are repository placement/reference contracts, not proof that the files
have already been copied into a particular checkout. Inspect the actual paths
at phase entry. The Phase 18 documents were authored before the latest root
documents were supplied; the source-field and compatibility clarifications
below bind that package where it calls for repository discovery.

The Phase 18 prompt's instruction to defer changes to these root documents
applied to the earlier authoring/implementation task. The owner subsequently
supplied these two files for this additive planning update. That authorization
does not authorize application implementation, phase closure, or unrelated
documentation rewrites in this update.

## B. Sequence, baseline, and implementation ownership

| Work | Entry condition | Owns | Does not own |
| --- | --- | --- | --- |
| Phase 18 | Verified accepted predecessor baseline and applicable stabilization changes in the actual checkout | Coordination page, range state, schedule rendering, read-only Change details and six related sections | Grafana ingestion, DCI health, DCI topology page |
| Phase 19 | Phase 18 accepted and included in the implementation base | Grafana source contract, adapter, DCI normalization/persistence/publication, freshness, health, history, read APIs | Final DCI topology UI, drawer, visual styling |
| Phase 20 | Phase 19 accepted and its actual API contract available | DCI topology, aggregate tiles, selected-pair drawer, historical charts, UI resilience/accessibility | Grafana authentication, source normalization, persistence, or a second health algorithm |

The older status summary contains historical NEXT/FINAL statements and later
stabilization narratives. This planning amendment does not infer current Git
integration or acceptance from document order. Verify branch, HEAD, relevant
accepted work, working-tree changes, and actual migrations before coding.

Phase 18 does not depend on Phase 19 or 20. Phase 20 cannot close a missing Phase
19 data contract by shipping production fixture data. Independent visual/unit
work can use explicitly synthetic fixtures, but source verification remains a
separate required evidence category.

Reuse the existing application, source adapters, authorization, scheduler, route
conventions, query library, chart library, modal primitives, and canonical
identity models. The known scheduler seam is `app.jobs.cloudvision_scheduler`;
the supplied Phase 17.1 record says its Grafana job exists but is honestly
disabled pending the real source contract. Phase 19 completes that domain path
rather than adding a separate daemon or pretending configuration alone is a
working importer.

## C. Phase 18 — final Activity Coordination scope

### C.1 Visual references

The five canonical files are under `docs/phases/18/`:

| Image | Required state / responsibility |
| --- | --- |
| `only_next_week.png` | Next week only; main shell, team-row timeline, compact bars |
| `nextWeek_next2Weeks_next3Weeks.png` | Next, +2, +3; continuous 21-date timeline and grouped week headers |
| `all_day.png` | Calendar day; daily time grid and team-colored cards |
| `all_month.png` | Calendar month; month matrix and compact activities |
| `open_record.png` | Centered Change Request modal and all six related sections |

Study each image directly. They are visual targets, with the explicitly
documented corrections for generated-image errors: invalid weekday/date
combinations, duplicate labels, contradictory selected controls, inaccurate
time geometry, and the older modal background shell. Data examples in images
are not real production records or proof of custom-field schema.

Two-week states and calendar-week mode are derived from the same timeline
renderer; no separate final reference image is required for those states.

### C.2 Final page layout and controls

- Existing CloudVision top navigation, dark navy global header, light content.
- Nearly full-width board; physical-left team-label gutter in week views.
- One compact page toolbar: relative-week presets physically left, date/range
  centered, day/week/month single-selection group physically right.
- No side navigation, reserved drawer column, added KPI strip, extra page-level
  filter row, or meeting approval workflow.
- The original Today/manual-date-picker/weekly-arrow toolbar is superseded by
  the final control contract. Small previous/next arrows around the center title
  are allowed in calendar day/week/month mode as specified in the package.
- Existing global header controls are distinct from page-level time controls.

Presets: `השבוע הנוכחי`, `שבוע הבא`, `שבוע +2`, `שבוע +3`.
Calendar modes: `יום`, `שבוע`, `חודש`.

Use one stable group order from the Phase 18 specification in every view. The
default is next week only unless a valid route state is restored. Selecting a
calendar mode clears all preset highlights; selecting a preset clears all
calendar-mode highlights.

### C.3 Consecutive-week selection

Represent selected offsets as one interval `[a,b]` within 0–3. Clicking an
adjacent unselected week extends the interval. Clicking a nonadjacent week
replaces it with that singleton; do not silently fill the gap.

Mandatory examples:

- `[1,2]` then `3` becomes `[1,2,3]`.
- `[2,3]` then `1` becomes `[1,2,3]`.
- `[2,3]` then `0` becomes `[0]`.
- `[0,1]` then `3` becomes `[3]`.

The detailed Phase 18 specification settles deselection defaults: selected
singleton stays selected; selected boundary shrinks a larger interval; selected
interior resets to that clicked singleton. Support all four consecutive weeks
as well as the supplied one-week and three-week states.

### C.4 Dates, geometry, color, and density

- Sunday-based weeks and configured application timezone; no browser-zone
  substitution.
- Chronological dates advance right to left. The earliest week is rightmost.
- Friday and Saturday remain real dates with half the weekday column width.
  Apply this to week, multiweek, and month views.
- Week/multiweek boards use date-scale bars with exact hours in labels. This
  supersedes the older hour-proportional horizontal weekly placement rule.
- Daily view uses truthful vertical start/end positions and separate horizontal
  columns for simultaneous activities. Preserve its physical-left time gutter.
- Month uses a real calendar and consistent multi-day segments across week rows.
- Team identity determines color. MongoDB 07:00–19:00 and PostgreSQL 10:00–16:00
  for Databases are separate overlapping cards in the same green palette.
- Ten activities in one day, ten simultaneous activities, and three overlapping
  activities for one team are distinct required cases. Ten is not a cap.
- Allocate lanes using painted footprints where labels/cards occupy more space
  than a time interval. No covering cards, arbitrary `+N more` limit for the
  required ten-activity case, or large manufactured blank bands.
- Multi-day activities span weekends and weeks; clipping changes their visual
  segment, not their canonical source schedule or identity.

The binding overlap test is half-open:

```text
activity.start < range.end AND activity.end > range.start
```

This replaces the old inclusive `<=`/`>=` weekly test. An event ending exactly
at midnight does not occupy the following date. Missing/invalid schedules must
not produce fabricated bars. DST days and date rollover must follow the detailed
package and existing application timezone contract.

### C.5 Existing Change source contract and cancellation

Preserve the accepted Change-specific `u_state` / `u_type` correction recorded
earlier in this roadmap. Do not fall back to built-in `state` / `type` for Change.
Use `start_date` and `end_date` for planned schedule after checking the actual
repository mapping. Keep `u_duration` / `db_duration` as the planned-duration
authority for metrics; calendar geometry does not redefine that metric.

The earlier cancellation requirement remains binding. Apply the existing
configurable cancellation policy on the verified Change lifecycle field. The
supplied accepted mapping identifies `u_state = 4` as cancelled; verify the
effective project configuration rather than introducing a second hardcoded
state ladder. Unknown/null states are not automatically cancelled.

Change `assignment_group` / `business_service` currently have a documented
display-value normalization contract. Reuse the existing resolution seam; do
not treat their stored display text as raw sys_ids or apply the other mirrors'
raw-reference assumptions. If a stronger identity is needed, discover it and
extend the read model narrowly rather than inventing identifiers or Phase 21
organization rows.

### C.6 Complete read-only Change modal

Every activity segment opens one centered modal, preserving the board state.
It contains the verified parent-form summary and narrative fields, a trusted
source-record link, and these six sections in order:

1. `u_list_activity_promotions`
2. `u_preliminary_actions_preparations`
3. `u_perform_change`
4. `u_roll_back`
5. `u_total_roll_back`
6. `u_risk_management`

The first four are full-width sections. Total rollback and risk management
share the last row on wide dialogs and stack on narrow layouts.

The existing reduced Change mirror is not assumed to contain the full form.
Verify each extra parent field, related table, parent relationship, column,
choice/reference display, duration representation, permission, and pagination
path. The image is not a dictionary. In particular, verify the canonical `u_user`
participant reference rather than restoring legacy `u_name` from the mockup.

Prefer an existing or narrowly added server-side read-detail path. If local
persistence is needed, use the established discovery/registry/sync framework and
an additive migration justified by the requirement. Do not restore all retired
Change mirror fields, bypass source access, or automatically index new form data
into RAG merely to render the modal.

Differentiate loaded-empty, partial, denied, failed, and unresolved sections.
One failing table must not blank the other five. All authorized rows must remain
accessible. ServiceNow stays GET-only; no source-side approvals or edits.

### C.7 Phase 18 acceptance additions

Required evidence includes:

- All preset transitions and exclusive mode selection.
- Correct 7/14/21/28-date ranges, RTL, weekend compression, timezone, and DST.
- Same-team overlaps, ten-activity and ten-simultaneous-activity fixtures.
- Multi-day/week/month spans, exact boundaries, and cancellation filtering.
- Complete parent-form mapping and all six related-section states.
- Source read authorization, completeness, race prevention, and link correctness.
- Actual screenshots compared against all five references, plus derived
  two-week/week and dense states.
- Explicit allowed visual corrections and remaining deviations.
- Separate implemented, fixture-verified, source-verified, and accepted results.

## D. Phase 19 — final Grafana DCI backend scope

### D.1 Existing model and source boundary

Reuse `dci_sites`, `dci_links`, and `dci_observations`. Do not create a parallel
`dci_lines` or `grafana_links` model. Inspect actual constraints and migrations
before extending the schema. Any new first-class metric/outage storage requires
source/query evidence and an additive migration.

Grafana or the configured supported datasource route is the operational
authority. The adapter owns source access/parsing; the domain layer owns
identity, family/status normalization, freshness, pair health, and publication.
Screenshots, WhatsApp, ServiceNow, and an LLM cannot establish DCI truth.

Discover exact query purposes, stable labels, endpoints, family encodings,
status encodings, timestamps, units, direction, metric scope, sampling cadence,
and historical availability. The demo dashboard is a discovery environment,
not a production schema, fixed identity list, or source of permanent constants.

### D.2 Sparse topology and safe absence

The sole advance topology expectation is exactly four active sites. Their
names and identities are source-driven. Four sites do not require six real
pairs. A pair exists only when the accepted source inventory establishes at
least one real circuit. Keep every parallel circuit as a separate link identity.

Canonicalize unordered pair identity so A↔B and B↔A share one pair, while
preserving directional metric semantics. A zero-line pair is absent, with no
edge, tile, DOWN state, or UNKNOWN placeholder.

An incomplete/failed poll does not prove zero lines or circuit deletion. Retain
the prior accepted inventory according to safe-publication rules and let its
status evidence become stale/UNKNOWN. Validate complete inventory before
publishing removals. A source count other than four is an explicit source/config
problem, not permission to fabricate missing sites or discard extra sites.

### D.3 State, freshness, and health precedence

Preserve storage/API mapping intentionally:

- Storage families: `data`, `OOB`; API families: `DATA`, `OOB`.
- Storage statuses: `up`, `down`, `unknown`; API: `UP`, `DOWN`, `UNKNOWN`.
- Family states: `UP`, `DOWN`, `PARTIAL`, `UNKNOWN`, `ABSENT`.
- Pair states: `HEALTHY`, `PARTIAL`, `CRITICAL`, `UNKNOWN`.

Unknown family encodings are mapping failures, not implicit DATA. Absent
families are not down. Missing status is not DOWN; stale UP is not current UP.
Keep sample time, ingestion time, freshness threshold/age, effective state,
and provenance distinguishable.

The detailed Phase 19 precedence is binding:

1. A complete present family proven entirely DOWN by fresh evidence establishes
   `CRITICAL`.
2. Otherwise, unresolved current evidence in a present family yields `UNKNOWN`.
3. Otherwise, a present mixed-UP/DOWN family yields `PARTIAL`.
4. Otherwise, every present family UP yields `HEALTHY`.

Both families absent means no pair, not a fifth health state. Missing optional
latency/throughput does not itself make status UNKNOWN. The full 5×5 family
matrix and the complete-family evidence condition are recorded in
`PROJECT_SPEC.md` §27.5.

### D.4 Publication, scheduler, history, and API handoff

- Persist observations idempotently; handle repeated, duplicate, renamed, and
  out-of-order source evidence without duplicate circuits or regressed current
  state.
- Publish a new current projection only after required validation succeeds.
  Failed/partial runs do not advance successful state or delete the prior
  accepted topology. Keep source failures isolated from ServiceNow and WhatsApp.
- Complete the existing Grafana scheduler domain job with bounded timeouts,
  retries, and one logical publication at a time; no new independent scheduler.
- Keep current topology separate from selected historical range.
- Bound history and point counts server-side; settle retention/downsampling
  and local-storage versus server-side source-query decisions with evidence.
- Preserve units, scope, direction, and aggregation. Null is unavailable, not
  zero; do not invent sum/average/utilization formulas.
- Derive confirmed outages/recoveries from adequate source transitions. Repeated
  DOWN samples do not create repeated outages; UNKNOWN gaps are not confirmed
  downtime or precise recovery timestamps.
- Deliver typed topology, pair-detail, history, and freshness/source-health
  contracts consumed by Phase 20. Existing route conventions take precedence
  over illustrative route names in planning files.
- Enforce same-snapshot count reconciliation: DATA + OOB = pair total; detail
  IDs/counts match summary; every endpoint belongs to a returned site; no
  reversed duplicate pairs.

Grafana credentials remain server-side; supported read queries may use the HTTP
method required by the query API, but no Grafana resource mutation is allowed.
Do not confuse a read-only datasource query that uses POST with a create/update
operation. Keep TLS verification and safe error redaction intact.

### D.5 Phase 19 acceptance additions

Prove arbitrary site/line names; sparse and full six-pair cases; multiple
circuits; DATA-only/OOB-only pairs; all health outcomes/precedence; staleness;
unknown type; site-count mismatch; duplicate/out-of-order ingestion; partial
polls; deletion versus missing data; bounded history; outage uncertainty; and
source-job isolation.

Reconcile source circuit identities to `dci_links`, topology counts, detail
rows, observations, family state, and aggregate state using authorized reads
when available. Record actual commands, migrations, diagnostics, and exact
live-verification limitations. A successful HTTP request or fixture suite alone
is not source acceptance.

## E. Phase 20 — final DCI topology and statistics scope

### E.1 Visual inputs and removed content

Required visual input names for execution:

- `docs/phases/20/PHASE_20_REFERENCE_OVERVIEW.png`
- `docs/phases/20/PHASE_20_REFERENCE_PAIR_DETAIL.png`

These expected references are named by the existing detailed DCI packages.
They were not supplied as image attachments in this root-document update;
their current bytes/placement must be checked at Phase 20 entry. Do not claim
visual acceptance from filenames or written descriptions alone.

Preserve the dark global navigation, bright content, Hebrew RTL, enlarged
topology, and historical charts below it. The removed total-capacity,
average-utilization, active-sites, active-links, average-latency, DCI-health,
link-summary, and active-alert blocks remain removed. Do not rename and restore
them as a new KPI row or side rail.

### E.2 Geometry, aggregate tiles, and selected-pair drawer

Use four deterministic visual slots for the four dynamic site identities.
Assign slots from a guaranteed stable backend order or stable identity, never
from array arrival order, display-name geography, or random graph layout.

Six geometric slot-pair templates are allowed; six data relationships are not
assumed. Render only API-returned pairs, one aggregate path/tile per pair. Test
both diagonals and the all-six-pair case for collision-free usable tiles,
including long names, resize, and drawer-open width. Do not hide real pairs to
fix geometry.

Whole-tile color follows the backend state: HEALTHY green, PARTIAL yellow,
CRITICAL red, UNKNOWN gray. Include text and keyboard semantics. Selection is
an additional outline/focus treatment and must not replace health color.

Clicking a tile opens a drawer on the physical right, with topology context
visible. This is intentionally different from Phase 18's centered activity
modal. The drawer uses dynamic site names and lists every real selected-pair
circuit grouped into DATA and OOB. Show explicit UP/DOWN/UNKNOWN, freshness,
and available measurements. An absent family is valid and is never styled as an
outage. The frontend does not rederive health or parse family from line names.

### E.3 Historical charts and state resilience

Use the accepted Phase 12 `{from,to,timezone}` control for historical charts.
Changing the historical range does not turn the current topology into a past
snapshot. Core charts are validated throughput, utilization, and latency;
failure/outage charts and additional production metrics require source support.

Use the existing query/chart libraries, bounded Phase 19 APIs, explicit units,
and distinct unsupported/empty/loading/error states. No frontend Grafana tokens,
raw datasource parsing, raw-history aggregation, or fabricated symmetry.

Handle selected-pair disappearance, invalid filter values, wrong-pair response
races, source failure, staleness, zero real pairs, and invalid site cardinality.
Do not display source failure as an empty healthy topology. Preserve supported
selection/range/scroll state through refresh; distinguish frontend cache age
from backend monitoring freshness.

### E.4 Phase 20 acceptance additions

Required evidence covers 0–6 real pairs, all six geometry templates, both
diagonals, deterministic slots, arbitrary/long/bidi names, whole-tile health,
physical-right drawer, complete DATA/OOB detail, race/disappearance handling,
history/current separation, truthful missing metrics, keyboard/focus behavior,
and responsive usability.

Compare actual running-page overview and selected-pair screenshots to both
references. Record frontend test/type/lint/format/build results and relevant
Phase 19 API regressions using actual repository commands. Separate synthetic
fixture validation from live Phase 19-backed validation. Preserve the packages'
no-commit/no-push rule unless the owner explicitly authorizes otherwise.

## F. Cross-phase acceptance and later-phase integration

| Boundary | Must remain true |
| --- | --- |
| Shared shell | One existing application; no duplicate navigation or global redesign |
| Time | Phase 18 has its own agreed controls; DCI history uses Phase 12's shared controls; both reuse configured timezone and half-open instants |
| Source facts | ServiceNow owns Change data; Grafana-derived data owns DCI; images/AI do not create operational facts |
| Detail interaction | Phase 18 centered modal; Phase 20 physical-right drawer |
| Source access | ServiceNow GET-only; Grafana read-only supported queries; credentials stay on server |
| Persistence | Reuse canonical models; minimal evidence-backed migrations; no destructive schema recreation |
| Acceptance | Planning, implementation, fixture evidence, source evidence, and acceptance are separate statuses |

Phase 24's existing end-to-end verification must additionally exercise the
accepted Phase 18 multi-view/detail flow and Phase 19→20 sparse-topology,
freshness, health, drawer, and history flow. Add these tests when the phases
exist; this documentation update does not claim they have run.

Phase 25's company cutover must revalidate the actual company ServiceNow detail
mapping and Grafana query/identity/unit/freshness contract. Demo source success
does not prove company-source compatibility. Keep the existing company-contained
AI and secret policies intact.

No earlier phase text, closure evidence, accepted behavior outside the stated
conflicts, or historical filename has been removed by this amendment.


---

## Amendment — The AI page: the `page-ai3.png` direction (2026-10-12)

**Owner decision.** The AI page's visual direction is replaced. The reference is now
`visual-references/page-ai3.png`: a conversation on a white working surface with a pale history
column, avatars, a pale question bubble, open answer text, boxed tables and sources, a row of example
pills, and one rounded composer. It supersedes the pink-to-indigo wallpaper of Phases 16.1
(`page-ai2.png`, built from gradients) and 17.1 (`new-background-ai.png`, the artwork itself), which
the owner's friends found hard to read and not attractive enough. Those phases' records are history
and are not rewritten; their references stay in `visual-references/` and no longer govern the page.

**What did not change.** The product shell and header, the history behaviour (open, search, rename,
delete in two steps), the conversation and persistence paths (`POST /ai/chat` is still the only way a
turn is taken), the source cards and their collapsed-by-default detail, Hebrew RTL, and the structure
the layout tests pin: the dock is a
sibling of the scrolling transcript, and the examples live in the dock. No backend contract changed
for the redesign.

The answer-rating backend and quality-control panel described in the original redesign were
removed on 2026-10-12 at the owner's request. Offline evaluation remains independent of them.

**What changed.**

- The page is one flat white surface. `.page--ai` no longer paints an image; the artwork is no longer
  bundled (the production bundle is about 1 MB smaller). The surface is held by assertions in
  `frontend/scripts/visual-parity-contract.mjs` rather than by comparison with a golden image: the
  new reference's pixels are content, and the part that is the design's decision is the surface under
  it.
- One stylesheet block ("The AI page" in `global.css`) replaces the three layers that had accumulated
  for it (base, Phase 15.2 additions, Phase 16.1/17.1 overrides).
- A turn is an avatar and its content: the question as a bubble with its time underneath, the answer
  signed "CloudVision AI" and set as open text. Type is sized for a working day (answer text 15px,
  lead line 18px, table names 14px bold) against the product's 12.8px root.
- The table shows the record's **name** in bold and no description; day and hour share a line, so
  ten rows fit a laptop screen. A name search marks the words it matched.
- Answers the database computed have their numbers set apart; a status breakdown is a row of labelled
  counts; notices are callouts with a drawing.
- The view follows the conversation: a new question is brought to the foot of the page, and an answer
  is read from its first line with its question above it.
- The empty page is a centred greeting with five example cards (the fifth, "מה זה Kubernetes?", is
  about the technology rather than the company's records); in a conversation they become a row of
  pills above the composer.
- The quality-control panel moved from the top of the conversation to the foot of the history column.
- The per-answer rating control is gone from the page: the "was this helpful" line, the five gold
  animated stars and the "add feedback on correctness" form were taken out at the owner's request
  the same day. Only what is seen was removed. The backend that stores a rating, the endpoint, the
  summary and the frontend client stay, because the review workflow (`cloudvision-evaluate`, the
  assistant hand-off) reads ratings - a reviewer, a person or Claude Code or Codex, records them through
  the API.

**Not built, deliberately.** The reference shows attach-files and options controls in the composer
(no server side exists for them) and a "clear history" button (the system is shared by every user and
has no user identity, so one click would delete everyone's conversations). Neither was added; a
control that does nothing, or that destroys others' work, is worse than none.

**Evidence.** `tests/AiPageDesign.test.tsx` (structure, states, follow-the-conversation, and a guard
that the wallpaper does not return), `tests/AnswerText.test.tsx`, the updated record-table, sidebar,
grouping and page tests; `npm run check:visual` against the new contract; the page inspected in real
Chrome at 1344x752 (the owner's laptop), 1920x1080, 1024x768, 820x1180 and 390x844.

## Amendment — The Tickets, Requests and Problems dashboards (2026-10-13)

**Owner decision.** The three dashboards behind `/statistics/incidents`, `/statistics/requests` and
`/statistics/problems` are redesigned to match `visual-references/dashboard-tickets.png`,
`dashboard-requests.png` and `dashboard-problems.png`, and are driven by real data. This amends the
metric sets of Phases 14, 15 and 16, whose records are history and are not rewritten. The Activities
(Changes) dashboard is unchanged: its page, endpoints and stylesheet were not touched, and a
before-and-after render of it differs only where the live counts moved.

**What replaced what.**

- **Status comes from the instance's custom `u_new_status` choice**, not from the native `state`.
  Tickets: new / awaiting caller / in progress / closed. Requests: open / awaiting caller / in
  progress / closed. Problems: investigating / resolved. The value is mirrored raw (migration `0038`);
  NULL is *unclassified*, a value outside the vocabulary is *unsupported* and kept verbatim, and the
  native `state` is never substituted for either. This supersedes the Phase 14, 15 and 16 decision to
  render `state` as a raw integer with a neutral label: the owner added the status field precisely so
  the dashboards could name what a ticket, request or problem is doing.
- **Impact.** Tickets read `incident.impact` directly (1 = High, 2 = Medium, 3 = Low in the
  instance, offered as High / Normal / Low). The instance's field has no Urgent choice, so Tickets
  offer no Urgent: it was reported to the owner rather than invented, and `priority`, `urgency` and
  any priority matrix play no part. Requests read the catalogue variable
  `is_an_urgent_production_issue` (true is Urgent, false is Normal, absent or unrecognisable is
  unclassified and belongs to neither), through `sc_item_option_mtom`, `sc_item_option` and
  `item_option_new`, GET only, in batches. Problems have no Impact filter: nothing on a problem
  says one, although the reference image draws a control there.
- **Three derived-fact tables** hold what ServiceNow does not: `incident_first_responses`,
  `request_item_variables` and `record_classifications` (see `DATABASE_MODEL.md` 4.6). A scheduled
  `record_facts` job fills them, reading ServiceNow only through the GET-only access policy and
  writing nothing to it; `python -m app.jobs.refresh_record_facts` runs the same steps once by hand.
  This supersedes the Phase 15 statement that request fulfilment, resource and project facts are
  not knowable from the mirror: they are now read from the form, and each value says where from.
- **Nine read-only endpoints** replace the page-by-page use of the earlier analytics endpoints
  (which remain, unused by these pages): `GET /api/analytics/incidents/{board,first-response,
  handling-duration}`, `/api/analytics/requests/{board,resources/{object_storage|block_storage|
  memory|cpu}}` and `/api/analytics/problems/{board,resolution-duration,investigation-duration,
  nature}`. Every one takes the shared time range and the team; the ticket and request ones take
  `impact`, and "all levels selected" sends no parameter.

**Rules that hold on every page.** One population per page: the records opened in the range,
narrowed by team and impact. A status is where a record is now, not a transition, so the rail is a
current distribution of that population. Shares are over the classified records; unclassified and
unsupported records are counted apart and said so under the rail, never folded into a segment.
Durations are never negative and zero is a valid value; a record that lacks what a duration needs
is *not measured* and the card says how many of how many were. Nothing is estimated by a model
except the nature of a problem, and that is stored apart, from a closed 13-value vocabulary, below
a confidence floor it is recorded and not used, and is never written to ServiceNow.

**Per page.**

- **Tickets** - rail `חדש / ממתין לפונה / בטיפול` and the circle `סה"כ נסגרו` (closed only);
  average handling time by team, for closed tickets, from opening to the recorded closure; average
  first response by team, from verified first answers in the customer-visible journal only; and the
  False Urgent card. **False Urgent is unavailable**: ServiceNow defines no authoritative rule for
  "marked urgent but was not", CloudVision does not guess one, and the card says so in words.
- **Requests** - the same rail, and exactly four chart-and-table cards: Block Storage, Object
  Storage, memory and vCPU, each the projects asking for the most. Quantities come from the form's
  variables or from the explicit resources block of the description, converted to one unit per
  resource and never summed across units.
- **Problems** - a two-segment rail with no total circle; average time to resolution (resolved
  problems) and average **age** in investigation (open problems, labelled as an age because it is
  still running); and `מהות התקלות לפי צוות`, the stacked chart of problem natures by team.

**Not built, or not as drawn.** The Problems Impact control (above). The reference's exact segment
colours are replaced by the owner's specified hex values (`#DC2626`, `#FACC15`, `#2563EB`,
`#22C55E`, `#F97316`), which differ from the image by a few shades. Resource quantities and
projects exist only for requests whose form or description carries them; the development instance
carries few, and the cards say how many requests were measured. First responses are likewise absent
on the development instance, so that card reads "measured 0 of N" until the journals have them.

**Evidence.** `backend/tests/schema/test_dashboards.py`, `test_record_facts.py`,
`test_new_status_sync.py` and `tests/services/record_facts/` (status mapping, unclassified and
unsupported, impact filters independently, the GET-only boundary, the closed vocabulary in the
database); the frontend page, format, validation, style and shared-component tests
(`IncidentsPage`, `RequestsPage`, `ProblemsPage`, `ImpactFilter`, `dashboardFormat`,
`dashboardValidate`, `dashboardStyles`, `sharedDashboardComponents`); `tsc -b`, `eslint`,
`npm run build`, `npm run check:visual`; the pages inspected in real Chrome at 1449x1086 and 900x1000
against the three reference images.

## Amendment — Status lists, the requester filter and False Urgent (2026-10-14)

**Owner decisions**, on the three dashboards of the amendment above and on Activities. They supersede
the points of that amendment named below; its records of what was built stay as history.

**Every shape of every status rail opens its records.** On Tickets, Requests, Problems *and
Activities*, a rail shape (an arrow, a circle, a Problems segment) that counts something is a button.
It opens a dialog - the same modal the coordination page opens an activity in, with the page behind it
inert - listing the records in that status, **ten to a page**, with arrows for the rest, exactly as the
assistant's record tables page. A shape that counts none is plain. The list is the shape's own
population: the server applies the page's range, team, Impact and requester to the stage, so the total
in the dialog is the number on the shape. New read-only endpoints,
`GET /api/analytics/{incidents,requests,problems}/status-records?status=...&offset=&limit=` and
`GET /api/analytics/changes/lifecycle/records?u_state=...` (named `status-records`, because
`/analytics/problems/records` is the older Phase 16 list). *This changes the Activities dashboard at
the owner's explicit request:* its strip's shapes were links to a ServiceNow list and are now these
buttons (each activity in the dialog still links to ServiceNow); nothing else on that page moved.

**Requests.** A new header field, **סוג פונה** (type of requester): *all*, *only the customers*,
*only the supporters*. A request is a supporter's when its assignment group's **parent** is the
`Compute-Switch-CTS` group (`SUPPORT_PARENT_GROUP_NAME`), a customer's when its group's parent is
anything else; `sys_user_group.parent` is mirrored for it (migration 0039). It narrows the rail, all
four cards and the list a shape opens. The CPU card is **CPU, in GB** (the earlier "vCPU" was a
misunderstanding), each of the four cards has an icon of its own (object storage, block storage,
memory, CPU), the charts are drawn as the Activities charts are (a 24px bar in a 42px row), and the
tables no longer cut anything short with dots: a heading that does not fit takes a second line and a
name wraps, and a status sits whole and centred in its cell.

**The urgent flag is a checkbox.** `is_an_urgent_production_issue` was a Yes/No variable and is now a
Checkbox, verified live. Checked is Urgent, unchecked is Normal; a missing answer is *not* read as
unchecked (a request made by script carries no answers), and no stored `false` exists on the
development instance, so Normal is empty there. A changed answer is noticed even when the request did
not change. Detail in `DATABASE_MODEL.md` 4.7.

**Filter fields.** Every field of the filter card is one width, the width the fullest of them needs
(the four-chip Impact on Tickets, the range select elsewhere), and each Impact level has its own
colour: Low green, Normal amber, High orange, Urgent red, on the chip and on the table's pill.
**Tickets now offer Urgent**; the instance's own `incident.impact` has only 1 High, 2 Medium, 3 Low,
so Urgent is the value the instance defines for it (`INCIDENT_IMPACT_URGENT_VALUE`) and, where it
defines none (the development instance), choosing only Urgent is an empty page - it is not inferred
from priority or urgency. This supersedes "Tickets offer no Urgent".

**False Urgent is now computed** (it was "unavailable"): the tickets that carry an SLA named
`FALSE_URGENT_SLA_NAME` (`Priority Critical - Iron Swords`) and whose Impact is not Urgent, by team, one ticket
counted once however many SLAs match; a bar opens that team's tickets. **There is no date
condition** - the owner confirmed the definition has none - so the page's range (on the ticket's
creation time) is the only time bound. It states when it cannot be computed (SLAs not read,
definition not found or ambiguous) and when it is partial. **What is missing to verify it against the
report:** the report itself was not on the development instance, whose SLA definitions are
`Priority 1`-`5`, `Network group resolution` and the like and have no `Priority Critical - Iron Swords`, so the card
says the definition was not found. The mechanism was verified on this instance by configuring another
definition: 16 tickets, equal to an independent count.

**Problems.** The two arrows run the way the process runs, right to left, from *investigation* to
*resolution*, and their points are shallower. The two tables write their dates without the year. Each
duration chart shows the five teams with the longest averages. The blank band below the last card (a
visually-hidden data table that a table's own `overflow` cannot clip, stretching the scroll area past
the background) is gone. **Assistant:** paging a record table the first time no longer collapses it
while the next page loads, which moved the reader to the top of the conversation.

**Follow-up, same day: why False Urgent said "definition not found".** `Priority Critical - Iron Swords` had been
created on the development instance after CloudVision last read the SLA definitions, which it did
once every six hours, and the one ticket carrying it had the SLA attached after it was read - an
attachment (`task_sla`) that does not change the ticket. Both are freshness faults, not query faults,
and are fixed (the definitions are read again while the wanted one is missing; new `task_sla` rows are
polled). The card now also distinguishes a read that failed (`sla_read_failed`, the instance could not
be reached) from one that was refused (`sla_read_forbidden`, the integration user cannot read the
tables) from a definition that is not there, names definitions that merely resemble the wanted one
without choosing any, and accepts the exact `sys_id` (`FALSE_URGENT_SLA_SYS_ID`) of the definition
for each environment. Verified live: 15 definitions, one `Priority Critical - Iron Swords`, one ticket (Network).
Also: a records dialog with one page (ten or fewer) shows no "shown 1-4 of 4", no arrows and no
"page 1 of 1", and the Problems nature chart wears the same animated AI badge as Activities.

**Round 4 (2026-10-14): the owner's updated ServiceNow fields, row details and bar drill-downs.**
*Data.* The incident, problem and request-item reads that already exist now also ask for the owner's
new fields - an edit of their field lists, nothing more; no read was added, removed or made more
frequent, and the ServiceNow connection is still GET-only (the inventory and the per-field mapping are
in [`servicenow/FIELD_MAPPING.md`](servicenow/FIELD_MAPPING.md), and a test pins the list of call
sites). Incidents: `u_project` (a reference: identity and display text arrive in the same response and
are both stored), `u_first_response_at`. Problems: `closed_at`. Request items: `u_project`, the four
resources `u_cpu`, `u_memory`, `u_object`, `u_block` (each its own column) and the catalogue variable
`variables.is_an_urgent_production_issue`, stored as the text it arrived as. Migration `0041`.
*Dashboards.* Tickets' time to first response is `u_first_response_at - opened_at` (valid,
non-negative pairs; zero counts; missing is no data) and the Tickets tables gain **Service** and
**Project**. Requests' resources and projects come from the request item's own columns, projects are
grouped by identity, the Urgent flag is normalised from the variable (explicit `false` stays false;
a variable that did not come back is unknown, never false) and **Normal now means every request that is
not Urgent**, unknown ones included. The Requests *date* column is the request's **opened** date: the
old "planned date" was read from a form field nobody ever mapped, so it was always empty.
*Details and drill-downs.* Clicking a table row opens the record in full
(`GET /api/analytics/{incidents,requests,problems}/record/{sys_id}`), and clicking a coloured bar on
any chart opens the records behind it, by the chart's own predicate so the totals agree:
`GET /api/analytics/{incidents,requests,problems}/bar-records` and
`GET /api/analytics/changes/completed/bar-records` (Activities: delay, overrun, type). All are
read-only and read the mirror only.
*Layout.* The filter card sizes each field to what it must show (the range and team selects, a
narrower two-level Impact, a wider four-chip Impact, narrower date fields) and the title's sentence
wraps, so a custom range's two date fields no longer push the card below the title at a 1462px
window. Every chart in the product draws its bars 18px in a 30px row, the Activities charts
included. The Tickets and Requests tables drop the year, write durations as whole days and hours
(`5 ימים 5 ש'`, `פחות משעה`) and, like the Activities tables, give every row one height with the name
(the widest column) cut with dots after its second line; Tickets gain **Service** and **Project**
columns; a closed table sits right under its chart instead of at the foot of the card. The Tickets
handling card and both Problems cards wear the clock icon of the first-response card, chart value
labels use the Hebrew geresh (`48 ש׳`) as the Activities charts do, and the Activities terminal circle
glows as the closed circle of the Tickets rail does.
*Transition.* Until the existing synchronisation has read an old record again, its new columns are
NULL; the first-response and resource cards then fall back to what the record-facts job had derived
(journal first response, form quantities), and the record's own value wins as soon as it exists.

**Round 5 (2026-10-15): alignment, record dialogs, the AI page in motion.** *Dashboards.* The two cards
of a row share their three rows (heading, chart, table) as a subgrid, so the tables' title bars are on
one line across the pair, open or closed. The dialog a rail shape opens is titled by a rounded badge
in the shape's own fill and ink (the Activities strip's stages too). Bars and stacked segments show a
pointer and brighten under it. A table row on the Activities dashboard opens the coordination page's
own record dialog, without the approval controls (`approval={false}`); so do the rows of the lists
the Activities strip and charts open. Counts of one are said in the singular ("the only request in
the range did not ask for ...").
*AI page.* The page opens as a reveal growing out of its header button, and the greeting assembles in
order; a question travels from where it was asked (a pressed card or pill morphs into the bubble, a
typed question lifts out of the bar with a short arc, a follow-up lifts quicker and flatter - the
measured rectangle of the source, `features/ai/motion.ts`); a conversation opened from the history
slides in from the history a turn at a time; the answer rises out of a blur and its mark spins in;
the wait has a shimmer. The history is the whole of it: it loads the next thirty conversations when
the end of the list is reached (409 on the development instance, 30 were shown).

**Round 6 (2026-10-15): SLA colouring, record details, the Problems rail, one header.**
*Tickets.* The first-response table colours each ticket by what its SLA allows - green within it,
yellow past its first time, red past its second - from the owner's table (Low 24/48 hours, Normal
12/24 hours, High 1/3 hours, Urgent 15/30 minutes, all plain elapsed time;
`services/dashboards/first_response_sla.py`, mirrored in `SLA_FIRST_RESPONSE` for the hint beside the
filter). A grey "?" beside the **SLA** filter's name (Tickets and Requests; Requests lists Normal and
Urgent) shows that table on hover or focus. The column that was called Impact is called **SLA** on
Tickets. *Requests.* A request is Urgent or Normal: what is not Urgent is shown as Normal (the lists
used to show a dash for an unread form), the team column of the four tables is now **Impact**, and the
rail and list say **נפתחו** / **נסגרו** (a single record's status pill keeps the singular).
*Problems.* The rail is two cards with a ring and a round marker between them - **עדיין בתחקור** and
**סה"כ נפתרו** - and the duration tables, chips and lists wear the investigation's orange; the
record's dialog shows the nature with the AI mark (never the words "ברירת מחדל", here or on an
activity). *Everywhere.* Every table lists up to ten records; a number column is a step smaller; the
sentence under a page title is one line; the Activities header has the Problems header's fields and
widths ("חודש אחרון" is still the last 30 days); the names on a chart's axis open what their bars do;
a bar's value reads the Hebrew way (`ימ׳ 7.3`) and is written in the bar's own unit; the record
dialogs no longer show *created* and *updated*. *Activities.* The two tables list only activities
that really were late or over (no 0.00 %, no 0 minutes, no dash) and are the same height whatever
the number of rows.

**Round 7 (2026-10-15): the hourly sync - one request per source table per round.** The cadence of
every ServiceNow reader (the mirror, the activity children, the record-facts feeds) is one setting,
`SERVICENOW_SYNC_INTERVAL_MINUTES`, now **60** (it was 10); the freshness limits follow (90 / 180
minutes). The mirror cycle asks each table for *everything changed since its stored position, up to the
round's own moment* in **one** request - no paging, no retry; the moment is written on both branches of
the `^NQ` query - and an answer that may be cut off (it fills `SERVICENOW_SYNC_STRICT_PAGE_LIMIT`, or the
instance's `X-Total-Count` says more) **blocks the table** (`blocked_capacity`): nothing written, the
position unchanged, no second request. Every attempt is counted per table at the transport, before it
leaves, and a second attempt at a table in a strict run is refused and counted
(`duplicate_request_prevented`). The extra requests the Transaction Log showed were not retries or a
second process: they were the record-facts job reading `task_sla`, `sc_item_option*`, `sys_user` and
`sys_journal_field` in lists of fifty tickets per request, up to 50 requests to one table in one run
(measured from the scheduler's log). Those seven tables are now read by **feeds** (migration `0042`:
`servicenow_feed_rows`, `servicenow_feed_baselines`; positions in the existing `sync_state`), once per
round, by time, and the first-response, SLA and request-variables steps are local joins over what the
feeds hold - built with no client. A feed with no baseline is not read; `python -m app.jobs.servicenow_feed
--bootstrap` writes one (no request) and says whether history is covered. The nightly deletion
inventory of the activity children is off by default (the business process deletes nothing). See
`docs/operations/HOURLY_SYNC.md` for the tables, the window, failures, bootstrap, rollback and what
remains (the activity-children parent refresh is still batched, and volume beyond one answer needs a
larger limit).

**Round 8 (2026-10-16): the schema registry, the variables plan, Urgent and the AI package.** The owner's instance and the development instance are two declared profiles of one file, `config/servicenow_schema.toml` (`company`, `pdi_demo`): sources, fields (typed column or `attributes`), choice lists with a severity `rank`, bindings, `show_when` conditions as data. The hourly plans are driven from it: the request variables are **one** dot-walked GET of `sc_item_option_mtom` into one table (`request_variables`; migration `0043`) - no copy of `sc_item_option` or `item_option_new`, no `sys_user` mirror -, the first answer to an **Urgent** ticket is found by reading its journal once per round and keeping only the result, and every table's request is claimed in a durable hourly slot (`servicenow_request_claims`) so a restart or a second worker cannot ask again - the activity-children job's six detection streams and its files list included, each now one strict request (no second page, no retry) per slot. Migration `0044` removes the local copies the earlier design staged. In the company's profile Urgent is impact `4` (the order of severity is the registry's `rank`, not the number), environment `2` is Production, problem states `101` and `102` are both "בתחקור" and a problem's description is `u_internal_info`, and request states `4` and `5` are stored and shown nowhere. False Urgent gained the environment condition (an AND on the existing definition; an unknown environment is counted apart); the SLA pull stays off, so the card reports `sla_source_off`. The record dialogs are rendered from the registry (typed formatters, `show_when`, a field that is not bound is listed as such). The assistant reads the same registry: a closed query language (`query_ir`: equals, in, starts_with, ends_with, contains, not_contains, is_empty, gt, lt, all, any) is validated against it and compiled to parameterised SQL, "או" keeps its group, "רק Urgent" is impact `4`, time is resolved in code in `Asia/Jerusalem` (Sunday weeks, half-open ranges, hours of a day, overlap, DST), and the 55 general technology articles were retired from the pack, the index and the prompts (`knowledge-packs/RETIRED.md`); `knowledge-packs/ai_knowledge/` teaches the model the company's schema, the answer contract and nature classification. See `docs/operations/HOURLY_SYNC.md`, `docs/servicenow/FIELD_CATALOG.md` (generated) and `docs/operations/OFFLINE_KNOWLEDGE.md`.

**Round 9 (2026-10-23): a search bar on every page with records, the SLA definition by id, and the zone of the query text.** *Search.* The header carries a search bar on the four pages that have records of their own (Tickets, Requests, Problems, Activities). Clicking it opens the page's whole list - no range, no filter - in the same records dialog the numbers on the page open, with a box above the table: the words typed narrow the list, every word must be found in the record (its number, title, project, the *name* of its service or team, the words of its status, or its SLA). The columns are the page's own table columns and never the description. A row opens the record in full with a way back to the list. The endpoints are `GET /api/analytics/incidents/search-records`, `/api/analytics/requests/search-records`, `/api/analytics/problems/search-records` and `/api/analytics/changes/search-records`, each with `q`, `offset` and `limit` (PostgreSQL only; the Activities one lists the lifecycle strip's statuses, Canceled stays off). The assistant, the DCI lines and the Big Project have no list of their own and show no bar; the Activity Coordination page keeps its own full-text search. A record list's `state_value` (an activity's `u_state`) is now accepted when it is negative, which the Activities lifecycle statuses are. *SLA definition.* With `FALSE_URGENT_SLA_SYS_ID` set, `contract_sla` is not read at all: the round does not build its plan, `sla_matches` writes the one definition from the settings, and the step needs no `contract_sla` baseline (one request an hour less; `HOURLY_SYNC.md`). *Time zone of the query text.* `SERVICENOW_QUERY_LITERAL_ZONE` stays `UTC` and is now written, with its reason, in `.env`: the incident edited at 23:46:39 UTC on 2026-10-22 was found by the next hourly window written in UTC, which a window written in Los Angeles time (seven hours behind) would have skipped. Every request of the hourly round - including `task_sla`, `sys_user`, `sys_journal_field` and `sys_attachment` - carries a bounded query (a window by `sys_updated_on`, or an id list); the log line says so (`sn_query_shape`), and a quiet table answers with a few bytes.

**Round 9, second part (2026-10-23): one search bar everywhere, one address format, one default range, text written the way it reads.** *Search.* The bar is on every page (it says `חיפוש רשומות בServiceNow`, and on the Activities, Tickets, Requests and Problems pages `חיפוש <that page's records> בServiceNow`); the dialog it opens has four icon buttons in its header, in the order of the Cloud Statistics menu (the marks are in `frontend/src/features/search/searchIcons.tsx`), and one fixed size whichever list is showing. *Header order.* In every record dialog the rightmost thing of the header is the way out: the close button, or - when the dialog was opened from a list - the way back to it, and then there is no close button (Escape still closes). *Text direction.* Free text (a title, a team, a service, a project, a file name) is written by its script, not by its first letter (`frontend/src/components/bidi.ts`): any Hebrew in it - `Volume אינו מתחבר ל-Virtual Machine - פרויקט Nova` - and it is right to left as the page is; Latin letters and no Hebrew and it is left to right from its first character, so a name too long for its cell loses its end and never its beginning. `dir="auto"` is no longer used for data. *Address.* The Activities dashboard keeps its range where the others keep theirs, `/statistics/changes?range=last-week` (the old `/statistics/changes/last-week` still opens and is replaced by it, keeping the team and the dates); all four dashboards write `range` first, then their other parameters. *Default.* Every time filter opens on the last week (`DEFAULT_PRESET`): the shared range the four dashboards open on, and the DCI page's own selection.

**Round 9, third part (2026-10-23): a read that reached the end of its window closes it; the ticket lists have the project; the precedents.** *Windows.* The owner fetched a round's URL after a round in which nothing had changed and still got rows. The cause was not a time zone: a table's next window started at its newest row minus the overlap, so a quiet table was handed that row back every round, for as long as it stayed quiet (the same three `sys_user_group` rows, the one `problem` row). A walk that reaches the end of its window - every page, no cut-off answer - now moves the position to the newest closed second of the window (`closed_through(sync_to, clock skew)`; never `sync_to`), in the mirror and in the activity children's streams (the last page closes the window in the transaction that writes its rows, so rows and position still commit together; an answer with no rows moves the position alone) (the feeds always did it for an empty answer). The next read starts at `closed - SERVICENOW_SYNC_OVERLAP_SECONDS`, so a table nobody touched answers with nothing; a row edited in the last overlap seconds before a round comes back once. The owner's `.env` sets the overlap to 60 seconds (the code default is still 300). What a round still returns by design: SLA rows that tick (`task_sla`), the journal of the Urgent tickets still waiting for a first answer, and the attachment list of the files window (a file's absence is how its removal is noticed). *Time zone of the query text, measured.* The canary (one GET, 2026-10-23 05:06 UTC) answered `literal_is_utc`: the instance reads the text of `sysparm_query` as UTC for the API account, whose display zone is Los Angeles; writing the text in Los Angeles time would put every window seven hours in the past (`docs/operations/TIME_ZONES.md`). *Lists.* Every list of tickets - a stage of the rail, a bar of a chart - has the project column, after the team (`recordLists.ts`). *Precedents.* The similar activities of a record no longer name the team, and show their date as a strong blue chip. *Search.* The title of the Activities, Tickets, Requests and Problems pages is the way into the search on that page's records: a click on the word opens "חיפוש <records> בServiceNow" (the dialog is mounted once, by `PageSearchProvider` in the shell; the bar and the titles open it). The search dialog keeps its size (84 rem).

**Round 10 (2026-10-27): the AI page speaks the words and colours of the Cloud Statistics pages; the header's search is a real filter; every fault and activity can have a nature.** *Status.* A status in an AI table is called what the Cloud Statistics page of that record calls it (`TICKET_STAGES`, `PROBLEM_STAGES`, `REQUEST_STAGES` in `dashboards/vocabulary.py`; an activity keeps its `u_state` ladder), by one function, `record_tables.status_of`: states that share a word are one word (a ticket Resolved and Closed are both `נסגר`), and a row carries `state_label` and `state_key` (the stage), from which the page takes the colour of the page's own pill. *Chips.* Under every table of records the breakdown by status is a row of coloured chips (`groups` of the group-count evidence); a click opens the records *of the answer* with that status, in the Cloud Statistics list's columns (`GET .../sources/{id}/rows?offset=&states=`; `states` can only narrow the stored query, never widen it). A click on a row opens the record in its own dialog (`ShellRecord` draws it on pages that do not own the kind). *Tables.* Columns in the pages' order (number, name, status, team, service, ...), the date column is `נפתח בתאריך`, a problem's opened date is the Problems page's (`dashboards.problems.OPENED`: the fault's start, else the record's opening), the text is a little smaller, and the rows enter once - in the answer just written, not from the history and not when paging (`data-enter`). *Windows.* `מ-17.10` is *from* that date *to today* (`time_ranges._FROM_DATE`), worded `מ-17/10/2026 ועד היום`; `ב-17.10` is still that day. *Search.* The four icon buttons of the dialog's header became four labelled tabs (this supersedes the icon buttons of Round 9), and the list has a deep filter and a sort: `filters` (a JSON list of field, operator, values), `match` (`all`/`any`) and `sort` (`field:asc`/`field:desc`) on the four `search-records` endpoints, and, to tell the screen which fields, which conditions and which choices a page has, `GET /api/analytics/incidents/search-fields`, `/api/analytics/requests/search-fields`, `/api/analytics/problems/search-fields` and `/api/analytics/changes/search-fields` (`dashboards/search_filters.py`: a closed language of text, choice and date fields, a status chosen by its stage, whole local days; a condition the list cannot do is a 422 with a sentence for the person). A click on a column heading orders by it, ascending, descending, off. *Header.* `Sights`, with a small link mark, after DCI. The address is the backend setting `SIGHTS_URL`, served by `/api/ui-config`: an address written in the frontend would break the offline gates (`test_frontend_has_no_external_assets`, `offline-scan.mjs`). *Activity page.* More room above the procedure's rule; in the lists of similar activities and faults a hovered record is lit as a whole. *Nature.* `knowledge-packs/ai_knowledge/classification/how_to_decide.md` says how a model decides the nature of a fault (13 keys) and of an activity (7 types), with synthetic examples for every value and a test that keeps the guide, the examples and the vocabularies in step; `docs/operations/NATURE_FIRST_CONNECTION.md` is the runbook for the day a model is connected. `refresh_record_facts --only problem_nature --drain` repeats the step until no fault is owed an answer (a pass asks about at most two hundred). By the ChangeForge specification an activity loaded before it is never offered to the model; `classify_changes --include-baseline` is the operator's explicit way to classify that history too, and without it nothing changed.

**Round 11 (2026-10-28): the exact request last sent to ServiceNow, table by table.** In the knowledge sources popup the ServiceNow card has a second mark, beside the link to the instance, that opens a window listing every table the regular pull reads and, for each, the address of the last GET that left for it - written the way the instance's own transaction log writes it (`>=`, `^`, a space between the date and the time), so it can be copied into a browser or an API client unchanged and compared with what the instance answers (`{"result": []}` is a quiet window). Each line has a button that opens the whole address, and a copy button; it also says when the request left, the HTTP status (or the class of the error), and how many rows the answer held (an empty answer is told apart from a non-empty one). *Where it comes from.* The dispatch gate - the one place every GET passes (`app/services/sync/dispatch_gate.py`) - replaces the table's row in `servicenow_last_requests` (migration `0054`) in the transaction that admits the request, in a savepoint, so a failure to write it loses that record and never stops the request; the end of the request fills in the status or the error class, and the client adds the number of rows of the answer. One row per `(instance, table)`: it never grows, and no request is added. Only the regular pull is kept (`access.REGULAR_PURPOSES`): a tool's read, a request with no purpose, a file's bytes and a request the budget refused never replace a table's row. The window lists a table asked in the last two weeks even before its address is stored (the round after an upgrade has not run). *Endpoint.* `GET /api/servicenow/queries` (database only; it contacts nothing); the address is the one thing this endpoint publishes that `GET /api/knowledge/sources` does not, by the owner's request, and no credential can be in it (the header is not part of an address, and a `user:password@` is dropped before the address is stored). Migration `0054` is applied to the databases of this checkout; a checkout that lacks the revision cannot start against a database that has it. *Second part (same day).* A table asked in the last three days (no longer two weeks: `contract_sla`, switched off on 2026-10-23, is not listed) with no stored address yet shows what the evidence table knows of its last request - when, the HTTP status, which execution - instead of a promise; the response carries `next_round_at` (the next point of the schedule's grid) and the window says when the next round starts; a request sent by a command, or at the scheduler's start-up, is marked `ידני` / `בעליית המערכת`, because its address is not the round's own. To ask again inside a slot, whose budget the round spends when it starts, `scripts/rehearsal-sync-now.ps1 -Unbudgeted` runs the two commands that may read outside the budget (`servicenow_sync --once --unbudgeted`, `activity_children_sync --cycle`) against the 5273 database and refuses the development one; the feeds have no such command (`docs/operations/HOURLY_SYNC.md`, 6.2). *Third part (same day).* **The output.** Each table's row has a **הצג output** button that shows what the instance answered to that request - the empty `{"result": []}` or the records - pretty-printed, with a copy button. The answer is kept on the same row (migration `0055`: `output_json`, `output_bytes`, `output_omitted`, and `output_dispatch_id` - the request the answer is the answer of, so that an older writer replacing the row during a rolling restart cannot leave its answer beside another request's address): the body itself, byte for byte, when it fits `SERVICENOW_LAST_ANSWER_BYTES` (default 200000 per table, `0` keeps none), else its first records as valid JSON and the number left out; it is written by the gate's `note_rows` once the client has read the answer, only for a request the gate keeps (a tool's read never builds it), and a request that ended without an answer keeps none. The list says only `has_output`; the answer is read one table at a time by `GET /api/servicenow/queries/{table}/output` (`404` for a table with no stored request or a name that cannot be a table; `output: null` for an answer that was not kept). *Labels.* Every request of the pull is labelled `פיד שעתי` - the three internal reasons (`delta_scan`, `feed_sync`, `files_window_list`) are in the tooltip, not three labels - and `ידני` / `בעליית המערכת` still mark a request that was not the schedule's own. *Facts.* The time, the status and the count at the top of each row are larger, bolder and in solid colour.

**Round 12 (2026-11-02): one hour in both systems, weekdays in a question, stepping through a list, an address for every chat.** *Time.* The owner set the ServiceNow instance and the API account to Israel time and asked that nothing correct the difference between California and Israel any more. The code had no such correction: an instant is stored as UTC (the `value` side of `display_value=all`, never the display text), shown in `APP_TIMEZONE` with an explicit zone, and written in a query as UTC text. What said Los Angeles was the `SERVICENOW_TIMEZONE` default (a display setting), the tests and the docs; all four zone settings default to `Asia/Jerusalem` now (`config.py`, `.env.example`). `tests/servicenow/test_timebase.py` (Z01-Z26) pins one hour in both systems - including a simulation of the instance's screen every 37 minutes around both Israeli clock changes against the activity record's conversion, and a guard that no module names a zone but UTC and `Asia/Jerusalem`. The reply's `Date` header (the instance's own clock, GMT) is kept on every answer (`ServiceNowClient.server_date`, log field `sn_server_date`). `python -m app.jobs.servicenow_time_report` - read-only, no request - puts the clock of the machine beside the database's and judges the instance from the answers the hourly rounds already kept (`servicenow_last_requests`): whether its screen text equals each stored instant rendered in the configured account zone, and whether every returned row sits inside the window the query text names (`services/servicenow/time_evidence.py`); the doctor's `time` group says the same (a window read in another zone is a FAIL). The text of a query **stays UTC**: the round of 12:06 UTC returned nine incidents edited at 11:34 UTC for a window written as UTC text (`11:05:09 .. 12:06:11`) - read as Israel time the window would have been `09:05:09 .. 10:06:11` UTC and none of them would have come back - and its 27 date-times carry the Israeli screen's own offsets (`+02:00` today, `+03:00` for the September and early-October instants), the machine and the database reading `14:06:50` in Israel 0.1 s apart. Writing Israel's clock there would put the window two hours (three in summer) in the future of what the instance reads - it would return nothing, and what changed afterwards would never be asked for - and it would have to refuse the repeated and the missing hour twice a year. The canary also compares every date-time of its answer with the configured zone (so a zone that agrees in summer and not in winter is caught), may ask for the newest mirrored row in the same read, and prints the instance's clock beside ours; it still needs a table's slot unclaimed, which the schedule claims at HH:06:11, so the report is the proof that costs nothing. See `docs/operations/TIME_ZONES.md`. *Weekdays.* "ביום שלישי" was read as "יום" - today - and a span written with weekdays lost its second half: "משלישי שעבר עד היום" answered about today alone and "של שבוע שעבר עד יום שלישי" about the whole previous week. `time_ranges._weekday_window` reads weekday names (Hebrew, Sunday first, with `יום`, an attached preposition or a qualifier; and English): "שעבר/האחרון" is the nearest one before today, "הקרוב/הבא" the nearest after it, an unqualified one the nearest on or before today (on or after it for a planned-start axis); with a calendar week in the sentence the weekdays are that week's ("שבוע שעבר עד יום שלישי" is that Sunday through the end of that Tuesday); "מ…" with no end runs to now; a weekday with no direction ("עד יום שלישי"), two separate days, or a start that has not come are refused (a clarification), never guessed. The day that was found is in the label ("מיום שלישי 27/10/2026 ועד היום") and in the sources panel. `tests/services/assistant/test_weekday_ranges.py`. *Stepping.* A record opened from a list of more than one has the Activities dialog's two side arrows and "3 / 17": the right one goes to the previous record, the left one to the next (the keyboard's right and left arrows do the same), and "back to the list" is still one press because stepping *replaces* the open record in the address. A list says what it holds with `useRegisterRecordSequence` (`recordSequence.ts`): the records behind a bar and a search (`RecordsDialog`), the tables of an answer (`RecordResultsTable`), the top tables of the dashboards (`RankingTable`, `TopSection`); a list that shows a page of ten steps across its boundary - the arrow at the last record asks the list for the next page and its first record opens when it is there - and when the same record is in two lists the arrows follow the one it was opened from. While stepping nothing about the dialog moves: `data-record-paging` on the page removes every entrance inside the dialogs (`motion.css`) until the last record is closed, so the next dialog opens the way every dialog does. `tests/RecordStepping.test.tsx`. *Chats.* Every conversation in the history has an address, `/ai/<id>` (`/ai` is the new chat): the history rows are links, a link opens the conversation, a first question moves `/ai` to `/ai/<id>` by replacing the entry, and `/ai/abc` is the new chat. *Small.* The overrun note ("פי 157 מהמתוכנן") stands beside its chip, to the left of it, instead of under it; the chat history runs to the bottom of the screen (the strip it kept clear for a control that moved to the header is gone); a feed label that the queries window had lost is back; the instants the AI page writes from the system - a source's last sync, a request's time in the queries window, a source card's time - are in the application's zone (`useAppTimeZone`, which reads the configuration the shell already loaded and asks for nothing), not the zone of the reader's workstation; the history's day headings stay the reader's own, as `features/ai/grouping.ts` documents.

**Round 13 (2026-11-03): wider and calmer dialogs, phones, one hour of requests, `variables.*`, an AND/OR filter, a smarter AI table.** *Dialogs.* Every records list is wider with larger readable text that fits the whole table and is **one height whatever the number of rows** (a page of fewer than ten keeps the room of ten); the record dialog of a ticket, request, problem or activity is as wide as the list and taller (`--records-dialog-width`, `--record-zoom`). With the mouse outside a dialog the wheel no longer scrolls the page behind it (`html.modal-open` and the counter in `ModalDialog`), and a record opened from a list - which has a way back and no close button - is left by a press beside it exactly as by the button back (`ModalDialog` `onOutsidePress`); the dialog that is returned to, the list or the record before it, is put back without an entrance (`dialogReturn`, the class `modal-overlay--silent`: no animation on it for as long as it is open), while a dialog opened from it is opened as any is. A record opened from the page has a close button, and a press beside it closes it. In an activity's exceptions the heading `איחורים וחריגות` is centred in red, "הפרש התחלה" and "בזמן" stand on one baseline and "בזמן" is green and quiet. The "פירוט מקורות לבדיקה" note under an answer is smaller and almost faint. *Phones.* `frontend/src/styles/mobile.css` makes every page usable at any phone width (390, 360 and 320 measured: no horizontal scroll); a table of records is a list of cards (`data-label` on every cell), the navigation scrolls its active link into view, the DCI topology opens as its list; the desktop layout is unchanged (layout fingerprints, before and after). *ServiceNow requests.* Every request of the round was audited for the validity of its `sys_updated_on` window (`docs/operations/HOURLY_SYNC.md`): each table asks for what changed in the last hour plus the overlap, the first-answer journal is windowed, and `servicenow_time_report` and the doctor prove from the answers already kept that the clocks agree. *Requests: `variables.*`.* The cluster is the catalogue variable `variables.cluster` (registry field, `request.cluster`, migration `0056`); the requester's name and phone are `variables.requested_for.name` and `.mobile_phone`. The Requests page filters by cluster (`?cluster=<name>`, in the address with every other filter; a name nobody carries is kept and said), every requests table and list has a "קלאסטר" column (the four cards, the lists a rail shape or a bar opens, the search list, the AI table), the request dialog has a cluster card beside the project, and the section "שדות הטופס" is gone: the form's other answers are cards of "פרטים", and the four "Additional Amount of …" budget questions are not drawn (they are the resources' cards). `GET /api/analytics/requests/clusters` lists the names with their counts. *Advanced filter.* The deep filter of the search lists has ServiceNow's own logic: each condition says how it joins the one above it - `and` (`^`), `or` (`^OR`, an alternative of the condition above it: `A, B, C(or)` is A and (B or C)) or `new` (`^NQ`, a new set of criteria: (A and B) or (C and D)); `join` is a key of every condition of `filters`, `match` only fills the joins a request does not name, and a condition the list cannot say is refused wherever it stands (`search_filters.criteria`, `tests/schema/test_search_filters.py`). The builder has a join choice on every row, the buttons "+ הוספת תנאי / חלופה (או) / קבוצה חדשה (או)", a reading of the filter in words with its brackets, chips joined by "וגם"/"או" and a dashed rule between groups; taking a row out never changes what the others mean (`removeAt`). *AI.* A person may ask a table for columns ("עם עמודה של מהות וסיום מתוכנן": a closed catalogue per table, at most three, the sentence about them written by the code, kept by "תראה לי עוד"); a question about one field of a record in focus is answered with that field before the card ("מתי היא אמורה להתחיל ולהסתיים?", "באיזה שירות?", "מה המהות שלה?"); the pronoun tail of "עליה" is no longer a service, "באיזה שירות" is no longer a service named by the next word, and "להסתיים" is no longer an outcome report; the general-knowledge route (`AI_ASSISTANT_GENERAL_EXPLANATIONS_ENABLED`) is on by default. See `docs/operations/AI_ASSISTANT.md` 11.2ב and `knowledge-packs/ai_knowledge/behavior/table_formats.md`.


**Round 14 (2026-11-04): the activity record's section "מהות הפעילות", two lists and an area from ServiceNow, the files note in the hero's corner.** *Record dialog.* The nature and "were there similar activities in the last two months?" are a section of their own, "מהות הפעילות", in the format of the problem dialog's "מהות התקלה" (a heading, the two answers side by side, the precedents' table under them), above the rule of "נוהל מתח". Where they stood among the facts are now two new Change fields: "השפעה ייחודית" (`u_operational_impact_selectbox`, a glide list of the field's own twelve choices - 999 "אין השפעה" and 2 to 12) and "אתרים מושפעים" (`u_affected_sites`, a glide list of `cmdb_ci_datacenter`). Each list's members are written after a comma and a space, and a site is never written with the word Region ("Region Eyal" is "Eyal"). The area (`u_merhav`) is a chip on the right of the position counter in the header: grey in a grey frame for "נוק האוט הממשלתי", red in a red frame for any other value, none when the activity has no area. "אין קבצים מצורפים" is a smaller chip in the left corner of the hero. *Data.* The three fields ride the one `change_request` read: `sysparm_display_value=all` carries a list's raw values and its display text together, so the datacenter table is never imported and no request is added. The mirror's thirteen typed columns stay an exhaustive contract, so the three are registry `attributes` of the code-managed `change_request` source (new: a code-managed source may declare `attributes` fields, and only those), kept in `change_request.attributes` (migration 0057, one JSONB column). A Change already mirrored holds `{}` until ServiceNow sends it again or the initial import is run with `--refresh-existing`; the registry is cached per process, so the scheduler and the API need a restart. The demo instance gets the fields from one background script run twice (schema, then example data).

**Round 15 (2026-11-06): the requests name no list of everything, no limit and no creation-date floor; the files follow the activities the round pulled; the pull survives a sleep; the queries window shows every address in full and says its window in Israel's clock; the Big Project list opens its activities.** *Requests.* No request names `sysparm_limit` any more: the instance answers with its own default page (10 000 rows) and the answer is judged against that (`completeness.SERVER_DEFAULT_LIMIT`; `SERVICENOW_SYNC_STRICT_PAGE_LIMIT` now defaults to 10 000 and is never sent). The `request_item.sys_created_on>=2026-01-01 00:00:00` cut-off of the request-variables read is gone (`scope_since_baseline` removed from the registry): a request created long ago whose answer moved in the window is read like any other. *No list of every id.* **Files**: the one `sys_attachment` request has two branches - all the files of the activities the Change mirror pulled since the last complete read (their ids, read from the mirror between two positions, `sys_attachment#activities` and `sys_attachment#files` in `sync_state`, moved only with a complete applied answer; at most `activity_files_window_max_activities`, the oldest first, the position stopping at the last one named) and the files changed on the attachment table's own clock - so an hour with nothing pulled names no activity at all; a deleted file is noticed when its activity next moves. **Journal** (`sys_journal_field`): the journal's own window since the oldest look, naming no ticket, plus the ids of only the tickets never read whole (or last looked at more than `window_max_hours`, 48, ago). **Users** (`sys_user`): every user edited since the oldest check, naming nobody - the plan keeps the ones a record points at - plus the ids of only the users new to the database. `task_sla` was already a window. *Sleep.* The scheduler already fired late jobs once; now a heartbeat on the wall clock notices a resume (`ResumeWatch`: drops the pooled connections and wakes the schedule), and a ServiceNow round first waits up to two minutes for the database to answer and the instance's host to accept a TCP connection - a round that cannot does not start and so spends nothing of the slot's budget, and is tried again two minutes later (at most 30 times in a row). Evidence from the log: the machine slept from 02:07 to 13:50 UTC and the round that ran on waking read the whole gap, all six tables ok. The new watch was then seen at work the same evening: `cloudvision_scheduler_resumed | away_seconds=2058` at 17:33:02 UTC, and the round of the 17:06 slot ran at once (16 tables, every one `200`). *Time.* The text of a window stays UTC - measured again, 36 rows inside, 0 outside - and each address in the "GET requests" window now has the same window said in Israel's clock under it. *Queries window.* A button shows every address in full (and collapses them); a row touched by hand follows the next press. *Big Project.* A row of the activity list opens the activity (the coordination page's dialog, the arrows, `?activity=` in the address). *Company names.* A related table's kept columns take the company's spelling where the instance has it (`u_cases_responses` for the demonstration's misspelled twin, `u_comments` likewise): `SectionSpec.renames`; the stored mapping changes at the next `activity_children_sync --discover --accept`.
*People, 2026-11-06 (same day, a second ask).* The owner approved dropping `sys_user` altogether: the incident's request already dot-walks `caller_id.name` and `caller_id.mobile_phone`, a request's `variables.requested_for.name` and `.mobile_phone`, an activity's participants arrive with the `u_user` display name and their own `u_number_mobile`, and nothing displayed a participant's `servicenow_users` row. So `[sources.sys_user]` is `enabled = false` (an hour is 16 GETs), the dialogs show the record's snapshot (`contacts.contact(..., people_read=False)`: resolved, marked as the record's copy, as of the record's last update), and the queries window hides a table the registry switched off. The plan stays in the code behind `enabled = true`.
*References, 2026-11-06 (third ask of the day: "more ideas like these").* Every `sysparm_display_value=all` read now carries `sysparm_exclude_reference_link=true`, so a reference arrives without its `link` (measured: 20 715 -> 14 397 bytes for twenty incidents); the one-sided reads keep their shape. Offered and not done, because they need the owner: the first response from the response SLA's `end_time` instead of the journal (drops `sys_journal_field`, needs `task_sla` on for the company and the SLA's id), the budget variables as `variables.<name>` in the `sc_req_item` read (drops `sc_item_option_mtom`, needs the four company names and proof that editing a variable moves the request's `sys_updated_on`), and no mirror of `cmdb_ci_service` and `sys_user_group` (two small requests; only the group's `parent` needs a dot-walk).

*Time in the address, 2026-11-06 (fourth ask, then the decision: "Israel's clock is the only one").* Every time written in the address of a request is now Israel's wall clock, as `javascript:gs.dateGenerate('2026-11-06','17:03:42')` (`SERVICENOW_QUERY_LITERAL_ZONE=Asia/Jerusalem`, the default); the zone `UTC` still sends plain text, which the instance reads as UTC. Measured on the demonstration instance first: the expression is read in the API account's zone (`sys_user.time_zone = 'Israel'`), and for all 16 request shapes of a round - as sent, and with every lower bound seven days back - the Israel form and the plain form answered the same rows, row for row. What it costs was written down and guarded: the wire rules accept exactly that one expression (any other `javascript:` is still refused) and judge a window by its instants; the client's zone guard refuses an answer that shows the account in another zone than the configured one, before any row is used; the hour a clock repeats is written as plain UTC text; the doctor checks that the address zone is the account's; the queries window reads the window back from either form (the API carries `query_literal_zone`). The test suite runs on the zone `UTC` (`tests/conftest.py`). Not measured: the company's instance.

**Round 16 (2026-11-07): a request's person is its own column, its project and budget answers are variables asked for by name, the participants table has six plain-text columns, and one demo script says all of it.** *The person.* Undoing the variable of 2026-11-03, the registry binding `request_requester` is `u_requested_for` in both profiles: the request read asks `u_requested_for`, `u_requested_for.name` and `u_requested_for.mobile_phone` (no `variables.requested_for`, no standard `requested_for`). *The project.* `u_project` of a request is a catalogue variable, `variables.u_project`, kept in the same typed columns (`u_project`, `u_project_name`) from one two-sided answer; the conversion layer looks a display companion up under the name the read asked for it by. An incident's project stays a column. *The budget answers, by name instead of `sc_item_option_mtom`.* `variables.requested_cpu`, `requested_ram`, `requested_block_storage` and `requested_object_storage` are registry attribute fields of the `request_item` source: they ride the one `sc_req_item` request and are kept as text under `attributes`; a change to a variable moves the request's own `sys_updated_on` (the owner checked it), so the request's window sees it. `[sources.request_variables]` is switched off (`reason_disabled`; its code and tests stay, the tests switch it on): one GET fewer, **15 an hour**. The record-facts step `request_variables` reads `sc_req_item.attributes` instead of the projection (`held_answers`; a key carried empty clears, a key not carried says nothing; a request is decided again when it is new, moved, or its attributes carry a variable name the row was not decided with - which is how a re-read after the registry gained a field is noticed; a name the attributes do not carry says nothing, so a row decided from the old projection is not wiped by the step running before the re-read), needs no baseline, and says `no_variable_fields` when the registry asks for none; `config/request_form_variables.toml` and the registry are kept in step by a test. The dialog lists no old answers and shows no coverage note while the plan is off (`variables_coverage` answers `None`). `variables.requested_for.cluster` (named by the owner) cannot exist on the demonstration (`sys_user` has no cluster field): the cluster stays `variables.cluster`, a question put to the owner. *The participants.* `u_list_activity_promotions` keeps six plain-text columns, in this order - `u_name` (שם), `u_facility` (מתקן בו נדרש להתייצב), `u_number_mobile` (טלפון נייד), `u_role` (תפקיד), `u_seniority` (ותק/נסיון - האם ביצע את הפעילות בעבר), `u_team` (צוות/חברה) - and the link `u_change`; `u_user` (a reference) is gone. The contract is in code (`SectionSpec.fields`, `PARTICIPANT_FIELDS`): the section keeps exactly those columns the table has, whatever its list layout shows, and does not even read the layout; the assistant names a participant by `u_name`; the people plan no longer looks for a user in the participants. *The script.* One Scripts-Background script (`CV_PDI_CONTRACTS 1.0.0`, delivered in the chat) replaces the misspelled `u_caise_responses` by `u_cases_responses` (copy, demo text where both were empty, read back, then delete), gives the participants table exactly the six columns and the owner's labels (the name is copied from the old `u_user` first), fills `u_requested_for` on every request, and turns `u_project` of `sc_req_item` into a Reference variable of each catalogue item whose requests had one (answers written, read back equal, column removed from the table and its forms); nothing is deleted before its replacement is read back, a dry-run flag and a no-delete flag exist, and it was replayed on a read-only snapshot of the instance (no problem; a second run changes nothing). *Run on the PDI, 2026-11-07 12:39 UTC (the owner ran it, then I finished):* `problems: []`; 232 risk rows carry `u_cases_responses` (one got the demo text) and `u_caise_responses` is gone; 213 participants named from `u_user`, six columns deleted, the Default list is `u_change` plus the six; 63 requests got `u_requested_for` (105 of 105 now), 69 `u_project` answers were written on 9 catalogue items and read back equal (the platform's own `variables.u_project` read agreed on all five it was asked), and the column left `sc_req_item` and its forms. Then, in this order: the request mirror was re-read with the new registry (`initial_servicenow_import --confirm --refresh-existing --table sc_req_item`: 105 updated, every project, person and budget attribute equals the PDI), the children mapping was accepted (`activity_children_sync --discover --accept`: participants = the six columns, version 3; `--cycle` refreshed 85 activities), the facts step decided the 105 requests from their attributes, and the 5273 stack was restarted onto the new code. Order matters: re-reading the mirror before the script would have cleared the requester of the 63 requests that had no `u_requested_for` yet.

**The journal's window was never applied (found and fixed 2026-11-07).** The owner asked that the first-response check look at the first message only, with no need for the later ones, so as not to load the system. Reading what the plan asks for showed that the journal window was written on `sys_updated_on`, a column `sys_journal_field` does not have (an entry is written once and never edited). ServiceNow does not refuse a condition on a missing column, it ignores it, so every hourly request since 2026-11-06 returned the whole comment journal of every incident (58 entries a round on the demonstration instance for a cohort of 22 tickets - the number the plan's runs recorded). Measured with read-only GETs: `sys_updated_on>=2099-01-01` returned all 58, `sys_created_on>=2099-01-01` none; every other table the sync reads (nine mirror and activity tables, `sys_attachment`, `task_sla`, `contract_sla`) narrows on its window column. *Fixed:* the window is `sys_created_on` (`first_response_plan.JOURNAL_CLOCK`), so an hour brings the entries of that hour and the overlap; the wire rules know `sys_created_on` as a window clock that needs both ends (it would otherwise have been refused as a scope on some branches of the union); `time_evidence.clock_of` lets the time report and the doctor read the journal's window on it; the tests' mock instance now drops a condition on a column the journal lacks (`REAL_COLUMNS`), so the old query fails nine tests. The rule of the answer is unchanged: the earliest entry by someone other than the caller or automation, after the ticket opened; a ticket that has its first answer leaves the check and its later messages are never read for it or stored.

**Dependent reads that their parent gives no reason for, the window of the requests by family, and the notice that the system is not synchronised (2026-11-07, the owner's three asks).** *Fewer requests, by waiting.* The reads that hang on another table (the six related `u_*` tables and the files list on the Change mirror, the journal on the incident mirror) are no longer sent in an hour that gives no reason to: `app/services/sync/quiet.py` skips one only when every reason to read is absent (`off`, `never_read`, `retry` = its last attempt failed or was cut off, so the next slot asks again as the runbook says, `overdue` = the position is as old as `DEPENDENT_QUIET_MAX_HOURS`, 2, less 10 minutes, `parent_moved`, `active` = its last sent read returned rows, `hot` = an activity is planned within 24 hours ahead or ended within 6), and only ever by waiting: a read is a window from a stored position, a skipped slot leaves the position, and the next read asks for the whole gap. A child row changing says nothing about its parent (editing a roll-back step stamps the step's own `sys_updated_on`; a file attached to an activity does not touch the activity), so for the children the longest age is the honest bound on how late such a change can be; for the journal the parent is a proof (a comment is a field of its ticket, so it moves the ticket the incident read already brought), with a six-hour bound of its own (`quiet_max_hours`). The strict hourly cycle only; the explicit catch-up asks every table; `DEPENDENT_QUIET_ENABLED=false` brings back an hourly request for each. A skipped stream is recorded (`status skipped`, `blockage quiet_dependent`, `decision`), spends no claim and is not a failure. Measured before building it (the 5273 database, 103 hourly cycles in eight days): the six related tables returned nothing in 101 to 103 of them. *The window of the requests by family.* Each table of the window of the last requests carries what its read hangs on (`depends_on`, `link`, `family`, `role`, `depth`) and what the last round decided about it (`decision`, `decision_reason`); the window draws a family at a time in one colour (bright and dark tokens `--sn-family-1..6`), the parent first and what hangs on it indented under it with a mark that says what it hangs on. *The notice.* `GET /api/sync/health` (`app/services/sync/health.py`, stored state only) says `ok`, `delayed`, `out_of_sync`, `never_synced` or `not_configured`, since when everything is surely current, how many rounds did not complete, the next round and the oldest stored position the catch-up reads from; the shell shows a strip under the header only while it is not `ok` (`SyncBanner`, polled once a minute; an unrecognised body is silence). After a gap the schedule fires once on its grid and every table is read from its position in one request, so nothing needs pressing and nothing is asked twice (runbook section 5.1).

**The group names come with the records, and the service catalogue is read weekly (2026-11-07, the owner's decision).** *`sys_user_group` is no longer read.* Every record names its group with the identity and the display name in one answer, kept as `attributes.assignment_group_ref` on the incident, the problem and the request (a request also walks `assignment_group.parent`, kept as `attributes.group_parent`); the record-facts step `team_names` (`app/services/record_facts/team_names.py`, `refresh_record_facts --only team_names`, no request to the instance) fills the same `sys_user_group` rows from them - the name from the newest record that carries it, a request's group with its parent, a row for each parent a request names - so every dashboard, search and answer reads what it read before. It never writes an empty name and never forgets a group no record mentions. The registry says so (`[sources.sys_user_group] enabled = false`, `derived_from`), and the status, the audit, the doctor and the queries window skip or explain the table instead of reporting it behind; the time canary now defaults to `incident`, because a derived row carries a record's clock, not the group's own. *`cmdb_ci_service` is read once a week* (`refresh_every_hours = 168`): the scheduled round (interval and start-up catch-up) leaves it out until a week has passed since its last successful read, with ten minutes of slack, then reads the same delta from its stored position; a full cycle by hand and `--table cmdb_ci_service` read it at once, and the status and the page notice judge it against its own week. An hour is now 13 GETs (14 in the hour the weekly read falls in), fewer still when a related table waits. The doctor has a `names` group that says whether the records carry the group name and the group parent (a parent the integration user cannot read would otherwise call every request a customer's). *The window explains it.* The window of the last requests marks each table `hourly`, `periodic` (once a week) or `derived` (no request: the tables whose records give it its content, and when the step last ran) and carries the numbers of the waiting rule (`rules`), from which the page writes a short legend; nothing in it is a page's guess. Behaviour change, stated: a group renamed on the instance shows with the next record that carries the new name (`--refresh-existing` for the three record tables, then `team_names`, brings every record up to date); a group no record names is not in the dictionary. Runbook: `operations/HOURLY_SYNC.md`, *The group names come with the records; the catalogue is read weekly*.

**The waiting rule is the owner's strict one, and the window is redrawn (2026-11-07).** The first version of the rule still sent a related table after two hours, after a read that returned rows and around a planned activity. The owner's rule is plainer: if the parent table's output is empty, the tables that hang on it are not asked for at all. `quiet.decide` now has four reasons to send (`off`, `never_read`, `retry`, `parent_moved`) and `DEPENDENT_QUIET_MAX_HOURS`, `DEPENDENT_QUIET_HOT_*` and the registry's `quiet_max_hours` are gone; the doctor and the time report call any window of such a read `waited`, whatever its width. The accepted cost, stated in the runbook: a change made only on a related row or a file is learned when the parent next moves. In the window of the requests the group names are no longer a row (no request exists to show; the explanation says where the names come from), each parent has its children drawn under it in a tree, and the short explanation opens from a mark in the summary bar.

**Services without the service catalogue (2026-11-09, the owner).** `cmdb_ci_service` is no longer read from ServiceNow. A service's name arrives with the records (`business_service_ref`), and its team - the parent of the service's knowledge category - from one read a week of `kb_category` (a staged feed, weekly cadence honoured on the schedule only). The record-facts step `service_names` builds the same `cmdb_ci_service` rows every page already reads, so no consumer changed; the group step `team_names` and this one never ask the instance. An answer about a service opens with "הצוות X אחראי על שירות ה-Y" and one short sentence, and a question that asks for an explanation adds lines. Beside it, the same day: the answers of the API are compressed (GZip, 1 KB and up), the database pool is 20 + 20, the assistant lists skip activities with no status or cancelled and requests in state -5 or 7, the source list under an answer is gone, a record list never scrolls and has rows of one height, the advanced filter keeps its draft and writes the applied filter in the address, and the window of the last requests was redrawn (the sentence of the round, the duration of each request, the tree).

**The first sync, the two SLA definitions, the window's three lists (2026-11-10, the owner).** The system now starts with the **general sync** (`python -m app.jobs.servicenow_general_sync`): instead of the `sys_updated_on` windows of the hourly rounds it reads every record *created* in the last twelve months of every table the system reads - the four record tables, the SLA and category feeds, the activity's six related tables and its files, and the Urgent tickets' journal - once, in pages (`sys_created_on`, keyset, both ends of the window on every request), through the writers the hourly sync already has, so a row loaded is a row the hourly sync would have kept. When a table is loaded the hourly sync is given its position at the pass's **anchor** (the moment it read up to, never the moment it ended, and only where the table has none); the rounds wait while a pass runs (`waiting_for_general_sync`); a pass that stopped goes on with the same window from the last page that was written. Proved on 2026-11-10 against the development instance into an empty database: the four record tables, the 1370 related rows and the 8 files came out identical to the database the hourly rounds had built. Migration `0058` adds `servicenow_general_syncs`, `servicenow_general_sync_tables` and a `phase` on `servicenow_last_requests` (the last request of a table is kept for the hourly pull and for the general sync separately). `task_sla` is asked for the two definitions an incident is given when it opens - `Priority Critical - Iron Swords` (opened as Urgent) and `Resolved Incident` (anything else) - by the two global variables `FALSE_URGENT_SLA_SYS_ID` and `RESOLVED_INCIDENT_SLA_SYS_ID` (`slaIN<id>,<id>`; a name through `sla.name` when an id is not written), and an answer that holds a third definition is refused whole. The window of the requests to ServiceNow has three lists: the hourly sync (as it was), the general sync (its window, where the hourly sync took over, each table's last request) and the tables of the database with their row counts. The first arrow of the status strips has its right-hand corners a little rounded. The resources the company deployment needs - RAM 16 GB, 8 vCPU, 50 GB of block storage, 20 GB of object storage - and how they were computed are in `docs/operations/RESOURCE_SIZING.md`; the first sync is `docs/operations/GENERAL_SYNC.md`.

**Round 22 (2026-11-19): the company's first response comes from the Priority SLAs, one row per ticket.** The company has no `u_first_response_at` and its journal cannot tell a person from a bot or from the customer (and it was read for Urgent tickets only), so the owner chose the Priority SLA definitions of `task_sla` - `Priority Low`, `Priority Moderate`, `Priority High - Iron Swords`, `Priority Critical - Iron Swords`: a row starts when a ticket opens (or when the customer answers) and stops when the support team moves it on, and the end of the **first** cycle is the first answer (the idea offered and not done on 2026-11-06). The request asks for the completed rows of those four definitions only (`slaIN<ids>^stage=completed`, the ids in `FIRST_RESPONSE_SLA_SYS_IDS`; none written means not read at all), by `sys_updated_on`, naming no ticket and no `sysparm_limit`; the first sync reads the same by `sys_created_on` (68 requests for the owner's 67,280 rows) after the incident table. Nothing of the rows is kept: each page is judged in memory and `incident_sla_responses` (migration `0059`) holds one row per ticket - the key, when the first cycle began, when it ended and the newest row's `sys_updated_on` - 88 bytes, measured 2.9 MB for 17,631 tickets (the staged design would have cost about 112 MB). The rule is a pure function (`sla_response.fold`): rows that start together or overlap are one cycle (a changed priority stops the old definition and starts the new one from the opening - INC0084455: High stopped at 14:10:09, Low ran to 14:15:32), the answer is the end of the first cycle, later cycles are ignored, and the result does not depend on the order the rows arrive in; the tests run every order of seven of the owner's own tickets. A reader uses the stored answer only when its cycle began within a day of the ticket's opening, else the ticket is not measured. The read waits while no ticket of the incident mirror moved (the owner's strict rule of 2026-11-07), and only ever waits. `[sources.first_response]` (the journal) is off for the company and on for the demonstration; the demonstration's staged `task_sla` feed and the False Urgent card are as they were, and the two reads of `task_sla` are never both built. The Tickets dashboard's basis note gained the SLA part and, with it, the `return` the note's function was missing (it drew nothing). The counters of each run (`rows`, `later_cycle`, `multi_definition_cycles` ...) are in `sync_runs.extra` and in `cloudvision_doctor`. See `docs/operations/HOURLY_SYNC.md`, "First response of every ticket", and `docs/operations/RESOURCE_SIZING.md`, section 8b.

**Round 22b (2026-11-19, night): the demonstration instance gets the same definitions; the first sync run again from empty.** (1) The completed stage of a `task_sla` row is `completed`, not `complete` - read from the demonstration instance's own choice list (`cancelled`, `in_progress`, `paused`, `achieved`, `completed`, `breached`) and from its rows (13 `completed`, 25 `cancelled` - those carry an `end_time` too - 150 `in_progress` and 1 `paused` have none); the request is `slaIN<ids>^stage=completed` (the first draft asked for `complete`, which matches nothing). (2) `sla_response` is on for `pdi_demo` too, built only when `FIRST_RESPONSE_SLA_SYS_IDS` is written: then the journal read is not built and the card's staged `task_sla` feed is replaced by the same request (`sla_response.combined`: the four definitions and the card's, every stage, no quiet rule; completed rows of the four are judged into answers, the card's rows are staged); the card's definition in the demonstration `.env` is now "Priority Critical - Iron Swords" (2802a82d...); with no ids the demonstration is as before. (3) A Scripts - Background script (`CV_PDI_FIRST_RESPONSE_SLA 1.0.0`, delivered in the chat, never a file) makes the incident column `u_last_time_in_progress`, the schedule `9-18 Israel`, the four definitions with fixed sys_ids (Low 907684b2..., Moderate 4b1b59c9..., High 04546095..., Critical 2802a82d...; `Priority Critical` of the False Urgent card is left alone), a before rule that keeps the column, and seeds `task_sla` rows in the company's shapes (one cycle, several, two definitions on one cycle, running, cancelled, a first cycle later than a day); it prints the answers CloudVision must keep (`EXPECT|...`), mock-tested three times and cross-checked against `sla_response.first_cycle` (0 mismatches). (4) Found by rebuilding the 5273 database from empty (backup first; the ServiceNow handoff row lives in the database and is declared again): the doctor warned "windows are not the hour" for the first read after the first sync (new verdict `after_handover`, shorter by design), and `incident_sla_checks` stayed empty because a feed's coverage began at the hand-over - `feeds.bootstrap(covered_from=...)` now begins it where the first sync began reading. (5) `cv.cmd` (`scripts/cv.ps1`): status, start, restart, stop, doctor, first-sync, fresh, sync-now, psql, run, use - on the environment `start-cloudvision.cmd` remembers, with its database and settings, no `5273` or `DATABASE_URL` to type; `cv fresh -Yes` backs up, deletes, migrates from empty, re-declares the handoff, runs the first sync of the whole system and starts it.

**Round 22c-d (2026-11-20): the nature of an activity and of a problem are taught by the code, and every list of records says its status.** (1) The nature of an activity (`change_classification/taxonomy.py`): the owner's seven definitions - decommissioning (גריטה: deleting what is not used, application or physical), maintenance (תחזוקה: installing something new, health checks, load relief, DR or Failover, Deployment), migration (מיגרציה: moving to another environment, a new database between Data Centers), upgrade (שדרוג: servers, Patch, version, a new version of an application), backup and restore, certificate renewal and fault remediation - each with examples and the line to the type nearest to it, plus five decision rules the prompt carries (`WHEN TWO CATEGORIES FIT`); `PROMPT_VERSION` v4 and `TAXONOMY_VERSION` he-v2 re-ask every activity. All of it lives in code, not in the database, so a database built from empty classifies the same way. (2) One rule needs no model: an activity whose `u_type` is "נוהל תקלה" or "פעילות מתפרצת" exists because there is a fault, so the classifier answers `טיפול בתקלה` itself (`rule:u_type`, confidence 1.000, counted as `from_rule`); `u_type` is not evidence the model reads and not in the fingerprint; the sync classifies a Change only when its text moved, so the sweep (the `activity_nature` step of record-facts) is what relabels one whose type changed. (3) The nature of a problem is its cause: seven values replace the twelve areas - שגיאת תצורה, תקלת תוכנה, עומס משאבים, כשל תשתית, אבטחה והרשאות, גורם חיצוני, אחר - each with sentences for the model in `models/record_taxonomy.py` (`TAXONOMY_VERSION` 2, `PROMPT_REVISION` 3: the model tells a cause from a symptom and answers null when it cannot tell the cause). Migration `0060_problem_natures` swaps the CHECK on `record_classifications.label` and deletes the rows and the remembered decisions of the old list (an area is not a cause: they are asked again). (4) The knowledge pack follows: `nature_taxonomy.yaml` carries the activity definitions and the rules, `how_to_decide.md` and the examples were rewritten, and the owner's words are pinned by tests. (5) False Urgent was checked against the owner's reminder: an SLA instance of "Priority Critical - Iron Swords", an impact that is not Urgent, a status that is not Canceled (On Hold is hidden too, as on every page); the environment condition of 2026-10-16 stays. (6) Every dialog that lists records now has the status column (`withStatus` in `RecordsDialog.tsx`: after the name, after the number on the request lists, the activity's own colours on the activity lists), and the lists that carried no status - the stage lists of tickets, requests and problems, the bar lists of tickets and requests, the activity lifecycle list - now send it. (7) The same evening: every list of activities also always has the planned start and the planned end (`withPlannedDates`; the lifecycle list now sends both, and a list ordered by planned start gives its own date column up for them); the lists of requests show the project in the team's place, the cluster after it, in the page's dialogs and in the search list; and the nature of the problems is drawn in the seven colours of the nature of the activities (`NATURE_COLOURS`), the old thirteen-key colour map having left every new key grey. (8) The tables under the charts of the Tickets and Requests pages (the two ticket tables and the four request tables, not the dialogs) are laid out by the SLA column first - Urgent, High, Normal, Low, none for a ticket; Urgent then Normal for a request - and by the time (or the quantity) within each level; the records the table holds are still the ones that waited longest (for the first response: the reddest first) or asked for most, only their order changed (`ticket_impact_sla_order`, `request_impact_sla_order` in `dashboards/vocabulary.py`). (9) The company package was rebuilt as version 0.2.0 (the image, the compose default, the application's own version, the Hebrew guide and the package folder all say 0.2.0; the old 0.1.0 image lacked migrations 0059 and 0060, the SLA reads and everything after 2026-11-11). Starting the image from the settings template as it shipped failed at once: `EMBEDDING_DIMENSION=` left empty could not be read as an integer, which stopped the migration of every container - an empty embedding dimension is now "not written". The template asks for `FIRST_RESPONSE_SLA_SYS_IDS` (the four Priority definitions) in the place of the two ids the demonstration needs; the guide says how to classify the natures at once (`refresh_record_facts --only problem_nature --drain`); `scripts/build_company_package.py` makes the package folder and its one-file tar; `backend/tests/test_company_docker_is_current.py` keeps the version, the template (it must load as a valid configuration, every line a real setting) and the folders the image holds in step with the code.

## Amendment — The sources window: ServiceNow, Grafana and Postgres DB; the record arrows that stay put; the settings in two parts (2026-11-21)

**The owner's requests, in order.** (1) The settings template is arranged for the closed network: what the company writes at the top, every default at the bottom, as little as possible. (2) In the record dialog of tickets, requests, activities and problems the previous/next arrows stay where they are when a record is stepped to another. (3) What Grafana returns can be seen, so that the company's Grafana - which answers differently from the demonstration's - can be worked with. (4) The window of the ServiceNow queries is split into three categories. (5) The database category is called *Postgres DB* and says more. (6) The knowledge-sources popup shows where the information is kept.

**(1) The settings.** `.env.example` has two parts. PART 1 holds the 28 lines the company writes (where it runs, the database, ServiceNow, Grafana, the AI services), each with the development value it starts from and a `COMPANY:` line for what to write instead; the four Grafana lines that depend on what the company's Grafana returns (`GRAFANA_DCI_FIELDS`, `GRAFANA_DCI_FAMILY_VALUES`, `GRAFANA_DCI_STATUS_VALUES`, `DCI_EXPECTED_SITE_COUNT`) are there too, with a pointer to the Grafana category. PART 2 holds every other setting switched off (`# NAME=default`), after a short list of the ones worth knowing; of the 146 active lines the file had, 106 were only the code's own default, and the unused `LOCAL_*` placeholders are gone. `backend/tests/core/test_env_example.py` keeps it so: the first part is exactly the company's lines, the second writes nothing, and every switched-off line shows the value the code uses when the setting is absent - a default changed in the code and not in the example fails. `docker/company.env.example` is arranged the same way in four parts (write before the first start / write when you have the details / fixed for the company / defaults, switched off), and both Hebrew guides say so.

**(2) The arrows.** `.coord-dialog__side` was placed at 50% of the dialog's own height, and the dialog's height follows its content, so stepping to a record with a different length moved the arrows. They are now placed at half the dialog's *least* height - the same two terms as `.coord-dialog`'s `min-height` - so they are at the same place of the screen for every record (`frontend/tests/StepArrowsStayPut.test.ts`).

**(3)-(4) The Grafana category, and the window in three.** The window beside the ServiceNow link (`SourcesDialog`) now has three categories, chosen by tabs with the source's logo: *ServiceNow* (the hourly pull and the general sync, as they were), *Grafana* and *Postgres DB*. Each is read from CloudVision's own database and asked for only while it is on show; nothing in it sends a request to ServiceNow or to Grafana. Backend: every request that leaves for Grafana is recorded in `grafana_last_requests` (migration `0061`: host, phase `sync` or `inspection`, purpose `health`, `search`, `datasources`, `dashboard` or `panel:<id>`; the request as sent, how it ended, a summary always, the answer itself up to `GRAFANA_LAST_ANSWER_BYTES`; the token is never stored and a list of datasources keeps its summary only), by `GrafanaCaptureStore`; `GrafanaInspector` (`app/services/dci/inspection.py`) reads the wider picture once a day (health, the dashboards the token can see, the datasources, the configured dashboard and what each panel's own queries return; at most `GRAFANA_INSPECTION_MAX_PANELS` panels, 120 s, and it stops after three failures that are not about one panel) and by hand with `python -m app.jobs.grafana_inspect`, which needs only `GRAFANA_URL` and the token (`GrafanaAccess`) - the scheduler's DCI job still needs the whole DCI configuration. `GET /api/grafana/overview` (what is configured, the last sync, every request with its summary, the contract between the settings and the fields Grafana returned, every field seen) and `GET /api/grafana/requests/{phase}/{purpose}/output` (one answer, on demand). Frontend: `GrafanaPanel`, `GrafanaSummaryView`, `grafanaWords`; each request opens on a summary (a dashboard's panels with the ones the source reads marked, variables and the text of the queries; a query's frames, fields with their types and a few rows; the dashboards and datasources the token sees) with the request that was sent and the answer as Grafana wrote it, to read, copy or save, and "copy the structure" puts on the clipboard the names and types of everything Grafana returned - no row, no value, no credential - so that it can leave the closed network without anyone reading the company's data first. The Grafana card of the popup has the same two marks as ServiceNow's (the link to Grafana and the one that opens the window), and it has them even when Grafana is not set up: there the category says what to write and where.

**(5) Postgres DB.** `GET /api/postgres/overview` (`services/sync/database_tables.py`): the server (database, version, size on disk, sessions open and allowed, extensions, the migration), and for every table its rows (exact; the planner's estimate marked as one when the count took more than four seconds), what the rows, the large values and the indexes weigh, columns, indexes, rows deleted and not yet reclaimed, last vacuum and analyse, and the comment the table carries - sorted into ten kinds by its name (`FAMILY_RULES`). The category (`PostgresPanel`) shows the server, a bar that says how the room is shared between the kinds (each a button that narrows the list), and the list ordered by size, by rows or by name, filtered by name, each row opening on its detail. No column and no value of a row. `GET /api/servicenow/database-tables` (names and counts) is kept for whoever reads it; the page no longer does.

**(6) The popup.** Under the three sources a heading, *שמירת המידע של CloudVision*, and a card for the Postgres DB (database, version, size, tables, rows) with a mark that opens its category. The card is drawn only by a backend that reports its database. The Grafana card says "an address and a token are written, the dashboard was not read yet" instead of "not connected" when that is so (`grafana_dci.configured`).

**Also.** `queriesKit.tsx` (marks, the JSON view), `queriesFormat.ts`, `useCopy.ts`, `postgresWords.ts` and `sourcesCatalog.ts` hold what the three categories share, so that no category imports another. The new styles are `styles/sources.css` (tokens only: the dark theme answers for it). `frontend/src/assets/logos/postgres.svg` is a drawn database on PostgreSQL's blue, not the elephant (a trademark). Tests: `SourcesDialog`, `GrafanaCategory`, `PostgresDb`, `grafanaWords` (frontend) and `test_grafana_captures`, `test_postgres_overview`, `test_captures` (backend); the stale `KnowledgeSources` trigger tests now stub their own answer. The company package was rebuilt as version 0.2.1 (the image, the compose default, the application's version, the Hebrew guide and the package folder all say 0.2.1).
