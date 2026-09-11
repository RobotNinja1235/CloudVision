# CLOUDVISION — PHASE 16 IMPLEMENTATION SPECIFICATION

## 1. Product definition

Phase 16 implements the Problem Dashboard.

CloudVision uses:
- Problem = internal operational fault/outage
- Incident = customer ticket

The ServiceNow `problem` mirror is authoritative.

WhatsApp provides context only.

The project roadmap requires the Problem Dashboard to show Problem/outage counts for the selected range, combine ServiceNow with related WhatsApp without double counting, derive useful text categories, and keep all charts explainable to source records.

---

## 2. Parallel branch requirement

Codex is reviewing Phase 15 concurrently.

Use:

`phase-16-problem-dashboard`

branched from:

`796a1bb172ee9e11d330272f23edc46e635aa481`

Do not modify `main` while Codex is working.

Do not merge until the Phase 15 final gate is PASS.

---

## 3. Existing Problem mirror

Audit the real ORM/model and migration state.

Expected currently mirrored Problem fields include:

- opened_at
- resolved_at
- cause_notes
- business_service
- sys_id
- sys_created_on
- sys_updated_on
- number
- state
- active
- short_description
- description
- assignment_group
- assigned_to

Do not expand the ServiceNow fetch field contract during this phase unless a Phase 16 requirement is impossible without it and the added field is explicitly justified and GET-only.

Prefer implementing Phase 16 from the existing mirror.

---

## 4. Population semantics

Define one reusable backend population function/query.

Default population:

Problems whose `opened_at` is within the selected half-open range.

Preferred interval:

`opened_at >= from`
and
`opened_at < to`

Match existing shared range conventions.

If the shared API contract uses an inclusive upper instant, follow the repository's actual established convention consistently rather than creating a Problem-only difference.

All summary/cards/charts using "Problems in selected range" must derive from this same population.

---

## 5. Current-state vs selected-period distinction

A Problem opened in the selected period may currently be:
- open/active
- resolved/closed

The dashboard may report its current source state, but must not accidentally count every globally open Problem if the KPI label claims it is from the selected population.

If you add an "all currently open Problems" KPI, label it explicitly and keep it separate from period-based counts.

---

## 6. Resolution duration

When both are present:

`resolution_duration = resolved_at - opened_at`

Do not substitute:
- sys_updated_on
- sys_created_on

for missing resolved/opened values unless an already accepted contract requires it.

Negative duration is invalid source data and must not be averaged silently.

Define behavior:
- exclude invalid duration from duration aggregate
- keep Problem visible in record lists
- surface data-quality state where appropriate

---

## 7. Open age

For currently open Problems with `opened_at`:

`open_age = request_now - opened_at`

Capture one backend `request_now` for the result.

Do not compute different ages per row at slightly different instants.

Frontend may format duration; authority for ranking must come from backend.

---

## 8. State mapping

Inspect actual DEVELOPMENT values first.

Implement one canonical map in backend only if absent.

Return both:
- raw source value where useful for evidence/debugging
- user-facing mapped label

Unknown state:
- preserve raw value
- user-facing label must be truthful, e.g. `מצב לא מוכר`
- never silently map to open/closed

If `active` and `state` disagree, do not hide the inconsistency. Determine authoritative grouping from existing source semantics and add a regression test.

---

## 9. Team resolution

The existing Problem `assignment_group` may be a ServiceNow reference identity rather than a display string.

Audit existing reference/source identity tables and resolution helpers.

Use the canonical resolver if one exists.

Do not create local team objects in Phase 16 merely to label a graph.

Do not implement Phase 21 organization management.

If display text cannot be resolved:
- keep source identity available for evidence
- use a neutral truthful UI fallback
- do not invent names

Batch resolution.

---

## 10. Service resolution

Prefer canonical `cmdb_ci_service` authority.

Resolve Problem `business_service` through accepted ServiceNow identity/service mappings where possible.

Do not create `cloud_services`.

Do not create services through CloudVision.

No ServiceNow write.

Batch resolution.

---

## 11. API design

Fit existing API naming conventions.

Suggested surface, adapt to repository conventions:

- `GET /api/analytics/problems/summary`
- `GET /api/analytics/problems/trend`
- `GET /api/analytics/problems/by-state`
- `GET /api/analytics/problems/by-team`
- `GET /api/analytics/problems/by-service`
- `GET /api/analytics/problems/open-longest`
- `GET /api/analytics/problems/resolution-longest`
- `GET /api/analytics/problems/themes`
- `GET /api/analytics/problems/records`
- `GET /api/analytics/problems/{sys_id}` or existing detail seam

Do not multiply endpoints mechanically if the codebase has an accepted consolidated dashboard endpoint pattern.

Reuse schemas and shared filter parsing.

---

## 12. Filter contract

At minimum accept:
- from
- to
- timezone/shared range representation

If team/service filters are added:
- use stable IDs in URL/API
- return display labels separately
- apply same filters to all page sections
- exclude selected filter from its own option-generation query only if existing dashboards use that UX pattern

No client-side authority.

---

## 13. Trend bucketing

Backend chooses bucket granularity based on range.

Example acceptable policy:
- <= 31 days: daily
- <= 180 days: weekly
- longer: monthly

But prefer an existing shared analytics bucketing helper if present.

Return:
- bucket start/end
- count

Do not use local browser timezone to regroup source rows.

---

## 14. Team/service ranking

Aggregate canonical Problem rows.

Return count and stable source identity/display label.

Define deterministic tie ordering.

Top-N can be used for charts, but expose drill-down/count truth and do not drop rows from underlying record access.

---

## 15. Detail/drill-down record

A Problem drill-down should expose source-backed fields needed for operator understanding:

- number
- short description
- state
- active
- opened/resolved
- team
- assigned person where resolvable
- service
- cause notes
- description
- sanitized ServiceNow record URL
- correlated WhatsApp evidence

Avoid returning raw secrets/config.

---

## 16. WhatsApp join semantics

Use the existing message-record correlation model.

Canonical Problem identity remains ServiceNow `problem.sys_id`.

When joining multiple correlated messages:
- Problem appears once in Problem lists/counts
- messages appear as a collection under/detail context
- duplicate occurrence rows must not multiply the Problem
- prefer canonical message identity

If correlation records use an intermediate source-record identity, use the established mapping.

Add explicit SQL/service tests against one Problem with multiple messages.

---

## 17. Text-derived themes

First discover existing capability.

If a stable theme classifier already exists:
- reuse it

If not, inspect real Problem text and implement only a small documented taxonomy that is justified by actual corpus.

Any new derived theme should include:
- theme label
- provenance/method/version
- confidence if classifier-based
- source Problem identity

Do not overwrite Problem source fields.

Do not reuse Change fallback semantics automatically.

Do not expose a classifier internal error as a normal category.

If classification is not safely implementable in this phase without arbitrary taxonomy, report it honestly rather than inventing production-looking counts.

---

## 18. AI policy

If local AI is used for Problem theme derivation:

- use existing configured classifier infrastructure
- obey data policy
- no new provider
- no external send path not already permitted
- no long DB transaction around inference
- make classification recoverable/idempotent
- add readiness/failure behavior
- do not require classifier availability for basic ServiceNow Problem analytics

---

## 19. Frontend composition

Route:

`/statistics/problems`

RTL page.

Title:
`תקלות`

Subtitle:
`מעקב וניתוח תקלות פנימיות ושיבושי שירות בענן`

Reuse shared shell and primitives.

Recommended hierarchy:
1. title + filters
2. KPI cards
3. volume trend
4. state distribution
5. by-team / by-service analytics
6. longest-open table
7. resolved-duration or themes section
8. Problem detail/evidence interaction

Do not put WhatsApp messages directly into every chart card.

---

## 20. Visual semantics

Use:
- neutral/navy for structural UI
- green only for healthy/resolved positive state where semantically appropriate
- red only for active/high-risk/down/error meaning
- amber for warning/aging state if backed by a defined threshold

Do not color a category solely for decoration when color implies health/severity.

Provide text labels in addition to color.

---

## 21. Tables

Problem record tables should support:
- number
- name/short description
- state
- team
- service
- opened time
- relevant duration/age
- ServiceNow link

Keep long descriptions one line with full text available through accessible title/detail.

Use `<bdi>` or existing bidi-safe helpers for mixed Hebrew/record numbers/timestamps.

---

## 22. ServiceNow links

Use existing public base URL helper.

Record destination should be based on `sys_id`.

Target new tab with safe rel attributes if that is the accepted dashboard convention.

No credentials/query secrets.

---

## 23. Empty/error behavior

A zero-Problem result is valid and different from request failure.

If Problem analytics work but WhatsApp evidence fails:
- keep Problem page available
- mark enrichment unavailable
- do not fail the whole dashboard

If team/service resolution is partial:
- show truthful unresolved fallback
- do not drop canonical Problems

---

## 24. Accessibility

Require:
- semantic headings
- chart accessible summaries
- table headers
- focusable drill-down interaction
- keyboard-safe dialogs/panels
- status not conveyed by color alone
- RTL without breaking numeric/ID reading order

---

## 25. Tests — backend

At minimum verify:
- selected range population
- half-open boundary
- null opened_at handling
- open vs resolved grouping
- unknown state
- duration calculation
- invalid negative duration exclusion
- stable request-now open age
- team aggregation
- service aggregation
- deterministic ranking
- trend buckets
- filter consistency
- one Problem + many WhatsApp messages = one Problem
- detail contains all correlated messages once
- no WhatsApp-only Problem creation
- sanitized ServiceNow URL
- no ServiceNow writes

If themes are implemented:
- classifier/source fields
- provenance/version
- failure isolation
- no overwrite of ServiceNow

---

## 26. Tests — frontend

At minimum verify:
- `/statistics/problems` is implemented
- title/subtitle literals
- all filter state propagates
- KPI semantics rendered
- chart regions
- longest-open table
- ServiceNow links
- WhatsApp evidence/detail
- loading/error/empty states
- unresolved team/service fallback
- no fake rows
- no Incident/Ticket domain labels used for Problem
- accessible navigation and headings

---

## 27. Real-data verification

Against DEVELOPMENT, read only.

Record:
- total Problem rows
- state values
- active/null distribution
- opened/resolved availability
- assignment_group resolution coverage
- business_service resolution coverage
- correlated WhatsApp count

Use this to validate assumptions.

Do not mutate DEVELOPMENT merely to make screenshots interesting.

---

## 28. Migration discipline

A migration is not automatically required.

Only create one for a real persisted Phase 16 need.

If added:
- additive
- one new head
- upgrade/downgrade tested
- data dictionary updated
- no reset
- no destructive backfill
- historical rows remain readable

---

## 29. Full validation

Run backend tests sequentially against isolated `cloudvision_test`.

Do not launch competing pytest runs using the same DB.

Required:
- focused Phase 16 suite
- non-integration suite
- full suite
- Ruff
- frontend full suite
- typecheck
- lint
- build
- git diff check

If migration:
- alembic heads/current/check
- data dictionary exact regeneration

---

## 30. Phase-boundary status

Because Phase 15 final Codex re-review is still running:

Do not mark Phase 16 FINAL on `main`.

On the feature branch the final status is:

`IMPLEMENTED ON FEATURE BRANCH — AWAITING PHASE 15 FINAL GATE`

After Codex PASS, the user can decide whether to merge/rebase and perform the final Phase 16 acceptance checkpoint.
