# CloudVision — Phase 14 Claude Code Prompt

Implement Phase 14: the Incident / Ticket Statistics Dashboard.

`docs/phases/14/PHASE_14_IMPLEMENTATION.md` is the binding contract. Every
metric, axis, state rule, endpoint, response field and Hebrew string is settled
there. **Do not invent business semantics.** If something seems missing, it is
more likely deferred on purpose — check §12 and §13 before adding anything.

---

## Repository gate

```bash
git rev-parse --show-toplevel     # C:/VSCode Projects/CloudVision
git branch --show-current          # main
git rev-parse HEAD                 # 75fb6a4d5d5736f3d411689f3184a18f98886e85
git log -1 --oneline               # 75fb6a4 Mark Phase 13 final
git status --short                 # clean
git diff --check                   # clean
```

STOP if the repository, branch or HEAD differ, or the tree is dirty.

---

## Read before editing

1. `docs/phases/14/PHASE_14_IMPLEMENTATION.md` — all of it.
2. `docs/PROJECT_SPEC.md` §10 — the accepted Change Activity contract, whose
   rules Phase 14 reuses.
3. `app/models/servicenow.py` — `ServiceNowMirror`, `Incident`,
   `CHANGE_STATE_LABELS` (the precedent for state label constants).
4. `app/services/servicenow/datasets.py` — `COMMON_FIELDS`, `INCIDENT_FIELDS`.
5. `app/services/analytics/change_activity.py` — the pattern to follow, and the
   source of the helpers that **may** be shared under §18's five conditions.
6. `app/api/routes/analytics.py`, `app/schemas/analytics.py`.
7. `backend/tests/api/test_analytics_api.py`,
   `backend/tests/schema/test_change_analytics.py` — the guard style to match.
8. `frontend/src/pages/ChangeActivityPage.tsx`,
   `frontend/src/features/analytics/{Panel,DataTable,charts}.tsx`,
   `frontend/src/api/{analytics,validate}.ts`.

---

## What exists, and what does not

Read this before designing anything.

- `incident` stores: `sys_id`, `sys_created_on`, `sys_updated_on`, `number`,
  `state`, `active`, `short_description`, `description`, `assignment_group`,
  `assigned_to`, `priority`, `urgency`, `impact`, `opened_at`, `resolved_at`,
  `caller_id`, `company`, `business_service`, `comments`, `work_notes`.
- **There is no incident state history.** Backlog-over-time is impossible.
- **There is no catalogue** for `company`, `caller_id` or `business_service`.
  `business_service` is also 0% populated in the current development dataset —
  an observation, not a rule, but either fact alone is enough to defer it.
- **`priority` has no choice metadata.** Numbers only, never severity names.
- `state` **does** have six verified choices: 1 New, 2 In Progress, 3 On Hold,
  6 Resolved, 7 Closed, 8 Canceled.
- `opened_at` is required by the sync contract; `resolved_at` is optional and
  may come from `closed_at`.

---

## Exact metrics

**Range section** — each panel states its axis.

| # | Metric | Axis | Notes |
|---|---|---|---|
| R1 | Incidents opened | `opened_at` | count |
| R2 | Incidents resolved *(current mirror)* | `resolved_at` | count of rows whose **currently stored** resolution timestamp is in range — not a count of resolution events |
| R3 | Average resolution duration | `resolved_at` | `resolved_at - opened_at`, seconds. Contributes **only** when `resolved_at > opened_at`; equal or inverted intervals qualify but contribute nothing — never zero, never negative |
| R4 | Opened by team | `opened_at` | group `assignment_group`, four-state mapping |
| R5 | Opened by priority | `opened_at` | group `priority`, raw number, NULL bucket last |
| R6 | Opened vs resolved trend | both | two series, each labelled with its own axis |

**Snapshot section** — no time filter, no time parameters.

| # | Metric | Notes |
|---|---|---|
| S1 | Currently open by state | `active IS TRUE`, grouped by `state`; `active IS NULL` reported separately |
| S2 | Oldest currently open | bounded list, `age_seconds = captured_at - opened_at` computed in PostgreSQL, default 10, cap 50, order `opened_at ASC, sys_id ASC` |

Do not add service, customer, caller, assignee, backlog-over-time, reopen rate,
first-response or SLA panels. §12 explains why each is deferred.

---

## Exact endpoint surface

**Six endpoints — four range, two snapshot.**

| # | Path | Metrics | Axes | `TimeRangeDep` |
|---|---|---|---|---|
| 1 | `GET /api/analytics/incidents/summary` | R1 R2 R3 | mixed | yes |
| 2 | `GET /api/analytics/incidents/by-team` | R4 | `opened_at` | yes |
| 3 | `GET /api/analytics/incidents/by-priority` | R5 | `opened_at` | yes |
| 4 | `GET /api/analytics/incidents/trend` | R6 | mixed | yes |
| 5 | `GET /api/analytics/incidents/open` | S1 | none | **no** |
| 6 | `GET /api/analytics/incidents/open/oldest` | S2 | none | **no**, `?limit=` |

**Axis metadata — singular only where it is true.**

- `/by-team` and `/by-priority` are single-axis: envelope `time_axis: "opened"`
  and `axis_field: "opened_at"` are correct.
- `/summary` is mixed: **no envelope axis.** Each of the three figures carries
  its own axis metadata.
- `/trend` is mixed: **no envelope axis.** Each of the two series carries its
  own. `applied_range`, timezone and bucket granularity are shared and stay on
  the envelope.
- Typed Pydantic models throughout — no `dict[str, Any]` in a response.

Snapshot responses carry `captured_at` and **no** `applied_range`.

---

## Non-negotiable rules

1. **`sys_updated_on` is never a business event timestamp.** It is the sync
   watermark.
2. **Snapshot data never sits under the time filter.** The snapshot endpoints
   take no time parameters, so the separation is structural. Snapshot query
   keys contain no range, and a range change triggers no snapshot request.
3. **`resolved_at` is current-mirror authority, not event history.** R2 and R3
   describe the timestamp each row carries **now**. CloudVision stores no
   incident transition history, so resolve/reopen cycles are unrecoverable and
   must never be synthesised from `state`, `active` or `sys_updated_on`.
4. **R3 contributes only when `resolved_at > opened_at`.** Equal or inverted
   intervals stay in `qualifying_count`, contribute nothing, and never become
   zero or negative. No `invalid_duration_count` field — the gap between
   qualifying and contributing already shows it.
5. **`captured_at` comes from the database statement clock**, per endpoint.
   `/open` and `/open/oldest` are separate snapshots and their values may
   differ — never assume or assert equality. `age_seconds` is computed in
   PostgreSQL from that same value; the frontend formats it and never computes
   age from `Date.now()`.
6. **A future `opened_at` is excluded and counted**, never clamped to zero.
7. **NULL is not zero.** Every average is
   `{average, unit, qualifying_count, contributing_count}` with `average: null`
   when nothing contributed.
8. **No range-scoped "excluded for a missing axis" count.** A record with no
   axis timestamp has no position on that axis (CV-13-002).
9. **Aggregate by `assignment_group` first, resolve names second.** Four-state
   `mapping_status`; conflicting names give `ambiguous` with **no name**. No
   lowest-`teams.id` selection (CV-13-001).
10. **Priority is a number**, displayed `עדיפות <n>`. No severity names.
    Unknown integers survive; NULL is its own bucket, sorted last.
11. **Unknown state values survive** as `מצב <n>`. Never dropped, never renamed.
12. **Open/closed comes from `active`**, not a hardcoded state list.
    `active IS NULL` is its own bucket and is not open.
13. **Range-opened facts are never filtered by current state.** A cancelled
    incident opened in the range still counts in R1, R4, R5 and the opened
    series.
14. **No sysid is presented as a name.** Not service, not customer, not person.
15. **Weeks start Sunday**, buckets are application-timezone, interior gaps are
    zero-filled. A one-sided trend is **not** empty — the other series is
    zero-filled; only an all-zero trend shows the empty state.
16. **No AI, search, RAG, embedding, gateway or classification** import or
    dependency. No Phase 10/11 owned table in any SQL.
17. **`SELECT` only**, and no endpoint returns unbounded rows.

---

## Backend work

1. Add `INCIDENT_STATE_LABELS: dict[int, str]` to `app/models/servicenow.py`;
   the keys are the raw integer `incident.state` identities, with no string
   coercion in the lookup.
2. Shared helpers — **preservation is the default.** Phase 13 is FINAL; do not
   modify it for aesthetic reuse. Extraction into
   `app/services/analytics/common.py` (bucket granularity/expression/series
   parameterised by axis, team resolution + `MAPPING_*`, `Average` and its
   builder) is permitted **only** if all five hold: identical semantics;
   no Phase 13 schema change; **zero** Phase 13 expected test values edited;
   mechanical relocation and imports only; full Phase 13 suite green.
   **Run Phase 13's suite before writing anything else** — 114 API and 65
   integration tests. If any expectation needs editing, **stop and duplicate the
   helper in Phase 14 instead.** Duplication is cheap; destabilising a FINAL
   phase is not.
3. `app/services/analytics/incident_activity.py`.
4. `app/schemas/incident_analytics.py`, reusing `MetricAverage`,
   `AppliedRange` and `MappingStatus`.
5. `app/api/routes/incident_analytics.py`; register in `app/api/router.py`.

---

## Frontend work

Replace only the `/statistics/incidents` placeholder.

- `pages/IncidentsPage.tsx`, split into **מדדים לתקופה שנבחרה** and
  **מצב נוכחי**, the latter stating
  `נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר.`
- `api/incidents.ts` with query keys carrying the normalised range for range
  queries and **no range at all** for snapshot queries; forward the
  `AbortSignal`. Changing the range must not alter a snapshot key, cancel a
  snapshot request or trigger a snapshot refetch.
- **Snapshot freshness: inherit the application defaults and add nothing.**
  `src/queryClient.ts` already sets `retry: 1`, `refetchOnWindowFocus: false`,
  `staleTime: 10_000`. No `refetchInterval`, no per-page override. Manual retry
  stays available through the panel's `נסה שוב`.
- Render `age_seconds` from the API. **No component may compute age from
  `Date.now()`** — the browser clock is not an authority on when the database
  was read.
- `api/incidentValidate.ts` — runtime shape checks; a malformed response fails
  that one query and renders that panel's error, never repaired into zeroes.
- `types/incidents.ts`, `features/incidents/{charts,formatting}.tsx`.
- Reuse `features/analytics/{Panel,DataTable}` unchanged.
- Every chart ships an accessible exact-value table behind `הצג נתונים`.
- Flip `implemented: true` for the route **last**, once the page works.

Do not touch AppShell, TimeRangeProvider, AI/Home or the Change Activity page.

---

## Tests

Implement **every category** in §31 — A through S — across three files:

- `backend/tests/schema/test_incident_analytics.py` (PostgreSQL-backed)
- `backend/tests/api/test_incident_analytics_api.py` (contract)
- `frontend/tests/IncidentsPage.test.tsx`

**No case count is prescribed.** Cover the categories; how many cases each needs
is your judgement. Prefer behavioural PostgreSQL fixtures over source-token
inspection; where only a structural check is possible, inspect **compiled SQL**
per CV-13-011/012. Derive the forbidden Phase 10/11 table set from the model
classes.

The categories that are easiest to skip and most important to keep:

- **A/B** opening and resolution authority — mutations swapping `opened_at` for
  `sys_created_on`, and `resolved_at` for `sys_updated_on`, must fail.
- **C** invalid intervals — equal and inverted must qualify without contributing.
- **G** a cancelled incident opened in range still counts.
- **H** crossed fixtures, and a mutation adding an envelope `axis_field` to
  `/summary` or `/trend` must fail.
- **I** a one-sided trend is non-empty.
- **J/K/L** snapshot range-independence, the database-side clock, future and
  missing `opened_at`, and no `Date.now()` age.
- **O** removing the `sys_id` tie-break must expose nondeterminism.

`TEST_DATABASE_URL` must be set and the integration tests must actually run —
a skip is not a pass. Report the counts.

---

## Performance verification

Build a synthetic incident corpus (5k / 100k / 500k, realistic resolved
fraction), capture the SQL off the engine while the real service functions run,
and record `EXPLAIN (ANALYZE, BUFFERS)` with and without a candidate index on
`resolved_at` — the one unindexed filter column.

Record the measured numbers in §28 **either way**. No functional or schema
migration is planned. An index on `resolved_at` is a **candidate only**: if
reproducible evidence shows a material benefit, an **index-only** migration is
permitted; if not, Phase 14 adds no migration. `incident` is written
continuously by the sync, so an index is a permanent write cost — Phase 13
measured the same shape and declined it, which makes that the expected outcome,
**not a pre-decided one**.

---

## Verification before stopping

```bash
# backend
python -m ruff check . && python -m ruff format --check .
python -m pytest -p no:randomly          # fixed order
python -m pytest                         # randomised
python -m alembic heads && python -m alembic current && python -m alembic check

# frontend
npm run test:run && npm run typecheck && npm run lint
npm run format:check && npm run build && npm run check:offline

git diff --check
```

Phase 10, 11, 12 and 13 suites must be green, with **no Phase 13 expectation
edited**.

---

## Phase 15+ boundary

No request, problem, Big Project, Activity Coordination, Grafana/DCI, Cloud
Teams or cross-dashboard work. Those routes keep their placeholders. Do not
build a generic dashboard engine — the three shared helpers named in §18 are
the whole of the intended reuse.

---

## Stop condition

Do **not** commit. Do **not** push. Do **not** mark Phase 14 FINAL. Do **not**
start Phase 15.

Leave the working tree uncommitted and return the §33-style implementation
report: what was built, the exact test counts, the query-plan evidence and the
migration decision, the regression results, and anything you deliberately did
not do. Then stop for independent review.
