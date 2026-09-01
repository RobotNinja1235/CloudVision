# CloudVision — Phase 13 Implementation Contract

- **Phase:** 13 — Change Activity Statistics Dashboard
- **Status:** FINAL — independently accepted, `CV-13-001`..`CV-13-012` resolved
- **Implementation commit:** `96fccd5` (`Complete Phase 13 change activity dashboard`)
- **Depends on:** Phases 01–12 FINAL, especially Phase 06 derived timing metrics, Phase 07 change classification, and the Phase 12 shared shell and time-range contract
- **Must not start:** Phase 14 or any later feature phase

---

## 1. Status

**Phases 01-12 FINAL. Phase 13 is FINAL. Phase 14 has NOT started.**

Implementation commit `96fccd5`. Independent product-correctness acceptance is
complete; `CV-13-001` through `CV-13-012` are all resolved and no blocking
findings remain.

This document began as a planning contract, written before any Phase 13 code
existed, so the implementation session would not have to invent business
semantics. That role has not changed: every metric below still carries a stated
source column, population, time axis, null rule and unit, and the sections after
this one remain the binding contract for the shipped dashboard.

### How it was accepted

Four independent review rounds, kept on the record because each finding was
real and the account of what was wrong is more useful than a tidy history.

1. **Implementation**, against the contract below.
2. **First review** — accepted the analytics architecture and raised ten
   findings, `CV-13-001`..`CV-13-010`. One correction pass resolved all ten,
   covering every runtime and product finding. The table below is that pass.
3. **Second review** — verified `CV-13-001`..`CV-13-008` and `CV-13-010`, and
   left `CV-13-009`: lifecycle and mapping documentation contradicting the
   implementation. A header nobody re-read, a status section written before the
   code existed, and a `mapped` definition claiming a unique `teams` row the
   schema cannot guarantee.
4. **Focused re-review** — accepted `CV-13-009` and raised `CV-13-011`. During
   the previous pass a patch script had truncated `test_analytics_api.py` to
   zero bytes (`open(path, "w")` truncates before validating its `newline`
   argument, and the file was untracked). It was rebuilt from the session
   transcript, saved patch scripts and pytest's node-id cache - but four
   rebuilt guards were weak enough to permit real regressions, checking source
   tokens where they should have checked behaviour. They were rewritten to
   inspect compiled SQL: type grouping proved against the `GROUP BY` clause,
   analytics statements proved `SELECT`-only against a capturing session and a
   live connection, and the lifecycle and mapping documentation guards given
   scoping that a contradiction cannot slip through.
5. **Final review** — raised `CV-13-012`: the Phase 10/11 owned-table guard
   listed three of the six owned tables, so a direct `SELECT ... FROM
   ai_messages` passed every check. The set is now derived from the model
   classes, with a companion test that fails if either module gains a table the
   guard does not cover.

All twelve findings are resolved. Phase 13 is FINAL.

### First-review corrections (CV-13-001..010)

| Finding | Correction |
|---|---|
| CV-13-001 | Conflicting team mappings report `mapping_status: "ambiguous"` with no name, replacing a lowest-`teams.id` tie-break. Identical display names across claimants remain `mapped` - the one objective equivalence. |
| CV-13-002 | `excluded_missing_axis` removed from every response, schema, type and panel. A NULL-axis record has no position on the axis, so no range can exclude it; the count never varied with the range. Per-metric `qualifying`/`contributing` retained. |
| CV-13-003 | Scheduled-axis panels disclose that they include cancelled activities. No filter added - the population was already correct, only unstated. |
| CV-13-004 | Summary cards gained a real error state with retry, so a failed request is no longer rendered like a quiet period. |
| CV-13-005 | Every chart family ships its exact values as a `<table>` behind a "הצג נתונים" disclosure, with units and qualifying counts. |
| CV-13-006 | Trend emptiness is decided by series, not bucket count; interior zero-fill preserved. |
| CV-13-007 | The offline scanner's claim narrowed to what it checks, strengthened to catch `XMLHttpRequest.open`, `.src =` and markup `src`/`href`, and given its own 15-test suite - including tests pinning what it deliberately does not detect. |
| CV-13-008 | A runtime shape check at the API boundary turns a malformed response into that panel's error instead of a render-time exception that unmounts the page. Invalid values are rejected, never repaired. |
| CV-13-009 | Documentation aligned with the implementation. First pass: six endpoints listed, `/volume` justified, team-resolution, missing-axis and cancellation semantics restated. Second pass (after re-review): stale live lifecycle declarations removed from `PHASES.md`, this document's header and §1, and the `mapped` definition in `PROJECT_SPEC.md` corrected to describe unambiguous display attribution rather than a unique Team row. |
| CV-13-010 | `scripts/benchmark_change_analytics.py` makes the query-plan evidence reproducible from the repository. |

---

## 2. Goal

Build the first real Cloud Statistics page: the Change Activity dashboard, at
the `/statistics/changes` route Phase 12 already reserves.

Every number comes from authoritative PostgreSQL aggregation over Phase 06
derived columns and the Phase 07 accepted classification. The browser receives
aggregates, never rows to add up.

---

## 3. Non-goals

Phase 13 does **not** implement incident, request or problem analytics, Big
Project, the Activity Coordination calendar, Grafana/DCI, Cloud Teams editing,
or cross-dashboard analytics. It does not build a generic dashboard framework
whose only consumer is a future phase — reusable pieces are fine where Phase 13
itself needs them.

It performs no model inference. Nothing on this page touches `LLMGateway`,
`EmbeddingBackend` or Phase 10 retrieval: these metrics are deterministic SQL,
and a number a model summarised is a worse number than one the database
computed.

---

## 4. Accepted dependencies

**Phase 06** owns `date_start_actual_db`, `date_end_actual_db`,
`duration_actual_db`, `unused_percent_actual_db`, `exceeded_percent_actual_db`
and `duration_delay_db`. Phase 13 aggregates them and **never recomputes them
differently**.

**Phase 07** owns classification. `change_request.change_type_db` is set only
by an accepted attempt (see §10).

**Phase 12** owns the time contract: `TimeRangeDep`, `{from, to, timezone}`,
half-open `>= from` / `< to`, boundaries computed in the configured application
timezone.

---

## 5. Current repository facts

Verified against the tree at `33312d7`. The implementation must re-verify
rather than trust this list, but these are the facts the plan is built on.

| Fact | Detail |
|---|---|
| Durations | `Interval` → Python `timedelta` (`duration_actual_db`, `duration_delay_db`, `calendar_duration`) |
| Percentages | `Numeric(12, 3)` → Python `Decimal`, deliberately uncapped |
| `sys_created_on` | **nullable and unindexed** |
| `sys_updated_on` | `NOT NULL`, indexed |
| `start_date` / `end_date` | nullable; composite `ix_change_request_planned_window (start_date, end_date)` |
| `date_start_actual_db` / `date_end_actual_db` | nullable, **not indexed** |
| `assignment_group` | raw ServiceNow sys_id, nullable, indexed |
| `change_type_db` | `String(64)`, FK → `change_type_values.key`, nullable, indexed |
| `business_service` | raw ServiceNow sys_id, **no local catalogue** |
| `teams.servicenow_group_sys_id` | nullable, **not unique, not indexed** |
| `change_type_values` | `key`, `display_name_en`, `display_name_he`, `sort_order`, `active` |
| `change_state_history` | `change_sys_id`, `previous_state`, `new_state`, `source_sys_updated_on`; indexed on `change_sys_id`, `new_state` |
| Frontend deps | React 19, React Router 7, TanStack Query 5 — **no chart library** |
| Route reserved | `/statistics/changes`, `usesTimeFilter: true`, `implemented: false`, `phase: 13` |

Two of these are traps and are treated as such below: `date_end_actual_db` has
no index (§24), and `teams.servicenow_group_sys_id` is not unique (§9).

---

## 6. Dashboard metric catalogue

Required by the accepted project contract:

1. Average unused percentage by team
2. Average exceeded percentage by team
3. Average delay duration by team
4. Count by change type

Accepted optional metrics (§12 explains each decision):

5. Planned vs actual duration by team
6. On-time completion rate
7. Activity volume by team
8. Change-type trend over time
9. Longest delayed activities

Deferred: top changed services, reopened activity rate.

---

## 7. Population and time-axis matrix

This is the heart of the contract. "All graphs honour the time filter" is not
a specification — *which timestamp decides membership* is.

Phase 13 uses **two axes**, because the dashboard answers two different kinds
of question, and forcing both onto one timestamp would make one of them wrong.

### Axis A — execution axis: `date_end_actual_db`

Used by every metric that describes *how an execution went*.

Those metrics are properties of a finished execution. `unused_percent`,
`exceeded_percent` and `duration_delay` do not exist until a change closes —
Phase 06 leaves them NULL. Bucketing them by planned start would place a change
that ran in January and closed in March into January, reporting a delay that
was not yet knowable there. "Activities completed in this period, and how they
went" is the operational question, and completion time is what answers it.

### Axis B — volume axis: `start_date` (planned start)

Used by every metric that describes *what was scheduled*.

A count by type is a question about the plan, not about execution quality. Most
of the corpus has no observed history at all — the historical import produces
none (Phase 06 `no_observed_history`) — so putting volume on the execution axis
would silently discard most changes. Planned start is available for
substantially more records, is what an operator means by "activities this
month", and is the leading column of an existing index.

`sys_created_on` was considered and rejected as the volume axis: it answers
"when was the ticket raised", which is a different question, and it is both
nullable and unindexed.

### The matrix

| # | Metric | Source | Population | Axis | Grouping | Null rule | Unit |
|---|---|---|---|---|---|---|---|
| 1 | Avg unused % | `unused_percent_actual_db` | completed executions | A `date_end_actual_db` | team | NULL excluded from the average, never coerced to 0 | percent, 3 dp |
| 2 | Avg exceeded % | `exceeded_percent_actual_db` | completed executions | A | team | as above | percent, 3 dp |
| 3 | Avg delay | `duration_delay_db` | completed executions | A | team | as above | seconds |
| 4 | Count by type | `change_type_db` | scheduled activities | B `start_date` | change type | NULL → explicit "unclassified" bucket | records |
| 5 | Planned vs actual duration | `end_date - start_date`, `duration_actual_db` | completed executions with a valid plan | A | team | rows with no valid planned duration excluded and counted | seconds |
| 6 | On-time rate | `duration_delay_db` | completed executions with non-NULL delay | A | overall + team | NULL delay excluded from **both** numerator and denominator, and reported | ratio 0–1 |
| 7 | Volume by team | `sys_id` count | scheduled activities | B | team | — | records |
| 8 | Type trend | `change_type_db` | scheduled activities | B | bucket × type | NULL → "unclassified" series | records |
| 9 | Longest delayed | `duration_delay_db` | completed executions | A | none (list) | NULL excluded | seconds |

### Questions this resolves explicitly

**"Does an activity spanning the whole selected range count?"** No — unless its
axis timestamp falls inside the range. These are point-in-time metrics, not
overlap metrics. Overlap semantics belong to the Phase 18 weekly calendar,
which has a genuine reason for them. Stating this matters because the two pages
will otherwise appear to disagree about the same week.

**"Planned start exists but the activity never completed."** It appears in
volume and type metrics (axis B) and is absent from execution-quality metrics
(axis A). That is correct: there is no delay to report for something still
running.

**"A record whose axis field is NULL."** Not in that metric's population -
and, per CV-13-002, **not reported as excluded from the selected range**
either. It has no position on the axis at all, so no window includes or
excludes it; the original corpus-wide count read as "N activities left out of
the period you chose", which was never true and never changed when the period
did.

The concern behind that field was real: a chart representing 60% of the data
looks exactly like one representing all of it. It is answered where it can be
answered truthfully - every average carries `qualifying_count` and
`contributing_count` for the selected population, and those do move with the
range. A corpus-wide data-quality census remains a legitimate thing to build,
as its own thing, clearly not scoped to a window.

**Cancelled changes** are included unless a later, explicit contract excludes
them. Phase 06 gives a cancelled change no timing rule, so it carries NULL
derived values and naturally falls out of axis-A metrics; it still counts as
scheduled work on axis B. Phase 18 owns cancellation filtering for the
calendar; Phase 13 does not invent a different rule, and the UI states that
cancelled activities are included in volume.

---

## 8. Null and unknown handling

The governing rule: **a missing metric is not zero.**

- `AVG` ignores NULL in PostgreSQL. That is the wanted behaviour, but it must
  be *visible*: every average response carries `qualifying_count` (rows in the
  population) and `contributing_count` (rows with a non-NULL metric). A team
  whose average rests on two of forty records must be readable as such.
- An empty group returns `average: null`, never `0`. The UI renders "אין
  נתונים" for that bar, not a zero-height bar.
- An empty range returns an empty series plus the applied range, and the UI
  shows a truthful empty state.
- Coverage is reported per metric as `qualifying_count` /
  `contributing_count`, both scoped to the selected range.

---

## 9. Team resolution contract

**Grouping key is `change_request.assignment_group`** — the stable ServiceNow
sys_id. Never the display-name text: names are edited locally and are not
identity, and grouping by them would merge or split teams silently.

Display name is resolved through `teams.servicenow_group_sys_id`.

**The hazard, stated because it is easy to miss:**
`teams.servicenow_group_sys_id` has no unique constraint. A naive
`LEFT JOIN teams ON teams.servicenow_group_sys_id = change_request.assignment_group`
before aggregating would multiply rows and inflate every count and average
whenever two team rows map to the same group.

**Required shape:** aggregate first, resolve second. Group by
`assignment_group`, then resolve names from a separate read of `teams`. A
duplicate mapping can then never change a number; at worst it changes a label.

**What that label may be** is decided by CV-13-001, and the state describes the
*label*, not the row.

`mapped` means the group resolves to one unambiguous display name. It does not
assert that a single authoritative `teams` row was identified - no
canonical-row rule exists in the model, and `servicenow_group_sys_id` has no
unique constraint, so in general no such row can be identified.

| Claimants | Names | Result |
|---|---|---|
| one active row | one name | `mapped`, that name |
| several active rows | all identical | `mapped`, the shared name |
| several active rows | differing | `ambiguous`, **no name at all** |
| none | — | `unmapped` |
| — (`assignment_group IS NULL`) | — | `none`, work ServiceNow never assigned |

Identical duplicates collapse because every candidate yields the same string:
there is no attribution decision to get wrong. Row-level duplication is still a
local data-hygiene problem, and this is not a claim that it has been fixed -
only that it cannot change what is shown.

The rejected alternative was picking the lowest `teams.id`. It is
deterministic, which is not the same as correct: nothing makes the older row
the true owner, and a confident wrong team name attached to another team's work
is worse than an admitted ambiguity, because the reader cannot see that it is
wrong. **No canonical-row selection occurs anywhere in the resolver.**

Buckets:

| Case | Behaviour |
|---|---|
| Mapped, active team | `team_name` = `display_name`, `team_id` = sys_id |
| `assignment_group` present, no mapping | explicit bucket, `team_name: null`, `team_id` = raw sys_id, flagged `mapped: false`. UI labels it "צוות לא ממופה" and may show the identity. **Never dropped, never given an invented name.** |
| `assignment_group IS NULL` | explicit bucket `team_id: null`, UI label "ללא צוות". **Never dropped.** |

Phase 13 introduces no ServiceNow write and no dependency on one.

---

## 10. Change-type authority

**Query `change_request.change_type_db` directly.**

Verified: `ChangeClassificationService` accepts an attempt only when
`confidence >= min_confidence`; a below-threshold attempt is stored with
`status = low_confidence` and `is_current = False`, and
`accept_classification` — the only writer of `change_type_db` — is reached only
for accepted attempts. So `change_type_db` already *is* the accepted-
classification authority. No join to `change_classifications`, no confidence
filter, and no risk of a low-confidence label reaching a chart.

Labels and ordering come from `change_type_values`: `display_name_he` for the
Hebrew UI, `sort_order` for a stable category order that does not jump around
as counts change.

`change_type_db IS NULL` is an explicit **"לא סווג"** bucket. It means "no
accepted classification" — unclassified, classification failed, or the model
was unavailable. It is never merged into another type and never hidden.

Loading the dashboard performs **no classification work**: no LLM call, no
queueing, no lazy backfill. Rendering a page must not mutate derived state.

---

## 11. Duration and percentage semantics

**Durations** are `INTERVAL` in the database. The API sends
`EXTRACT(EPOCH FROM ...)` — **seconds as a number** — because charts need a
numeric axis and `"2 days 4 hours"` cannot be plotted or compared. Formatting
into Hebrew text is the UI's job, reusing the existing formatting idiom from
Phase 11's structured renderer where it fits.

**Percentages** are `Numeric(12, 3)`. They are serialised with their precision
intact; no rounding in SQL. Rounding for display is the UI's decision, and the
API must not pre-empt it. `exceeded_percent_actual_db` is deliberately uncapped
— a 15-minute window that ran two days is 19 100 %, a real measurement — so
charts must not assume a 0–100 axis.

**`unused_percent_actual_db` is the share of the planned window that was NOT
used.** It is never labelled "utilisation" anywhere: in the API, in a Hebrew
label, in a tooltip or in a docstring. 20 % unused is a change that used 80 %
of its window, and the inverted label is a correct number attached to the
opposite claim. Phase 11 shipped exactly this defect (`CV-11-010`); Phase 13
does not repeat it. Suggested Hebrew label: **"אחוז הזמן שלא נוצל"**.

**`calendar_duration` is never the planned-duration authority.** Planned
duration is `end_date - start_date`, per Phase 06's `planned_duration`, which
returns NULL for a non-positive window rather than fabricating a divisor.
`calendar_duration` remains a mirrored source fact.

---

## 12. Optional metrics — accepted and deferred

**Planned vs actual duration — ACCEPTED.** Both values are authoritative:
planned from `end_date - start_date` (never `calendar_duration`), actual from
`duration_actual_db`. Delivered as grouped averages per team plus a contributing
count, not a scatter of every record — a scatter would need per-record data in
the browser, which §13 forbids for a first dashboard.

**On-time completion rate — ACCEPTED.** Defined exactly:
`on_time = duration_delay_db = INTERVAL '0'`. Phase 06 floors delay at zero
("how late has a floor"), so early completion is zero delay and counts as on
time. Denominator is completed executions with a **non-NULL** delay; a NULL
delay means no planned end existed, which is neither on time nor late, and is
excluded from both sides and reported separately.

**Activity volume by team — ACCEPTED.** Axis B, same team contract as §9.

**Change-type trend — ACCEPTED**, subject to §17's bucketing rules.

**Longest delayed activities — ACCEPTED.** A bounded list (default 10, hard cap
50) of real records with number, short description, team and delay. It doubles
as the traceability affordance in §23 at almost no cost.

**Top changed services — DEFERRED.** `business_service` is a raw ServiceNow
sys_id and CloudVision holds no local catalogue mapping it to a name — the same
limitation Phase 11 documented when it made service terms a clarification. A
chart of 32-character identities answers nothing, and inventing names is worse.
Revisit when a service catalogue exists.

**Reopened activity rate — DEFERRED.** It is *detectable* — an Implement
transition after a Closed transition in `change_state_history` — but the
denominator is the problem. History exists only for transitions CloudVision
observed, and the one-time historical import produces none. A "reopen rate"
computed over that corpus would look like a rate over all changes while
actually being a rate over the subset CloudVision has watched, and it would
drift as coverage grows. Defer until either the observed population is stated
as the denominator deliberately, or coverage is broad enough for the plain
reading to be true.

---

## 13. Backend architecture

```text
GET /api/analytics/changes/*        route: parse, delegate, serialise
        |
        v
services/analytics/change_activity.py    one function per metric,
        |                                 returns typed results
        v
PostgreSQL aggregation                    AVG / COUNT / GROUP BY
```

Rules:

- No substantial SQL in a route handler.
- No raw rows to the frontend for aggregation. The only endpoint returning
  records is the bounded longest-delayed list, which is a list *by definition*
  and is capped.
- No `LLMGateway`, no `EmbeddingBackend`, no Phase 10 retrieval.
- Short read transactions, following existing session conventions.
- Reuse `TimeRangeDep`; do not re-parse query parameters.

---

## 14. API endpoints

Following the existing convention (`/api/sync/servicenow/status`,
`/api/ai/chat`):

```text
GET /api/analytics/changes/summary          ?from&to&timezone
GET /api/analytics/changes/by-team          ?from&to&timezone
GET /api/analytics/changes/by-type          ?from&to&timezone
GET /api/analytics/changes/volume           ?from&to&timezone
GET /api/analytics/changes/trend            ?from&to&timezone
GET /api/analytics/changes/longest-delayed  ?from&to&timezone&limit
```

**Separate endpoints rather than one dashboard payload**, deliberately:

- The panels use *different populations and different time axes* (§7).
  Bundling them into one response invites a reader to assume one population.
- Each becomes a natural TanStack Query key, so cancellation and staleness
  work by default rather than needing coordination (§20).
- A slow trend query should not delay the summary cards.

Every endpoint consumes the identical `{from, to, timezone}` contract via
`TimeRangeDep`. No endpoint invents its own date parameters.

All are read-only `GET`. There is no Phase 13 write endpoint.

---

## 15. Response schemas

Typed Pydantic throughout — no `dict[str, Any]` dashboard payloads.

Shared shapes:

```text
AppliedRange        from, to, timezone            echoed back
MetricAverage       average: float | None
                    unit: "percent" | "seconds"
                    qualifying_count: int
                    contributing_count: int
TeamBucket          team_id: str | None
                    team_name: str | None
                    mapping_status: mapped | unmapped
                                  | ambiguous | none
TypeBucket          type_key: str | None
                    label_he: str
                    sort_order: int
```

Each response carries the applied range, the metric definition identifier and
the buckets. Enough for a chart to label itself without the frontend re-deriving
meaning; no duplication of source records.

---

## 16. SQL aggregation design

- Filter with `TimeRange.applies_to(column)` so the half-open bracket is
  written once and cannot drift to `<=`.
- Aggregate in one pass per endpoint; group by the stable identity column.
- Resolve team names **after** aggregating, against a de-duplicated mapping
  (§9).
- `AVG` on `Numeric` for percentages; `AVG(EXTRACT(EPOCH FROM interval))` — or
  `EXTRACT` of an interval average — for durations, chosen for exactness and
  documented.
- Count qualifying and contributing rows in the same query
  (`count(*)` vs `count(column)`), so the two can never disagree.

---

## 17. Timezone and trend bucketing

Buckets are computed **in the application timezone**, not UTC. A day boundary
in UTC would put three hours of every Israeli evening into the wrong day, and
the bars would silently disagree with the "Today" preset above them.

Pattern: `date_trunc(:unit, ts AT TIME ZONE :tz)`, converted back for output.

**The week trap, stated because it is silent:** PostgreSQL's
`date_trunc('week', ...)` starts on **Monday** (ISO). Phase 12's accepted week
is **Sunday–Saturday**. Verified on the development database: for
2026-08-12, `date_trunc('week')` yields Monday 2026-08-10 while the Phase 12
"Last week" preset starts Sunday 2026-08-09. A plain `date_trunc('week')` would
produce a trend that disagrees with the filter that generated it, off by one
day, with nothing to show for it.

Week buckets must therefore be Sunday-aligned explicitly — e.g. truncate to
day, then subtract `EXTRACT(DOW FROM ...)` days — and a test must pin it.

**Granularity is deterministic**, derived from the range span so that frontend
labels and backend buckets cannot disagree:

| Span | Bucket |
|---|---|
| ≤ 31 days | day |
| ≤ 184 days | week (Sunday-aligned) |
| otherwise | month |

Buckets are half-open like every other range. **Zero-count buckets are
returned explicitly** — the backend emits the full series so a quiet week is a
visible zero rather than a missing point the chart interpolates through.
Ordering is chronological, ascending, from the backend; the frontend does not
re-sort.

---

## 18. Frontend architecture

Replace the `/statistics/changes` placeholder with a real page, and flip
`implemented: true` in `navigation/routes.ts`. Everything else in the shell
stays exactly as Phase 12 left it — no second shell, no second time filter, no
change to `AppShell`, `AppNav` or the provider.

```text
ChangeActivityPage
  ├── page title + applied-range summary
  ├── summary cards        (from /summary)
  ├── AverageByTeamChart   ×3   unused % / exceeded % / delay
  ├── CountByTypeChart
  ├── VolumeByTeamChart
  ├── TypeTrendChart
  └── LongestDelayedTable
```

The time filter is already mounted by the shell for this route
(`usesTimeFilter: true`); the page reads the resolved range through
`useTimeRange()` and must not render its own copy of the control.

Existing RTL design language and CSS conventions. AI/Home is not touched.

---

## 19. Chart library decision

**Recommend Recharts (v3 or later).**

Evaluated against what this dashboard actually needs:

| Criterion | Assessment |
|---|---|
| React 19 | Recharts 3.x declares React 19 support; 2.x did not |
| TypeScript | first-class types, no `@types` package |
| Chart types | bar, horizontal bar, line, stacked — covers every planned chart |
| RTL | SVG with explicit label placement; axis orientation is configurable |
| Accessibility | renders SVG, not canvas, so text is in the DOM and reachable |
| Responsive | `ResponsiveContainer` |
| Idiom | declarative React components, matching the plain-CSS/React style already in the repo |
| Closed network | plain npm dependency, no runtime fetch |

Rejected: `echarts-for-react`, whose React 19 support is uncertain and whose
imperative wrapper fits the codebase poorly; Chart.js, which renders to canvas
and puts every label out of reach of the accessibility tree.

**Conditions on the implementation:**

- Verify the React 19 peer range at install time. If it does not hold, prefer
  ECharts core behind a thin local wrapper over an unmaintained React binding —
  do not force an incompatible peer.
- No runtime public-internet dependency: no CDN, no webfont fetch, no remote
  telemetry. Add a test asserting the built bundle contains no external URL,
  following the Phase 11 bundle-scan precedent.
- One library only.

---

## 20. Query, cache and cancellation behaviour

Query keys include the **normalised range**, not the preset name:

```text
["analytics", "changes", "by-team", { from, to, timezone }]
```

Because the key changes with the range, TanStack Query treats a new range as a
different query — an in-flight response for the old range can never be
committed as the new range's data. That is the property to test.

- Pass the query function's `AbortSignal` to `fetch` so superseded requests are
  actually cancelled rather than merely ignored.
- Do not build a bespoke request coordinator.
- Keep the existing `queryClient` defaults; do not weaken `retry` or
  `refetchOnWindowFocus` for this page.
- While a new range is loading, previous-range values must not be displayed as
  though they belong to the new range. Either clear or visibly mark the panel
  as loading — never leave a stale number looking current.

---

## 21. Loading, empty and error states

| State | Behaviour |
|---|---|
| Loading | skeleton or spinner. **No zero-valued chart**, ever — a bar chart of zeroes is indistinguishable from real data showing nothing happened |
| Empty range | truthful Hebrew empty state naming the applied range |
| Empty group | `average: null` renders "אין נתונים", not a zero bar |
| Backend error | per-panel error with retry; the rest of the dashboard keeps working |
| Partial | each panel owns its own state. Phase 13 does **not** implement a partial-success aggregate response |

---

## 22. RTL and accessibility

Hebrew labels throughout, inside the shell's existing RTL context. Technical
identifiers (change numbers, unmapped group sys_ids) get explicit `dir="ltr"`
so the bidirectional algorithm cannot reorder them, following the Phase 11
`.technical` precedent. Charts carry accessible names; the longest-delayed
table is a real `<table>` with headers. Every interactive control is keyboard
reachable with a visible focus ring.

---

## 23. Traceability

Aggregates stay explainable without building a drill-down product:

- every response states its metric definition, applied range and time axis;
- every average carries qualifying and contributing counts;
- every bucket carries its stable grouping identity, not just a label;
- the longest-delayed table shows real change numbers, which is the concrete
  path from a chart to the records behind it.

No per-point `sys_id` lists, and no cross-linking feature beyond the above.

---

## 24. Performance and query-plan verification

Planned filters and groupings against the indexes that exist:

| Column | Use | Index today |
|---|---|---|
| `start_date` | axis B filter | leading column of `ix_change_request_planned_window` |
| `assignment_group` | grouping | `ix_change_request_assignment_group` |
| `change_type_db` | grouping | `ix_change_request_change_type_db` |
| `date_end_actual_db` | axis A filter | **none** |

`date_end_actual_db` is the one plausible gap, and it is the filter on every
execution-quality metric.

**No speculative migration.** During implementation, collect `EXPLAIN
(ANALYZE, BUFFERS)` for each endpoint against a realistic row count and record
it in the implementation report. Propose an index on `date_end_actual_db` only
if a plan demonstrates a real problem — at the corpus sizes this project
expects, a sequential scan may be entirely adequate, and an unused index is a
write cost forever.

---

## 25. Migration decision

**No migration in Phase 13.** All metrics come from existing columns. A
migration is added only if §24 produces query-plan evidence, and then it is an
index, never a schema change.

### How to reproduce this

```bash
python scripts/benchmark_change_analytics.py --rows 500000 --compare-index --repeats 3
python scripts/benchmark_change_analytics.py --rows 500000 --show-plan by-team   # full plans
```

The script builds a disposable database (its name must contain `perf`,
`scratch` or `bench`, so it cannot touch `cloudvision`), migrates it to head,
loads a synthetic corpus, then runs **the six real service functions** and
captures the SQL off the SQLAlchemy engine before explaining it. What is
measured is therefore the SQL that ships, not a hand-written approximation.
The candidate index is created directly and dropped in a `finally` block;
`alembic/` is not involved and is unchanged.

Corpus shape: 120 assignment groups, the seven real `change_type_values` keys,
and 75% of records carrying an execution end - so the axis-A filter is
selective rather than a no-op. Selected window: 1 June - 1 September 2024
(`Asia/Jerusalem`), which is ~49,000 of ~375,000 completed rows.

### What was measured

| Corpus | Whole page (6 endpoints) |
|---|---|
| 5,000 | 3.1 ms |
| 100,000 | ~59 ms |
| 500,000 | 182.6-194.7 ms over three runs |

The axes behave exactly as §24 predicted:

- **Axis B (`start_date`)** - `by-type`, `volume`, `trend` - is served by
  `ix_change_request_planned_window`, via a bitmap index scan.
- **Axis A (`date_end_actual_db`)** - `by-team`, `longest-delayed`, and the
  completed half of `summary` - has no index, and the planner chooses a
  **parallel sequential scan**.

### The candidate index, built and measured

At 500,000 rows, three runs each:

| | Whole page |
|---|---|
| without an index on `date_end_actual_db` | 182.6 / 191.1 / 194.7 ms |
| with it | 179.9 / 178.7 / 175.8 ms |

Roughly 10 ms on a ~190 ms page, at a corpus size chosen to be pessimistic.

The index cannot do better, and the plan says why. The window selects ~49,000
scattered rows out of ~375,000; the resulting bitmap heap scan still visits
essentially every page of the table (10,695 shared hits + 132 reads, against
10,807 hits for the parallel sequential scan). The aggregates read
`unused_percent_actual_db`, `exceeded_percent_actual_db` and
`duration_delay_db`, which the index does not carry, so no index-only path
exists either.

**Decision: no index.** `change_request` is written continuously by the
ServiceNow synchronisation, so this would be a write cost on every upsert,
forever, in exchange for single-digit milliseconds - on a page whose slowest
single statement (the trend query, ~56 ms) is on the *other* axis and would not
benefit at all. §24's criterion, "only if a plan demonstrates a real problem",
is not met.

Revisit if the corpus greatly exceeds 500,000 rows, or if a future endpoint
needs execution-end rows *ordered* rather than aggregated - that is the access
pattern which would actually reward the index.

---

## 26. Test matrix

### Backend

**Time range**
- `>= from` / `< to` honoured on every endpoint
- a record exactly at `from` is **included**
- a record exactly at `to` is **excluded**
- boundaries interpreted in the application timezone
- a DST-adjacent range behaves correctly
- an empty range returns empty series plus the applied range

**Required metrics**
- average unused / exceeded / delay by team, against hand-computed fixtures
- NULL metric values are excluded from averages and **never become 0**
- a team whose every value is NULL returns `average: null`
- `qualifying_count` and `contributing_count` are both correct and can differ
- exact counts by change type
- `change_type_db IS NULL` produces the unclassified bucket
- a low-confidence classification never appears as a type

**Grouping**
- mapped team resolves to its display name
- unmapped `assignment_group` produces an explicit bucket, not a drop
- `assignment_group IS NULL` produces an explicit bucket, not a drop
- **two team rows sharing one `servicenow_group_sys_id` do not inflate counts**

**Axes**
- a change completed inside the range but planned outside appears in axis-A
  metrics and not in axis-B metrics — and the reverse
- a change spanning the whole range but starting before it does not appear
- a record with no axis timestamp is absent from the population and is **not**
  reported as excluded from the range (CV-13-002)

**Trend**
- day / week / month granularity chosen deterministically by span
- **week buckets start on Sunday**, not Monday
- buckets are computed in the application timezone, not UTC
- zero-count buckets are present
- ordering is chronological

**Serialisation and safety**
- durations serialise as numeric seconds
- percentages keep three decimals and are not pre-rounded
- no ServiceNow write occurs
- no LLM or embedding call occurs while serving a dashboard request
- no classification is triggered by rendering

### Frontend

- the `/statistics/changes` placeholder is gone and the real page renders
- the shared time filter is present, mounted by the shell
- changing the preset changes the query key and issues a new request
- charts and cards render from API data
- loading state shows no zero-valued chart
- empty range shows a truthful Hebrew empty state
- backend error shows a retryable per-panel error
- Hebrew RTL labels; identifiers stay LTR
- unmapped and null team buckets are labelled honestly
- **a stale response for an old range cannot replace a newer range**
- navigation, other routes and AI/Home are unaffected

### Cross-phase

- Phase 06 derived values are consumed unchanged
- `change_type_db` is the classification authority
- `TimeRangeDep` is the only time contract
- Phase 11 assistant suites stay green and untouched
- no Phase 14+ feature exists

---

## 27. Mutation-sensitive tests

Each must fail if the defect is introduced:

| # | Mutation | Caught by |
|---|---|---|
| 1 | `< to` becomes `<= to` | boundary test with a record exactly at `to` |
| 2 | an average is computed in React | API contract test asserting the endpoint returns the average |
| 3 | NULL unused % becomes 0 | all-NULL team returns `average: null` |
| 4 | unused % labelled "utilisation" | label assertion, in API and UI |
| 5 | teams grouped by display-name text | duplicate-name / stable-identity test |
| 6 | unmapped teams dropped | explicit-bucket test |
| 7 | a record exactly at `to` counted | boundary test |
| 8 | trend bucketed in UTC | timezone bucket test |
| 9 | `calendar_duration` used as planned duration | planned-vs-actual fixture where the two differ |
| 10 | low-confidence classification treated as accepted | classification authority test |
| 11 | all rows fetched to the browser | response-shape test asserting aggregates, and a payload-size guard |
| 12 | an LLM call on dashboard load | gateway-not-called assertion |
| 13 | a second time-range contract introduced | endpoint signature test asserting `TimeRangeDep` |
| 14 | an old-range response replaces a newer range | query-key/cancellation test |

Additionally: a Monday-aligned week bucket must fail the Sunday-alignment test.

---

## 28. Phase 11 and 12 regressions

Re-run and keep green: the Phase 11 assistant/API/search suites, the Phase 10
search suites, the Phase 12 shell, navigation, provider, selector and preset
suites, and the full backend in both fixed and randomised order.

No file under `backend/app/services/assistant/` or `frontend/src/features/ai/`
should change. The dashboard time filter must not enter an assistant request.

---

## 29. Phase 14+ boundary

No incident, request or problem analytics; no Big Project; no Activity
Coordination calendar; no Grafana/DCI; no Cloud Teams editing; no
cross-dashboard analytics. Those routes keep their placeholders. Do not build a
generic "dashboard engine" for phases that have not started.

---

## 30. Acceptance criteria

1. `/statistics/changes` renders a real dashboard inside the Phase 12 shell.
2. Average unused %, exceeded % and delay by team are computed in PostgreSQL.
3. Count by change type is computed in PostgreSQL from `change_type_db`.
4. Every metric's time axis matches §7 and is stated in the UI.
5. Half-open `>= from` / `< to` everywhere; `TimeRangeDep` is the only contract.
6. NULL metrics never become zero; averages expose contributing counts.
7. `unused_percent_actual_db` is never presented as utilisation.
8. Team grouping is by stable identity; unmapped and null buckets are explicit.
9. Duplicate team mappings cannot inflate a number.
10. Trend buckets are application-local, Sunday-aligned weeks, with explicit zeros.
11. `calendar_duration` is not the planned-duration authority.
12. No AI, embedding or retrieval call serves a dashboard metric.
13. No ServiceNow write.
14. No migration, unless §24 evidence justifies an index.
15. Loading, empty and error states are truthful; no fake zeroes.
16. A stale range response cannot be shown as current.
17. Phase 11 and Phase 12 regressions are green and untouched.
18. No Phase 14+ implementation.
19. Documentation matches the implemented contract.
20. Working tree left uncommitted for independent review.

---

## 31. Verification commands

```bash
# backend
python -m ruff check .
python -m ruff format --check .
python -m pytest -p no:randomly       # fixed order
python -m pytest                      # randomised order (pytest-randomly)
python -m alembic heads && python -m alembic current && python -m alembic check

# frontend
npm run test:run
npm run typecheck
npm run lint
npm run format:check
npm run build
npm run check:offline                 # no external host in the built bundle

git diff --check
```

`TEST_DATABASE_URL` must point at the disposable development database.
PostgreSQL-backed tests must actually run — a skip is not a pass. Confirm the
count, not just the absence of failures: without the variable set the suite
reports 1,354 passed and 783 *skipped*, and that is not a verified backend.

`pytest-randomly` is declared in the `dev` extra rather than assumed. Randomised
order is the step that catches state leaking between database-backed tests, and
a step that only runs if a developer happens to have the plugin installed is not
a step. `alembic check` reports drift only against a database at head; run it
against the test database, which the suite migrates.

`npm run check:offline` scans the built bundle for absolute URLs against a
small, annotated allowlist. CloudVision runs without a route to the internet, so
a chart library that quietly fetches a font would fail in production and nowhere
else.

---

## 32. Documentation deliverables

Maintain `docs/phases/13/PHASE_13_PROMPT.md` and this file. Update
`docs/PHASES.md` status. Update `docs/PROJECT_SPEC.md` §10 only where Phase 13
resolves a genuine contract ambiguity — the time-axis matrix, null and grouping
rules, trend bucketing, and the classification authority. Do not rewrite stable
project history.

---

## 33. Implementation report template

```text
# PHASE 13 IMPLEMENTATION REPORT

## 1. Repository state
## 2. Metric catalogue as implemented
## 3. Time-axis matrix as implemented
## 4. Null and unknown handling
## 5. Team resolution
## 6. Change-type authority
## 7. Duration and percentage serialisation
## 8. Optional metrics included / deferred
## 9. Backend architecture and endpoints
## 10. SQL aggregation and query plans (EXPLAIN evidence)
## 11. Trend bucketing and timezone proof
## 12. Frontend architecture
## 13. Chart library chosen and why
## 14. Query keys, cancellation and staleness
## 15. Loading / empty / error states
## 16. RTL and accessibility
## 17. Traceability
## 18. Migration decision and evidence
## 19. Backend test results
## 20. Frontend test results
## 21. Mutation-sensitive test evidence
## 22. Phase 10/11/12 regression results
## 23. Phase 14+ boundary proof
## 24. Documentation changes
## 25. git diff --check
## 26. git status --short / git diff --stat
## 27. Known limitations and deferred work
```

That review gate has been passed: independent product-correctness acceptance is
complete, `CV-13-001` through `CV-13-012` are resolved, and **Phase 13 is
FINAL**. See §1 for the chronology.

---

## Superseded in part by the ChangeForge amendment

This phase remains **historically FINAL**. Specific Change-related contracts in
it are superseded by the accepted ChangeForge amendment:

[`docs/phases/fixservicenow/fixservicenow.implementation.md`](../fixservicenow/fixservicenow.implementation.md)

ChangeForge is **accepted and implemented**; its controlled cutover has not
been run against any environment. What it changes for this phase is listed in
the amendment matrix in `docs/PHASES.md`. Everything
here that ChangeForge does not name remains in force, and Incident, Problem and
Request Item behaviour is unaffected except where a shared structure was
refactored to leave them intact.
