# CloudVision — Phase 13 Claude Code Prompt

Implement **Phase 13 — Change Activity Statistics Dashboard** only.

Phases 01 through 12 are FINAL. Phase 12 passed independent Codex acceptance
and is closed. Preserve those accepted contracts.

---

## Repository gate

Before editing, verify:

```bash
git rev-parse --show-toplevel      # C:/VSCode Projects/CloudVision
git branch --show-current          # main
git rev-parse HEAD
git status --short                 # expected: clean, or the Phase 13 planning package only
git log --oneline --decorate -5
```

Require the CloudVision repository, branch `main`, and Phases 01–12 FINAL in
`docs/PHASES.md`. If the tree contains unexpected unrelated changes, STOP and
report.

---

## Read before editing

- `docs/phases/13/PHASE_13_IMPLEMENTATION.md` — the binding contract. Every
  metric's source, population, time axis, null rule and unit is already
  decided there. Do not re-invent business semantics.
- `docs/PHASES.md`, `docs/PROJECT_SPEC.md` §9 and §10
- `docs/phases/12/PHASE_12_IMPLEMENTATION.md` for the accepted time contract

Then inspect the real tree — do not trust any description, including the
plan's "current repository facts" table:

**Backend:** the `ChangeRequest` model and its indexes; Phase 06
`services/change_timing/` (especially `planned_duration`, `percentage_difference`
and `delay`); Phase 07 `services/change_classification/`; `Team` in
`models/organization.py`; `ChangeStateHistory`; `schemas/time_range.py`;
`api/router.py` and the existing route/service layering.

**Frontend:** `layout/AppShell.tsx`, `navigation/routes.ts`,
`pages/ComingSoonPage.tsx`, `features/time-range/*`, `api/client.ts`,
`queryClient.ts`, `styles/global.css`.

---

## What to build

The first real Cloud Statistics page, at the `/statistics/changes` route Phase
12 already reserves.

Required metrics — all computed in PostgreSQL:

1. Average unused percentage by team — `unused_percent_actual_db`
2. Average exceeded percentage by team — `exceeded_percent_actual_db`
3. Average delay duration by team — `duration_delay_db`
4. Count by change type — `change_type_db`

Accepted optional metrics: planned vs actual duration, on-time completion rate,
activity volume by team, change-type trend, longest delayed activities.

**Deferred — do not build:** top changed services (no local service
catalogue), reopened activity rate (observed-history denominator is not yet
truthful). §12 of the plan explains both.

---

## Non-negotiable rules

**PostgreSQL computes the metrics.** No average, count or rate is calculated in
React. The browser never downloads change rows to aggregate. The only endpoint
returning records is the bounded longest-delayed list.

**One time contract.** Reuse `TimeRangeDep` and `{from, to, timezone}`. Half-open
`>= from` / `< to`, everywhere. Do not create a second date schema, an inclusive
end, an end-of-day `23:59:59`, a browser-timezone reading, or a rolling-day
approximation of a calendar preset.

**Two time axes, each stated.** Execution-quality metrics use
`date_end_actual_db`; volume and mix metrics use `start_date`. §7 of the plan
gives the matrix and the reasoning. The UI must say which axis a panel uses.
Rows whose axis field is NULL are excluded *and counted*, never silently lost.

**A missing metric is not zero.** NULL never becomes 0. An empty group returns
`average: null`. Every average reports `qualifying_count` and
`contributing_count`.

**`unused_percent_actual_db` is the share of the planned window that was NOT
used.** Never label it utilisation — not in a field name, a Hebrew label, a
tooltip or a docstring. Phase 11 shipped that exact inversion as `CV-11-010`.

**`calendar_duration` is never the planned-duration authority.** Planned
duration is `end_date - start_date` per Phase 06.

**Team grouping is by stable identity** — `assignment_group`, never
display-name text. Aggregate first, then resolve names through a de-duplicated
`teams.servicenow_group_sys_id` mapping: that column has no unique constraint,
and a naive join before aggregating will inflate every number. Unmapped groups
and NULL groups get explicit buckets and are never dropped or given invented
names.

**Change type comes from `change_request.change_type_db`**, which only accepted
classifications set. NULL is an explicit "לא סווג" bucket. Rendering the
dashboard triggers no classification work.

**No AI on this page.** No `LLMGateway`, no `EmbeddingBackend`, no Phase 10
retrieval. These are deterministic SQL metrics.

**ServiceNow stays read-only.**

---

## Trend bucketing

If you build the trend, bucket in the **application timezone**, not UTC.

PostgreSQL's `date_trunc('week', ...)` starts on **Monday**. Phase 12's accepted
week is **Sunday–Saturday**. A plain `date_trunc('week')` produces a trend that
silently disagrees, by one day, with the filter that generated it. Align weeks
to Sunday explicitly and pin it with a test.

Granularity is deterministic by span: ≤ 31 days → day; ≤ 184 days → week;
otherwise month. Emit zero-count buckets explicitly, ordered chronologically
from the backend.

---

## Frontend

Replace the `/statistics/changes` placeholder and flip `implemented: true` in
`navigation/routes.ts`. Everything else Phase 12 built stays as it is: one
shell, one time filter — mounted by the shell for this route — one provider. Do
not touch `AppShell`, `AppNav`, the provider or AI/Home.

Loading shows no zero-valued chart. An empty range shows a truthful Hebrew
empty state. A failure shows a per-panel retry. A previous range's numbers are
never shown as belonging to a new one.

Query keys include the normalised range, so a superseded response cannot be
committed as the new range's data. Pass the query function's `AbortSignal` to
`fetch`. Do not build a custom request coordinator.

**Chart library:** the plan recommends Recharts v3 and explains why. Verify its
React 19 peer range at install time; if it does not hold, prefer ECharts core
behind a thin wrapper over an unmaintained React binding. One library only, no
runtime public-internet dependency, and add a bundle scan asserting no external
URL.

---

## Performance

Note that `date_end_actual_db` is **not** indexed and is the filter on every
execution-quality metric. Collect `EXPLAIN (ANALYZE, BUFFERS)` for each endpoint
against a realistic row count and report it. **Add no migration by default** —
propose an index only if a query plan demonstrates a real need.

---

## Tests

Build the matrix in §26 of the plan, and make the §27 mutation-sensitive tests
real. At minimum prove:

- a record exactly at `from` is included; exactly at `to` is excluded
- NULL metrics do not become zero, and an all-NULL group returns `null`
- unmapped and NULL teams appear as explicit buckets
- two team rows sharing one group sys_id do not inflate counts
- exact counts by change type, with an unclassified bucket
- week buckets start on Sunday and are application-local
- durations serialise as numeric seconds
- no ServiceNow write, no AI call, no classification triggered
- a stale old-range response cannot replace a newer range
- Phase 10, 11 and 12 suites stay green

Use a fixed clock for anything date-dependent. Do not claim a skipped
PostgreSQL test as passed.

---

## Phase 14+ boundary

Do not implement incident, request or problem analytics, Big Project, the
Activity Coordination calendar, Grafana/DCI, Cloud Teams editing, or
cross-dashboard analytics. Do not build a generic dashboard framework whose
only consumer is a future phase. Those routes keep their placeholders.

---

## Stop condition

Do **not** commit. Do **not** push. Do **not** mark Phase 13 FINAL. Do **not**
start Phase 14.

Return the implementation report in the template at §33 of the plan, then stop
for independent Codex review.
