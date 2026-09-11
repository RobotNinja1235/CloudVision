# CLOUDVISION — PHASE 16 PROMPT

## Phase
**Phase 16 — Problem Dashboard**

## Execution mode
IMPLEMENTATION TASK FOR CLAUDE

## Repository
`C:\VSCode Projects\CloudVision`

## Parallel-work rule — mandatory
Codex is still performing the final read-only Phase 15 remediation re-review.

Do **not** change `main` while that review is running.

Create a dedicated Phase 16 branch from the exact accepted remediation baseline:

`796a1bb172ee9e11d330272f23edc46e635aa481`

Recommended branch:

`phase-16-problem-dashboard`

Before changing code:

```powershell
cd "C:\VSCode Projects\CloudVision"
git fetch origin
git checkout main
git pull --ff-only
git rev-parse HEAD
git status --short
git switch -c phase-16-problem-dashboard
```

The branch point must be the expected baseline above.

Do not merge Phase 16 into `main`.
Do not push a merge to `main`.
Do not rebase `main`.

You may commit Phase 16 work on the dedicated branch.

If the later Codex result says Phase 15 still requires corrections, stop Phase 16 integration and let Phase 15 be corrected first.

---

## Required reading

Before implementation, read completely:

- `PHASES.md`
- `PROJECT_SPEC.md`
- `docs/phases/16/PHASE_16_PROMPT.implementation.md`

Also inspect the existing accepted implementations for:

- Changes dashboard
- Tickets dashboard
- Requests dashboard
- shared time-range provider
- ServiceNow mirror/query services
- WhatsApp correlation/message-record links
- ServiceNow public-link helpers
- source/freshness display
- frontend shared design primitives

Do not reimplement contracts that already exist.

---

# 1. Objective

Replace the current Phase 16 placeholder at:

`/statistics/problems`

with the real CloudVision **Problem Dashboard**.

Phase 16 is specifically about **internal operational problems/outages** from the ServiceNow `problem` table.

CloudVision domain meaning remains:

- `problem` = internal cloud/company faults/outages = `תקלות`
- `incident` = customer tickets = `טיקטים`

Do not mix these domains.

The dashboard must answer:

- how many Problems occurred in the selected period
- how many are open vs resolved/closed according to actual source state
- which teams own the most Problems
- which cloud services are involved most often
- how Problem volume changes over time
- which Problems remain open longest
- what useful text-derived themes/categories appear
- what relevant WhatsApp context exists for a Problem
- which underlying ServiceNow/WhatsApp evidence supports every drill-down

---

# 2. Source authority

## Canonical Problem truth
Primary source:

`problem`

ServiceNow mirror.

Use the actual mirrored schema and current source contracts.

At minimum audit these existing fields before designing analytics:

- `sys_id`
- `number`
- `sys_created_on`
- `sys_updated_on`
- `opened_at`
- `resolved_at`
- `state`
- `active`
- `short_description`
- `description`
- `cause_notes`
- `assignment_group`
- `assigned_to`
- `business_service`

Do not add assumed ServiceNow fields merely because they exist on a generic ServiceNow instance.

If current DEVELOPMENT has additional accepted mirrored Problem fields, document and use only those already owned by the existing source contract.

## WhatsApp
WhatsApp is enrichment/evidence only.

Never count a WhatsApp message as a second Problem.

A canonical Problem count is based on distinct ServiceNow Problem `sys_id`.

Use existing correlation structures, especially message/record links, instead of inventing a second correlation system.

A WhatsApp message may enrich:
- incident context
- symptom/context
- human operational update
- customer/business impact
- mitigation/recovery wording

It may not overwrite ServiceNow state, opened/resolved time, team, or service authority.

---

# 3. Time semantics

Reuse the accepted shared dashboard time-range system.

Do not create a Phase 16-specific time picker.

For `last_week` and `last_month`, preserve the corrected rolling semantics:

- last week = `now - 7 days -> now`
- last month = `now - 30 days -> now`

Use one resolved range for every statistic on the page.

## Canonical period field

Unless the existing Problem analytics contract already defines otherwise, use `opened_at` as the canonical inclusion timestamp for "Problems opened in selected range".

Do not silently mix:
- opened_at
- resolved_at
- sys_updated_on

for different charts that claim to represent the same population.

If a chart intentionally uses another timestamp, name that fact explicitly in API/schema/tests/UI.

---

# 4. State semantics

Do not guess ServiceNow Problem state labels from generic documentation.

Inspect:
- actual DEVELOPMENT values
- existing mirrored source fixtures
- existing domain mappings/tests

Create one canonical Problem state mapping seam only if the project does not already have one.

Unknown source states must not be silently remapped to an unrelated known state.

Expose a truthful fallback for an unmapped source value.

`active` may support open/resolved grouping only if its semantics match actual DEVELOPMENT/source behavior; do not contradict `state`.

---

# 5. Required Problem Dashboard analytics

Implement backend-owned analytics APIs. The frontend must not calculate authoritative business facts from raw Problem rows.

At minimum provide:

## KPI summary
- Problems opened in selected range
- currently open Problems from the selected population
- resolved/closed Problems from the selected population
- average resolution duration where both endpoints exist
- optionally a fifth KPI only if it is directly useful and source-backed

Do not fabricate zeros for unavailable facts.

## Problems over time
Time-series count of canonical Problems opened over the selected range.

Use sensible bucketing based on selected range while preserving exact backend semantics.

## Problems by team
Count by authoritative/resolved team representation.

Do not invent team names from sys_ids.

Reuse an existing reference/display resolution seam where one exists.

If a trusted display name cannot be resolved, show a truthful fallback without changing source authority.

## Problems by service
Count by business service.

Reuse the canonical `cmdb_ci_service` authority/resolution path when possible.

Do not create a second service table.

Do not mutate ServiceNow service facts.

## Problems by state
Distribution using the canonical state mapping.

## Longest open Problems
A ranked table of currently open Problems with:
- Problem number
- short description
- team
- service
- opened time
- current age/duration
- ServiceNow record link

Current age may be computed relative to one stable request-time `now`.

## Recently resolved / longest resolution
Provide one operationally useful resolved-Problem ranking using:
- `opened_at`
- `resolved_at`

Do not infer resolution time from `sys_updated_on` unless there is an already accepted explicit source contract requiring it.

---

# 6. Text-derived Problem themes/categories

The project roadmap requires useful text-derived categories.

Before implementing them, audit whether the repository already contains:
- a Problem theme/category seam
- a shared operational classifier
- stored Problem-derived labels
- an accepted taxonomy

Reuse it if it exists.

If none exists, Phase 16 may introduce a **small explicit derived Problem-theme contract**, but it must obey:

- category is CloudVision-derived
- it never overwrites ServiceNow fields
- provenance is separate
- classification input is limited to approved Problem text fields
- result is explainable back to source text
- unknown/insufficient evidence is handled truthfully
- no category should be fabricated merely to fill a graph
- classifier failure must not break the whole dashboard
- no external AI provider is introduced
- existing AI data-policy restrictions remain binding

Do not copy the Change category taxonomy automatically.

The Problem taxonomy must be appropriate to Problem data and explicitly documented.

Before freezing a new taxonomy, inspect actual DEVELOPMENT Problem text and choose a small operationally meaningful set. Include it in the final report.

If the existing data is insufficient to justify a stable taxonomy, implement the dashboard without inventing fake classified counts and report the text-theme portion as unavailable pending an explicit taxonomy decision. Do not fake compliance.

---

# 7. WhatsApp context without double counting

For Problem detail/drill-down:

Use existing canonical correlation links.

A Problem may show:
- related WhatsApp message snippets
- message timestamp
- author/display name where already available
- correlation confidence/status
- correlation evidence/provenance where useful

Do not:
- count messages as Problems
- create a Problem from a WhatsApp message in this phase
- guess a link based only on vague semantic similarity if the correlation system does not support it
- duplicate the same canonical message occurrence

Prefer canonical WhatsApp message identity over import occurrence identity.

---

# 8. Explainability / drill-down

Every chart and KPI must be traceable to source records.

Provide backend drill-down/list endpoints or existing reusable detail endpoints so that a user can inspect the Problem records behind a chart value.

Record links must use the existing sanitized public ServiceNow base URL and `sys_id`.

No credentials in browser URLs.

If related WhatsApp evidence exists, expose it through a Problem detail/drill-down surface rather than mixing raw message bodies into chart payloads.

---

# 9. Frontend route and page

Replace the placeholder at:

`/statistics/problems`

The Hebrew page identity should be:

Title:
`תקלות`

Subtitle:
`מעקב וניתוח תקלות פנימיות ושיבושי שירות בענן`

Use the accepted CloudVision design system from Phase 15.6/15.8.

Do not redesign the global shell.

The page should feel visually consistent with:
- פעילויות
- טיקטים
- בקשות

but should not be a copied layout if another composition better represents Problem operations.

## Suggested desktop composition

Top:
- title/subtitle
- shared time filter
- optional team/service filters if implemented truthfully

Then:
- KPI row

Then:
- large "תקלות לאורך זמן" chart
- state distribution

Then:
- "תקלות לפי צוות"
- "תקלות לפי שירות"

Then:
- "התקלות הפתוחות הוותיקות ביותר" table

Then:
- resolved-duration ranking and/or text-derived themes

The exact chart types are implementation choices, but:
- avoid redundant charts
- keep RTL
- preserve dense operational information hierarchy
- use status colors semantically
- ensure tables remain readable

---

# 10. Filters

At minimum:
- shared time range

Add team/service filters only if the backend can apply them consistently to all relevant page statistics.

One filter state must control the entire page.

URL-backed filters are preferred if this matches existing dashboards.

Do not allow one card to silently use a different population.

---

# 11. Loading/error/empty states

Each independent analytics region must distinguish:
- loading
- error
- empty
- successful zero/empty population where semantically valid

Do not display fake example data on API failure.

The page must remain useful if WhatsApp enrichment is unavailable while ServiceNow Problem analytics are healthy.

---

# 12. Data freshness

Reuse the existing knowledge/source status infrastructure.

Do not introduce a duplicate ServiceNow freshness system.

Problem dashboard source truth must reflect the same successful ServiceNow sync state used elsewhere.

---

# 13. Performance

Do not fetch all Problem records into the browser for aggregation.

Perform authoritative aggregation in the backend/database.

Avoid N+1 resolution for:
- team names
- service names
- WhatsApp context

Batch where possible.

Add/adjust indexes only when an actual query plan/data access need justifies it.

If a migration is required:
- additive and minimal
- no reset
- update data dictionary
- migration tests

---

# 14. Security and boundaries

ServiceNow remains strictly GET-only.

Do not add:
- POST
- PUT
- PATCH
- DELETE

to ServiceNow.

Do not expose:
- credentials
- Basic Auth headers
- API keys

Do not start:
- Phase 17 Big Project
- Phase 18 Activity Coordination
- Phase 19 Grafana DCI ingestion
- Phase 20 DCI page
- Phase 21 organization management

The DCI design discussion is separate; do not implement DCI in Phase 16.

Do not rebuild RAG merely because the Problem Dashboard was added.

---

# 15. Phase 15 coexistence

Phase 16 is being developed in parallel while Codex is re-reviewing Phase 15.

Therefore:

- work only on `phase-16-problem-dashboard`
- do not merge to `main`
- do not alter Phase 15 accepted contracts
- do not "fix" Phase 15 findings unless explicitly instructed after the Codex report
- if Codex later reports a Phase 15 correction, pause integration and rebase/reconcile only after that correction is accepted

---

# 16. Tests

## Backend focused
Add tests for:
- time-range population
- state mapping
- KPI counts
- team aggregation
- service aggregation
- trend bucketing
- open-age ranking
- resolved-duration ranking
- drill-down record identity
- ServiceNow links
- WhatsApp enrichment without double counting
- missing WhatsApp context
- unknown/null fields
- text-derived themes if implemented
- filters applied consistently
- no ServiceNow writes

Use PostgreSQL-backed tests for aggregation semantics where repository conventions require it.

## Frontend
Add tests for:
- route no longer placeholder
- title/subtitle
- filter propagation
- KPIs
- charts
- open Problems table
- ServiceNow links
- empty/loading/error states
- RTL/accessibility
- no fake values
- no customer Incident terminology leaking into Problem dashboard

## Full validation
Run:
- focused backend Phase 16 tests
- `pytest -m "not integration"`
- full PostgreSQL suite using isolated test DB
- ruff check
- ruff format --check
- frontend Vitest
- typecheck
- lint
- build
- `git diff --check`

Do not run multiple pytest processes simultaneously against the same test DB.

---

# 17. Browser verification

Render `/statistics/problems` against the DEVELOPMENT backend.

Use real DEVELOPMENT data.

Verify:
- page loads
- real Problem counts
- correct RTL
- no horizontal overflow
- links work structurally
- filters update all sections consistently
- empty WhatsApp enrichment does not break the page
- no fake/demo rows
- no raw source IDs where a canonical display resolver exists

Do not claim rendered verification if it was not actually performed.

---

# 18. Documentation

Update:
- Phase 16 docs
- PHASES.md status
- PROJECT_SPEC.md only if implementation clarifies an ambiguous Phase 16 contract
- data dictionary if schema changed
- API documentation where repository convention requires it

Do not mark Phase 16 FINAL while it exists only on the feature branch and the Phase 15 Codex gate has not returned PASS.

Use a truthful interim status such as:
`IMPLEMENTED ON FEATURE BRANCH — AWAITING PHASE 15 FINAL GATE`

---

# 19. Commit

Commit Phase 16 work on the feature branch.

Suggested commit:

`feat: add problem dashboard`

Push the feature branch if normal project workflow permits:

`origin/phase-16-problem-dashboard`

Do **not** merge to `main`.

---

# 20. Required report

Return exactly:

# CLOUDVISION PHASE 16 REPORT

## Repository
- base HEAD
- branch
- final feature-branch HEAD
- origin feature branch
- worktree
- main untouched confirmation

## Source contract
- ServiceNow problem fields used
- state mapping
- team/service resolution
- canonical time field
- WhatsApp enrichment authority

## Backend
- endpoints
- KPI semantics
- trend semantics
- team/service aggregations
- open/resolved rankings
- drill-down
- text-derived themes

## Double-counting proof
Explain how ServiceNow Problem count remains canonical and WhatsApp enrichment cannot create duplicate Problems.

## Frontend
- route
- page composition
- filters
- KPIs
- charts
- tables
- ServiceNow links
- WhatsApp context
- RTL/responsive
- loading/error/empty states

## Data
- real DEVELOPMENT Problem count
- actual state values observed
- actual teams/services resolution behavior
- WhatsApp-linked Problem count
- no fake data confirmation

## Security / boundaries
PASS/FAIL:
- ServiceNow GET-only
- no secrets
- no Incident/Problem domain mixing
- no DCI implementation
- no Phase 17+
- no Phase 21
- no DEVELOPMENT reset
- no unnecessary RAG rebuild
- main not modified/merged

## Migration
If any:
- migration
- reason
- schema
- data dictionary
Otherwise `None`.

## Tests
Exact commands and exact results.

## Browser verification
Exact viewport/runtime and what was verified.

## Final status

Until Codex returns PASS for Phase 15, end exactly:

`CLOUDVISION PHASE 16 IMPLEMENTED ON FEATURE BRANCH — AWAITING PHASE 15 FINAL GATE`
