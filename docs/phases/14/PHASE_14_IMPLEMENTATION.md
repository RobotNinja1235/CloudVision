# CloudVision — Phase 14 Implementation Contract

- **Phase:** 14 — Incident / Ticket Statistics Dashboard
- **Status:** PLANNED — READY TO IMPLEMENT. No Phase 14 code exists.
- **Depends on:** Phases 01–13 FINAL, especially the Phase 02/03 incident schema, the Phase 04/05 import and sync, the Phase 12 shared shell and time-range contract, and the Phase 13 analytics architecture
- **Must not start:** Phase 15 or any later feature phase

---

## 1. Status

**Phase 14 is FINAL.** Implementation commit `514a97c`
(`Complete Phase 14 incident dashboard`). `CV-14-001` through `CV-14-007` are
resolved and no BLOCKER, P1 or P2 findings remain.

This document is the binding contract for what was built. Every metric below
has a stated source column, population, time axis, null rule and unit, and
every one was checked against the schema and the data actually in the
repository rather than against what ServiceNow usually has — which is why the
implementation session did not have to invent business semantics.

Planning baseline: `main` at `75fb6a4` (`Mark Phase 13 final`), working tree
clean.

---

## 2. Scope

One page: the Incident / Ticket dashboard at `/statistics/incidents`, replacing
the Phase 12 placeholder. Read-only analytics computed in PostgreSQL from the
mirrored `incident` table.

Out of scope, and not to be pulled forward: the Request dashboard (Phase 15),
Problem dashboard (Phase 16), Big Project (17), Activity Coordination (18),
Grafana/DCI (19+), Cloud Teams (21) and cross-dashboard analytics (22).

---

## 3. Repository baseline

Schema facts verified against the live schema. Row counts and population
percentages throughout this document are **observations of the current
development dataset**, recorded to show the reasoning was grounded — not
business rules. The implementation must stay correct when they change: a
column that is 0% populated today may be populated tomorrow, and a rule that
silently depends on today's distribution is a defect.

| Fact | Value |
|---|---|
| HEAD | `75fb6a4` (`Mark Phase 13 final`) |
| Incident model | `app/models/servicenow.py::Incident` |
| Table | `incident` |
| Rows in the development database *(observation)* | 50 |
| Incident state history table | **does not exist** |
| Local catalogue for company / caller / service | **does not exist** |
| `teams` rows in the development database *(observation)* | 0 |

---

## 4. Accepted dependencies on Phases 01–13

- **Phase 02/03** — the incident dataset is `verified`, its internal name is
  `incident`, and its state field is `state` with verified choice metadata.
- **Phase 04/05** — incidents are in `IMPORT_ORDER` and `SYNC_ORDER`, so the
  mirror is populated and kept current. `sys_updated_on` drives the watermark.
- **Phase 12** — `TimeRangeDep`, the `{from,to,timezone}` contract, the shell,
  the shared filter, Hebrew RTL, and the navigation table.
- **Phase 13** — the analytics architecture: aggregate-then-resolve team
  identity, the four-state mapping contract, NULL-is-not-zero averages with
  coverage counts, application-timezone Sunday-aligned trend bucketing,
  panel state discipline, accessible data tables, runtime response validation,
  and the measure-before-you-index precedent.

ServiceNow remains strictly read-only. Nothing in Phase 14 writes to it.

---

## 5. Actual incident schema inventory

From `app/models/servicenow.py` (`ServiceNowMirror` + `Incident`) and confirmed
against the live table. **This is the complete set of facts available. No field
outside this table may be assumed.**

| Column | Type | Nullable | Indexed | Populated (dev, n=50) |
|---|---|---|---|---|
| `sys_id` | varchar(32) | no (PK) | PK | 50 |
| `sys_created_on` | timestamptz | yes | no | 50 |
| `sys_updated_on` | timestamptz | **no** | yes | 50 |
| `number` | varchar(64) | yes | yes | 50 |
| `state` | integer | yes | yes | 50 |
| `active` | boolean | yes | no | 50 |
| `short_description` | text | yes | no | 50 |
| `description` | text | yes | no | — |
| `assignment_group` | varchar(32) | yes | yes | 36 |
| `assigned_to` | varchar(32) | yes | no | — |
| `priority` | integer | yes | yes | 50 |
| `urgency` | integer | yes | no | 50 |
| `impact` | integer | yes | no | 50 |
| `opened_at` | timestamptz | yes | **yes** | 50 |
| `resolved_at` | timestamptz | yes | **no** | 25 |
| `caller_id` | varchar(32) | yes | no | — |
| `company` | varchar(32) | yes | no | 40 |
| `business_service` | varchar(32) | yes | no | **0** |
| `comments` | text | yes | no | — |
| `work_notes` | text | yes | no | — |

### Sync field contract

`app/services/servicenow/datasets.py::INCIDENT_FIELDS`:

- `opened_at` is `required=True`, mapped only from `opened_at`.
- `resolved_at` is optional and mapped from `("resolved_at", "closed_at")` —
  the stored value is the instance's resolution time from whichever of those
  the instance provides.
- `priority` is `required=True`; `urgency` and `impact` are optional.
- `state` is `required=True` (from `COMMON_FIELDS`).
- `active` is documented as "Whether the record is open".

### Current development dataset observations

**These are observations, not invariants.** They are recorded because they are
what made the metric choices defensible, and every one of them may change. No
implementation rule may depend on them holding.

- `opened_at` differs from `sys_created_on` in 47 of 50 rows. That is the
  evidence they are genuinely different facts; the *rule* is that `opened_at`
  is the business event, and it holds however many rows happen to agree.
- Zero rows currently have `resolved_at < opened_at`. The implementation must
  still handle that case correctly (§17) — a clean sample is not a constraint.
- Zero rows are currently resolved-but-active or inactive-without-`resolved_at`.
  The implementation must not assume that consistency.
- `state`, `priority` and `active` currently have no NULLs. Every one of them is
  nullable in the schema, and each has an explicit NULL rule below.
- `business_service` is currently 0% populated and `teams` is currently empty.
  Both are reasons to defer, not permanent facts.

---

## 6. Source-field authority

| Question | Authoritative field | Never use |
|---|---|---|
| When was the ticket raised? | `opened_at` | `sys_created_on`, `sys_updated_on` |
| When was it resolved, as currently recorded? | `resolved_at` | `sys_updated_on`, `state` alone |
| Is it open now? | `active` | inference from `sys_updated_on` recency |
| What lifecycle state? | `state` + verified choices | raw integer with an invented name |
| What ServiceNow priority value is stored? | `priority` | invented severity names, or an inferred severity ranking |
| Which team? | `assignment_group` | `assigned_to`, display-name text |

**`sys_updated_on` is never a business event timestamp.** It is the sync
watermark. A record touched by an unrelated field edit would otherwise appear
to have been "resolved" on the day someone fixed a typo.

### `resolved_at` is current-mirror authority, not event history

This distinction is load-bearing and easy to lose.

CloudVision stores **one synchronised row per incident**. It does not store
incident transition history — there is no incident equivalent of
`change_state_history`. So `resolved_at` means exactly one thing:

> the resolution or closure timestamp **currently mirrored** on the incident
> row, taken from the accepted `("resolved_at", "closed_at")` source mapping.

It does **not** mean "every resolution event that occurred". R2 and R3 are
therefore statements about the current state of the mirror, filtered by the
timestamp that mirror currently holds — not counts of historical transitions.

**Reopened incidents.** If an incident was resolved, reopened, and resolved
again, Phase 14 sees only what the current row says. The earlier cycle is not
recorded anywhere in CloudVision and cannot be recovered. A reopened incident
participates in R2 and R3 solely according to the resolution timestamp its
current row carries, and no history may be synthesised from `state`, `active`
or `sys_updated_on` to fill the gap.

This is a limitation of the mirror, not of the query. It is stated in the
document, in the API semantics and in the UI subtitle, so nobody reads R2 as a
throughput count of resolution events.

---

## 7. State semantics

Discovery (`tests/fixtures/servicenow_discovery.json`, `tables.incidents`)
verified `state_field: "state"` with six choices from `choice_metadata`:

| Raw | Verified display | Open? | Proposed Hebrew |
|---|---|---|---|
| 1 | New | yes | חדש |
| 2 | In Progress | yes | בטיפול |
| 3 | On Hold | yes | בהמתנה |
| 6 | Resolved | no | נפתר |
| 7 | Closed | no | סגור |
| 8 | Canceled | no | בוטל |

**Implementation:** add `INCIDENT_STATE_LABELS: dict[int, str]` to
`app/models/servicenow.py`, beside the existing `CHANGE_STATE_LABELS`. The keys
are the raw integer `incident.state` identities; do not stringify them for the
lookup. `CHANGE_STATE_LABELS` remains the accepted precedent for a code-level
state label constant. **No migration
and no seeded lookup table** — the change-type catalogue exists because Phase 07
*derives* those values; incident states are mirrored source facts with verified
choices, so a constant is the honest home for them.

Two rules:

- The raw integer travels with every bucket as the grouping identity. The
  Hebrew string is a CloudVision display choice layered over the verified
  English display value, and the response says so by carrying both.
- A state value not in the table is **not** dropped and **not** renamed. It is
  shown as its raw number with a label of `מצב <n>`. The instance can add a
  choice at any time, and a dashboard that silently discards those records
  would under-report without any visible symptom.

**Open/closed is decided by `active`, not by a hardcoded state list.** `active`
is the field the sync contract documents as "whether the record is open", and
it will not drift if the instance adds a state. `active IS NULL` is an explicit
unknown bucket, never silently counted as either.

---

## 8. Time and population model

Two range axes, and one deliberate non-range population.

| Axis | Column | Question it answers |
|---|---|---|
| **A — opened** | `opened_at` | what arrived in this period |
| **B — resolved (current mirror)** | `resolved_at` | which incidents currently carry a resolution timestamp in this period |
| **S — snapshot** | *(none)* | what is true right now |

Membership on both range axes is half-open, in the range's timezone, via
`TimeRangeDep` and `range_.applies_to(column)`:

```
column >= from AND column < to
```

Membership is by point, not overlap. An incident opened before the window and
resolved inside it is in axis B and not in axis A — which is correct, and is
exactly why the two counts are never presented as one number.

A record with a NULL axis timestamp has no position on that axis, so no window
includes or excludes it. **Phase 14 carries no range-scoped "excluded for a
missing axis" count**, for the reason settled by CV-13-002.

---

## 9. Current snapshot versus selected range — the decision

**Option C: both, in two visually and semantically separated sections.**

The reasoning matters, because option B was tempting.

CloudVision stores no incident state history. `change_state_history` exists for
changes only; there is no incident equivalent. So the state of the backlog at
an arbitrary past instant **cannot be reconstructed**, and any panel claiming to
show it would be fiction. That rules out "open incidents over time", "backlog
trend" and "age distribution as of date X".

But "how many are open right now" is both the most operationally useful
incident question and *truthfully answerable* from `active`. Dropping it to
keep the page uniformly range-scoped would remove real information to preserve
a tidy rule.

So the page has two sections, and the separation is enforced, not implied:

- **מדדים לתקופה שנבחרה** — every panel range-filtered, each stating its axis.
- **מצב נוכחי** — not filtered by the time range at all. The section header says
  so in words: *"נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר."* Snapshot
  endpoints **do not accept** `from`/`to`/`timezone` at all, so the separation
  is enforced by the API surface and not merely by a caption.

A snapshot panel must never sit inside the range section, and a range panel
must never appear under the snapshot header.

---

## 10. Required metrics

Six range metrics and two snapshot metrics. Every one is computable from §5.

### Range section — axis stated per panel

| # | Metric | Source | Population | Axis | NULL rule | Unit | Grouping |
|---|---|---|---|---|---|---|---|
| R1 | Incidents opened | `count(*)` | opened in range | A `opened_at` | n/a | records | none |
| R2 | Incidents resolved *(current mirror)* | `count(*)` | rows whose currently mirrored `resolved_at` is in range | B `resolved_at` | rows with no `resolved_at` are simply not in this population | records | none |
| R3 | Average resolution duration | `avg(resolved_at - opened_at)` | R2's population | B `resolved_at` | see §10.1 — only a positive interval contributes | seconds | none |
| R4 | Opened by team | `count(*)` | opened in range | A `opened_at` | NULL group is its own bucket | records | `assignment_group` |
| R5 | Opened by priority | `count(*)` | opened in range | A `opened_at` | NULL priority is an explicit bucket | records | `priority` |
| R6 | Opened vs resolved trend | two series | see below | A **and** B | zero-filled buckets | records | time bucket |

**R2 detail.** This counts **current mirrored rows** whose currently stored
resolution timestamp falls in the range:

```sql
resolved_at >= :from AND resolved_at < :to
```

It is not a count of resolution *events*. An incident resolved, reopened and
resolved again contributes once, according to whatever its current row says.
See §6 — the mirror holds no transition history, so no other reading is
available, and the UI wording says so rather than implying throughput.

**R3 detail.** The duration is `resolved_at - opened_at`, in seconds, averaged
in PostgreSQL over R2's population. It is filtered on axis B — "of the incidents
whose recorded resolution falls in this period, how long did they take".
Filtering it on axis A would report a duration for a period whose slow tickets
have not been resolved yet, which flatters the number precisely when things are
going badly.

### 10.1 R3 contributor rule — binding

A row contributes a duration to the average only when **all three** hold:

```
opened_at   IS NOT NULL
resolved_at IS NOT NULL
resolved_at >  opened_at        -- strictly greater
```

Everything else is a data-quality fact, and is kept visible rather than
smoothed away:

| Row | In R2 count? | In `qualifying_count`? | Contributes a duration? |
|---|---|---|---|
| `resolved_at > opened_at` | yes | yes | **yes** |
| `resolved_at = opened_at` | yes | yes | **no** |
| `resolved_at < opened_at` | yes | yes | **no** |
| `opened_at IS NULL` | yes | yes | **no** |

A non-contributing row **never contributes zero and never contributes a
negative duration.** A zero would drag the average down while looking like an
instant resolution; a negative would be arithmetic nonsense presented as a
measurement. Both are worse than a smaller, honest sample.

The loss stays visible through the two counts already on every average:

- `qualifying_count` — rows in R2's population.
- `contributing_count` — rows that actually yielded a duration.

**No separate `invalid_duration_count` field.** The gap between the two counts
already exposes it, and a third number invites the question of which of the
three exclusion reasons it covers. If a future phase needs the breakdown, it can
add it deliberately; the implementation must not invent one.

When `contributing_count` is zero the average is `null`, never `0`.

**R6 detail.** One chart, two series, and each series carries its own axis
label: "נפתחו" on axis A and "נטפלו" on axis B. This is the standard arrival
versus completion signal, and it is the one place two axes legitimately share a
chart — because the comparison *is* the metric. The response labels each series
with its axis so the pair can never be read as one total.

### Snapshot section — no time filter

| # | Metric | Source | Population | NULL rule | Unit | Grouping |
|---|---|---|---|---|---|---|
| S1 | Currently open by state | `count(*)` | `active IS TRUE` | `active IS NULL` reported separately | records | `state` |
| S2 | Oldest currently open | bounded list | `active IS TRUE`, `opened_at IS NOT NULL` | rows without `opened_at` excluded and counted | seconds (age) | none |

**S2 detail.** Age is `captured_at - opened_at`, where `captured_at` is the
endpoint's database-side capture value defined in §21.5 — not `now()`, and not
any clock read outside the snapshot statement. The age and the eligibility rule
use that same value, and §21.5 is the authority for how it is obtained.

Default limit 10, hard cap 50, ordered by `opened_at` ascending with `sys_id` as
a deterministic tie-break. It returns `number`, `short_description`, the team
bucket and the age — the same "path back to the records" role the Phase 13
longest-delayed list plays, and bounded for the same reason.

---

## 11. Optional metrics

Implement only if the required set lands cleanly and cheaply:

- **Currently open by team** (`active IS TRUE`, grouped by `assignment_group`).
  Truthful and useful; omitted from the required set only to keep the snapshot
  section small. Same contract as S1 with a different grouping.
- **Currently open by priority.** Same, grouped by `priority`.

Neither introduces a new data question, so both can be added later without
revisiting this contract.

---

## 12. Deferred metrics

Each is deferred because the data to compute it truthfully is not stored. None
is a design preference.

| Metric | Why deferred |
|---|---|
| Incidents by affected service | `business_service` is **0% populated** in the mirror, and there is no local catalogue mapping the sysid to a name. The panel would be empty, and labelling it would mean inventing names for identifiers. |
| Incidents by customer / company | `company` is populated (40/50) but is a raw ServiceNow sysid with no local display catalogue. Showing 32-character identities as customer names answers nothing; showing them as names would be fabrication. Revisit when a catalogue phase adds one. |
| Incidents by caller | `caller_id` is a raw sysid. `people` has no ServiceNow user binding — its `external_key` is generic and unpopulated. |
| Incidents by assignee | `assigned_to` is a raw sysid with the same problem. Team-level grouping is available and is the useful granularity anyway. |
| Open backlog over time | Requires state-at-time reconstruction. **No incident state history is stored.** |
| Reopen rate | Requires observed state transitions. Same gap. |
| First response time | No response timestamp is stored. `comments` and `work_notes` are `journal_input` columns carrying only the most recent entry; the full journal is explicitly out of scope from Phase 02. |
| SLA attainment / breach | No SLA fields are mirrored. |
| Age distribution of open incidents as of a past date | Same history gap as backlog. The *current* age distribution is available (S2). |

---

## 13. Rejected metrics

| Metric | Why rejected outright |
|---|---|
| Resolution time from `sys_updated_on` | `sys_updated_on` is the sync watermark. Any unrelated field edit moves it, so the derived duration would silently change without the incident changing. |
| "Time in state" from `sys_updated_on` | Same defect, compounded. |
| Priority named as Critical / High / Moderate | Discovery captured **no choice metadata** for `priority`, `urgency` or `impact`. The numbers are real; the names would be imported from outside knowledge and could contradict the instance. |
| Urgency and impact panels | Real integers, but with no label authority and no operational question that `priority` does not already answer better. Keeping the columns unused is preferable to a panel of unexplained numbers. |
| Any AI-derived incident triage or priority assessment | Out of scope for a deterministic dashboard. If it belongs anywhere it belongs in its own phase. |

---

## 14. Team grouping and resolution

**Reuse the Phase 13 contract exactly.** Same schema hazard, same solution:
`teams.servicenow_group_sys_id` still carries no unique constraint.

1. Aggregate by `incident.assignment_group` **first**. A duplicate mapping can
   then never multiply a count.
2. Resolve display names afterwards from a separate read of `teams`.
3. Report a four-state `mapping_status`:

| Claimants | Names | Result | Hebrew |
|---|---|---|---|
| one active row | one name | `mapped` | that name |
| several active rows | all identical | `mapped` | the shared name |
| several active rows | differing | `ambiguous` | מיפוי צוות לא חד-משמעי |
| none | — | `unmapped` | צוות לא ממופה |
| — (`assignment_group IS NULL`) | — | `none` | ללא צוות |

**No lowest-`teams.id` or other canonical-row selection**, for the reason
settled by CV-13-001: it is deterministic but unfounded, and a confident wrong
team name is invisible to the reader in a way an admitted ambiguity is not.

Incidents need no different semantics from changes here — it is the same
`assignment_group` reference against the same `teams` table — so the reuse is
substantive, not cosmetic. Note that the development database currently has
zero `teams` rows and 14 of 50 incidents with a NULL group, so `unmapped` and
`none` will be the common cases at first. That is a truthful rendering of the
mapping backlog, not a defect.

---

## 15. Priority semantics

`priority` is a bare integer, 1–5 in the current data, with **no choice
metadata** captured by discovery.

- **Grouping identity:** the raw integer.
- **Ordering:** numeric ascending by the stored raw integer with NULL last,
  expressed structurally as `ORDER BY priority ASC NULLS LAST`, so `1, 2, 10`
  stays in numeric order. This is a deterministic display order only; it assigns
  no CloudVision severity meaning to any value.
- **Display:** `עדיפות 1` … `עדיפות 5` — the stored number, presented as a
  number. **No severity names.**
- **NULL:** an explicit `ללא עדיפות` bucket, sorted last, never merged into a
  numbered bucket. **NULL-last is structural, never a sentinel value.** A magic
  number such as 1,000,000 only holds while no real priority exceeds it, and
  `priority` is a PostgreSQL `integer` whose unknown values this contract
  explicitly preserves - so a legitimate `2000000000` would sort *after* NULL.
  `NULLS LAST` has no such ceiling.
- **`sort_order`** is the bucket's ordinal position in that ordering - a display
  index - rather than a number derived from the priority itself. Nothing
  downstream re-sorts; the database's order is authoritative.
- **Unseen values:** rendered as `עדיפות <n>`. The panel does not assume the
  range is 1–5.

The panel note states the display rule plainly, so nobody reads `עדיפות 1` as a
CloudVision judgement of severity.

---

## 16. Service and customer limitation

Stated here because it is the most likely thing for an implementer to
"helpfully" add:

`business_service`, `company` and `caller_id` are raw ServiceNow reference
sysids. CloudVision holds no catalogue that maps any of them to a display name,
and `business_service` is not populated at all. **Do not build a panel that
presents a sysid as a service, customer or person name, and do not invent a
mapping.** These are deferred (§12), not rejected — a later catalogue phase can
make them answerable.

---

## 17. Duration and resolution-time authority

One duration exists in Phase 14:

```
resolution duration = resolved_at - opened_at
```

Both operands are mirrored business timestamps, and `resolved_at` is the
**currently mirrored** resolution or closure time (§6). The value is exposed in
**seconds** so charts have a numeric axis, and formatted for display in the
frontend — the same split Phase 13 uses.

The contributor rule is §10.1 and is binding: only `resolved_at > opened_at`
contributes. A non-positive interval contributes **nothing** — not zero, not a
negative — and remains visible as the gap between `qualifying_count` and
`contributing_count`. The development data currently contains no such row, which
is an observation and not a reason to omit the guard.

Every average is returned as `{average, unit, qualifying_count,
contributing_count}` with `average: null` when nothing contributed. **A missing
measurement is never zero.**

This is the only duration in Phase 14. Time-in-state, response time and age-at-
resolution are all unavailable, for the reasons in §12 and §13.

---

## 18. Trend rules

Reuse the Phase 13 rules unchanged. Incident semantics give no reason to differ,
and differing would be worse: two dashboards whose "last week" means different
days is exactly the confusion the Sunday rule was introduced to prevent.

- `<= 31 days` → day; `<= 184 days` → week; otherwise month.
- Buckets computed in the **application timezone**, not UTC.
- **Weeks begin Sunday.** PostgreSQL's `date_trunc('week')` starts Monday, so
  the alignment is computed as `date_trunc('day', local) - EXTRACT(dow) days`.
- Interior quiet buckets are zero-filled, so a quiet week inside a busy month is
  a visible zero rather than a gap the chart interpolates through.
- An entirely empty series shows a truthful empty state, decided by whether any
  series exists — not by whether buckets were emitted.

### Shared code decision

**Preservation is the default.** First evaluate whether the following three
helper families can be moved mechanically into `app/services/analytics/common.py`
with Phase 13 delegating to them **without changing any Phase 13 semantics,
response schema, expected value or implementation logic**:

1. `bucket_size(range_)`, `bucket_expression(size, timezone, axis)` and
   `bucket_series(range_, size)` — parameterised by axis, which is the only
   interface difference Phase 14 needs (Phase 13's current version binds
   `PLANNED_AXIS` directly).
2. `team_resolution(session)` / `resolve_team(group, resolution)` and the four
   `MAPPING_*` constants.
3. `Average` and the `average(...)` builder.

**Why these are candidates and nothing else.** Each was the subject of a Phase
13 review finding — Sunday alignment, the lowest-id tie-break, NULL-as-zero —
and each is a rule a second implementation could plausibly get wrong while
still looking reasonable. Sharing is useful **only** when the extraction is a
strictly behaviour-neutral relocation. Otherwise, duplicate the small helper
inside Phase 14 rather than modifying a FINAL phase.

**Why not more.** Response envelopes, panel components and endpoint shapes are
duplicated deliberately. They differ between the two dashboards, and a shared
abstraction over two callers would be a cosmetic refactor that couples Phase 13
to Phase 14's future changes.

### The extraction rule — preservation is the default

Phase 13 is FINAL. It reached that state after four independent review rounds,
and its value now is that it is settled. **Do not modify Phase 13 for aesthetic
reuse.**

Extraction is permitted **only** when all five hold:

1. the semantics are exactly identical, not merely similar;
2. no Phase 13 response schema changes;
3. **zero** Phase 13 expected test values require modification;
4. the change is a mechanical relocation and import update — no rewritten logic;
5. the full Phase 13 regression suite passes unchanged.

If any Phase 13 semantic or expected-result test needs editing, **stop the
extraction and duplicate the helper inside Phase 14 instead.** A small duplicated
function is a cheap, contained cost. Destabilising a FINAL phase to avoid it is
not, and "the tests needed a small update" is the exact sound a behaviour change
makes on its way past review.

The gate is Phase 13's own suite: 114 API tests and 65 integration tests, green
before and after, with no expectation edited.

---

## 19. SQL aggregation rules

- Every metric is aggregated by PostgreSQL. The browser receives aggregates.
  The only rows that cross the wire are S2's bounded list.
- `SELECT` only. No write statement, no schema statement, from any endpoint.
- Half-open range predicates come from `range_.applies_to(column)` so the
  bracket is written in exactly one place in the codebase.
- Team names are resolved **after** aggregation, never by joining `teams`
  before grouping.
- `count(column)` for coverage counts, `count(*)` for population size, so the
  difference between "records in the group" and "records carrying the metric"
  is preserved.
- Intervals are converted with `EXTRACT(EPOCH FROM ...)` to keep the arithmetic
  in `numeric`.

---

## 20. API endpoint surface

**Six endpoints.** Four range-scoped, two snapshot. This is the authoritative
matrix; anywhere else that appears to count them differently is wrong.

| # | Path | Metrics | Population | Axis / axes | `TimeRangeDep` | Bounded |
|---|---|---|---|---|---|---|
| 1 | `GET /api/analytics/incidents/summary` | R1, R2, R3 | mixed | `opened_at` **and** `resolved_at` | yes | n/a |
| 2 | `GET /api/analytics/incidents/by-team` | R4 | opened | `opened_at` | yes | n/a |
| 3 | `GET /api/analytics/incidents/by-priority` | R5 | opened | `opened_at` | yes | n/a |
| 4 | `GET /api/analytics/incidents/trend` | R6 | mixed | `opened_at` **and** `resolved_at` | yes | n/a |
| 5 | `GET /api/analytics/incidents/open` | S1 | current snapshot | none | **no** | n/a |
| 6 | `GET /api/analytics/incidents/open/oldest` | S2 | current snapshot | none | **no** | default 10, max 50 |

Rules for all six: `GET` only, read-only, no AI, no search, no classification,
no unbounded rows. Validation failures return 422 through
`RequestValidationError`; a malformed range never reaches SQL.

### 20.1 Axis metadata — singular only where it is true

Two endpoints are single-axis and two are deliberately mixed. Metadata follows
that, rather than being uniform for the sake of symmetry.

**Single-axis endpoints — envelope metadata is correct.**
`/by-team` and `/by-priority` both filter on `opened_at` alone, so each response
carries envelope-level `time_axis: "opened"` and `axis_field: "opened_at"`.

**Mixed-axis endpoints — envelope metadata is forbidden.**
`/summary` and `/trend` combine two business timestamps. A single envelope
`axis_field` on either would be a false claim about half the numbers in it, and
is precisely the confusion the two-axis rule exists to prevent.

- `/summary` carries **per-metric** axis metadata. Each of the three figures
  states its own axis.
- `/trend` carries **per-series** axis metadata. Each series states its own.

Both may still carry `applied_range` and, for `/trend`, the timezone, bucket
granularity and bucket boundaries — those genuinely are shared.

### 20.2 Snapshot endpoints take no time input

`/open` and `/open/oldest` do **not** accept `from`, `to` or `timezone`. Not
ignored — not accepted. The separation between "what happened in this period"
and "what is true now" is enforced by the API signature, so a snapshot can never
be served under a date filter by accident.

`/open/oldest` accepts only `limit` (`ge=1`, `le=50`, default 10), enforced by
the schema so an unbounded export is unreachable.

---

## 21. Pydantic response schemas

In `app/schemas/incident_analytics.py`. Reuse `MetricAverage`, `AppliedRange`
and `MappingStatus` from `app/schemas/analytics.py` rather than redefining them.
Everything below is a typed model — **no `dict[str, Any]` in any response**.

```
IncidentTimeAxis = Literal["opened", "resolved_current_mirror"]

AxisMetadata      time_axis: IncidentTimeAxis
                  axis_field: Literal["opened_at", "resolved_at"]
```

### 21.1 `/summary` — per-metric axes

```
OpenedMetric       count: int
                   axis: AxisMetadata          # opened / opened_at

ResolvedMetric     count: int
                   axis: AxisMetadata          # resolved_current_mirror / resolved_at

ResolutionDuration average_seconds: float | None
                   qualifying_count: int
                   contributing_count: int
                   axis: AxisMetadata          # resolved_current_mirror / resolved_at

IncidentSummaryResponse
                   applied_range: AppliedRange
                   opened: OpenedMetric
                   resolved: ResolvedMetric
                   resolution_duration: ResolutionDuration
```

There is **no** envelope `time_axis` or `axis_field` on this model. A reviewer
should be able to confirm that by reading the field list.

### 21.2 `/trend` — per-series axes

```
TrendSeries        key: Literal["opened", "resolved"]
                   label: str                  # "נפתחו" / "טופלו"
                   axis: AxisMetadata
                   total: int

TrendPoint         bucket_start: str           # inclusive ISO-8601
                   opened: int
                   resolved: int

IncidentTrendResponse
                   applied_range: AppliedRange
                   timezone: str
                   bucket: BucketSize
                   points: list[TrendPoint]
                   series: list[TrendSeries]   # exactly two
```

Shared: `applied_range`, `timezone`, `bucket`, and the bucket boundaries carried
by `points`. Not shared, and not present at envelope level: any business axis.

### 21.3 Single-axis grouped responses

```
IncidentTeamBucket team_id: str | None
                   team_name: str | None
                   mapping_status: MappingStatus
                   count: int

PriorityBucket     priority: int | None
                   label: str                  # "עדיפות 3" / "ללא עדיפות"
                   sort_order: int
                   count: int

IncidentTeamResponse / IncidentPriorityResponse
                   applied_range: AppliedRange
                   time_axis: "opened"         # envelope metadata is correct here
                   axis_field: "opened_at"
                   buckets / teams
                   total: int
```

### 21.4 Snapshot responses

```
StateBucket        state: int | None
                   label: str                  # Hebrew, or "מצב <n>"
                   display_value: str | None   # verified English, when known
                   count: int

OpenIncidentsResponse
                   captured_at: str            # aware ISO-8601, see section 21.5
                   states: list[StateBucket]
                   total_open: int
                   unknown_active_count: int

OldestOpenIncident sys_id: str
                   number: str | None
                   short_description: str | None
                   team_id: str | None
                   team_name: str | None
                   mapping_status: MappingStatus
                   opened_at: str
                   age_seconds: float

OldestOpenResponse captured_at: str
                   incidents: list[OldestOpenIncident]
                   missing_opened_at_count: int
                   invalid_future_opened_at_count: int
```

Neither snapshot response carries `applied_range`. They have no range, and an
echo of one would invite exactly the misreading section 9 exists to prevent.

### 21.5 Snapshot clock, age and eligibility

**One clock authority, and it is PostgreSQL.**

`captured_at` is `statement_timestamp()`, and it is evaluated **inside the
single statement that produces the whole response** - not read first and then
used to parameterise later queries.

That distinction is the whole of the guarantee. PostgreSQL runs at READ
COMMITTED, so every statement takes its own snapshot. Reading the clock in one
statement and the rows in another leaves `captured_at` timestamping a database
state the response never reflected if anything commits in between - and nothing
in the payload would reveal it. The numbers would look entirely reasonable.

So each snapshot endpoint issues **exactly one statement**, built as a set of
CTEs:

- `/open` - one statement whose `capture` CTE supplies `captured_at`, joined to
  the `active IS TRUE` state grouping and to the `total_open` /
  `unknown_active_count` totals. The bucket join is an outer join from the
  capture row, so a database with no open incidents still returns the capture
  instant and the unknown count rather than no rows.
- `/open/oldest` - one statement whose `capture` CTE supplies `captured_at` to
  the eligibility predicate, to each row's `age_seconds`, and to both exclusion
  counts. Team display names are resolved in the same statement through a
  lateral that aggregates the *distinct* active display names claiming each
  group; aggregating before joining is what keeps a duplicate mapping row from
  multiplying an incident into the list, and the four-state rule is applied to
  that aggregate exactly as `resolve_team` applies it elsewhere.

The final `ORDER BY` is repeated on the outer select, because a CTE's internal
ordering is not guaranteed to survive.

**The two snapshot endpoints are still not one atomic snapshot.** `/open` and
`/open/oldest` are separate requests against separate statements. Each is
internally coherent; their `captured_at` values will usually differ by
milliseconds and are permitted to differ by more. Nothing in the API, the UI or
the tests may assume they are equal, and no test may assert equality between
them.

`/open/oldest` eligibility, evaluated against that endpoint's own `captured_at`:

| Row | Treatment |
|---|---|
| `active IS TRUE`, `opened_at IS NOT NULL`, `opened_at <= captured_at` | ranked, `age_seconds = captured_at - opened_at` |
| `active IS TRUE`, `opened_at IS NULL` | excluded from the list, counted in `missing_opened_at_count` |
| `active IS TRUE`, `opened_at > captured_at` | excluded from the list, counted in `invalid_future_opened_at_count` |

A future `opened_at` is invalid source data. It is **excluded and counted**, not
clamped: turning a negative age into zero would present a data-quality fault as
a brand-new incident, which is both wrong and invisible.

`age_seconds` is computed in PostgreSQL from that same `captured_at`, returned
as numeric seconds, and is always `>= 0` by construction of the eligibility
rule. **React formats it and nothing more** — no component may compute age from
`Date.now()`, because the browser clock is not an authority on when the database
was read.

Ordering: `opened_at ASC, sys_id ASC`. The tie-break is required, not
decorative — without it the "oldest ten" can reshuffle between identical
requests.

---

## 22. Frontend route and page

- Replace the placeholder at `/statistics/incidents` with `IncidentsPage`.
- Flip `implemented: true` for that route in `navigation/routes.ts` **only when
  the page exists** — not during planning.
- `usesTimeFilter` stays `true`: the range section needs it.
- Unchanged: `AppShell`, Hebrew RTL, `TimeRangeProvider`, navigation, AI/Home,
  and the Change Activity dashboard.

New files, mirroring the Phase 13 layout:

```
frontend/src/pages/IncidentsPage.tsx
frontend/src/api/incidents.ts
frontend/src/api/incidentValidate.ts
frontend/src/types/incidents.ts
frontend/src/features/incidents/charts.tsx
frontend/src/features/incidents/formatting.ts
```

Reuse `features/analytics/Panel.tsx` and `features/analytics/DataTable.tsx`
directly — they are already generic over content.

---

## 23. Hebrew UI wording

Page title: **תקלות וקריאות**

### Range section

Header: **מדדים לתקופה שנבחרה**

| Panel | Title | Axis subtitle |
|---|---|---|
| Summary cards | — | per card, below |
| R4 | פניות שנפתחו, לפי צוות | לפי מועד פתיחת הפנייה |
| R5 | פניות שנפתחו, לפי עדיפות | לפי מועד פתיחת הפנייה |
| R6 | פניות שנפתחו מול פניות שטופלו | שתי סדרות, כל אחת לפי הציר שלה |

Summary cards: `פניות שנפתחו` (לפי מועד פתיחת הפנייה) · `פניות שטופלו` (לפי מועד
הטיפול) · `משך טיפול ממוצע` (לפי מועד הטיפול).

R5 note: `העדיפות מוצגת כמספר המקורי מ-ServiceNow. אין ל-CloudVision מיפוי שמות
לעדיפויות.`

R3 note: `ממוצע משך הטיפול של פניות שמועד הטיפול הרשום בהן כעת נמצא בטווח.
מחושב ממועד הפתיחה ועד מועד הטיפול.`

R2 card caption: `לפי מועד הטיפול הרשום כעת`

The wording is deliberate. "מועד הטיפול הרשום כעת" says the figure follows the
timestamp the record currently carries, without claiming CloudVision counted
every resolution that happened. It does not need to explain the mirror
architecture on a card — one honest qualifier is enough, and §36 carries the
full limitation for anyone who goes looking.

### Snapshot section

Header: **מצב נוכחי**
Subtitle: **נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר.**

| Panel | Title |
|---|---|
| S1 | פניות פתוחות, לפי מצב |
| S2 | הפניות הפתוחות הוותיקות ביותר |

Shared states: loading `טוען…` · empty `אין נתונים בטווח שנבחר.` (range) /
`אין פניות פתוחות.` (snapshot) · error `לא הצלחתי לטעון את הנתונים.` with
`נסה שוב` · no measurement `אין נתונים`.

---

## 24. Accessibility

Carry the CV-13-005 lesson: **every chart ships its exact values as a real
`<table>`**, inside a `<details>` disclosure labelled `הצג נתונים`, with a
`<caption>` naming the data.

| Chart | Columns |
|---|---|
| By team | צוות, מספר פניות |
| By priority | עדיפות, מספר פניות |
| Trend | תקופה, נפתחו, טופלו |
| Open by state | מצב, מספר פניות |

Averages carry their coverage counts in the table. Tests query
`getByRole("table", { name })` and assert cell values — never SVG geometry.
The page has one `<main>`, every panel is a labelled `region`, and the two
section headers are real headings so the range/snapshot split is navigable.

---

## 25. Runtime response validation

Carry the CV-13-008 lesson. TypeScript is erased at build time; a malformed
payload discovered during render throws inside React and unmounts the page.

A check in `api/incidentValidate.ts`, applied in the query function before the
response is cached.

**Shape alone is not enough.** `age_seconds: -1` is a number, `count: 1.5` is a
number, and `contributing_count: 9` beside `qualifying_count: 3` is two
numbers. Every one of them satisfies the declared types, renders without
throwing, and is a lie. So the validator checks the invariants the contract
actually asserts:

Shape:

- arrays are arrays; every element has the fields the render reads;
- numbers are finite numbers, not `NaN`;
- `mapping_status` is one of the four states;
- nullable fields are the declared type or `null`.

Per value:

- counts are non-negative **integers**;
- timestamps are timezone-**aware** ISO-8601 (`Date.parse` alone accepts a
  naive string, which is ambiguous by exactly the offset it omits);
- `age_seconds` is non-negative, because eligibility already excluded future
  openings;
- a duration average is `null` with no contributors, and strictly positive with
  them;
- `bucket` is one of `day` / `week` / `month`.

Across fields, where two halves of one response can disagree while each half
looks ordinary:

- `contributing_count <= qualifying_count`;
- each axis pair is exact — `opened`/`opened_at` or
  `resolved_current_mirror`/`resolved_at`, never crossed;
- `/by-team` and `/by-priority` carry the opened envelope; `/summary` and
  `/trend` carry their per-metric and per-series axes;
- the trend has exactly one opened series and one resolved series;
- **each trend series total equals the sum of the points it summarises**,
  checked independently for each series;
- open-state counts sum to `total_open`;
- no listed incident opened after its own capture instant.

The trend-total rule earns its place: the page decides the trend is empty from
the series totals, so `total: 0` beside points carrying real activity would not
render as a wrong number — it would render as "nothing happened in this range",
which is a confident, specific and false statement a reader cannot distinguish
from a genuinely quiet week.

A malformed response **fails that query**, rendering that panel's error state
with a retry. It is never repaired — coercing a missing average to zero, or
substituting a computed point sum for a declared total, turns a backend fault
into a confident, wrong dashboard.

---

## 26. Loading, error, empty and retry

Reuse `Panel`. Loading, empty and error render **instead of** the chart, never
behind it. Four states are distinguishable everywhere, summary cards included:

- pending — `טוען…`, never a zero;
- success with data;
- success but empty — the truthful empty message;
- failure — error text plus a working `נסה שוב` that calls `refetch()`.

A failed request must never render like a period with no incidents (CV-13-004).

---

## 27. Query keys, cancellation and snapshot freshness

- Range query keys include the **normalised range** (`toQuery(range)`), so a
  range change is a different cache entry and an in-flight response for the old
  window can never be committed as the new one.
- **Snapshot query keys contain no range at all** — not the raw selection, not
  the normalised form, not the timezone. Changing the global time filter must
  not change a snapshot key, must not cancel a snapshot request, and must not
  cause a snapshot refetch. A snapshot that moved when the date filter moved
  would be indistinguishable from a range metric, which is the whole confusion
  §9 exists to prevent.
- Every query forwards the TanStack `AbortSignal`.
- Range queries are `enabled: range !== null`. Snapshot queries are always
  enabled — they do not depend on the filter.

### Snapshot freshness policy

**Inherit the application defaults. Phase 14 adds nothing.**

`frontend/src/queryClient.ts` already sets `retry: 1`,
`refetchOnWindowFocus: false` and `staleTime: 10_000`. That is a coherent
current-snapshot policy and it is the existing convention, so the policy is:

- **No polling.** Phase 14 introduces no `refetchInterval`. A dashboard that
  silently re-queries forever is a load source nobody asked for.
- **Refetch on mount when stale**, per the 10-second `staleTime` — so arriving
  at the page gives current data, and moving between panels does not restorm the
  database.
- **No window-focus refetch**, because the application disables it globally.
  Phase 14 does not override that for its own convenience.
- **Manual retry stays available** after a failure, through the panel's
  `נסה שוב` button, which calls `refetch()`.
- **A range change alone triggers nothing**, per the key rule above.

If a future phase wants live-updating snapshots, that is a deliberate
application-wide decision about `queryClient.ts`, not something Phase 14 should
introduce for one page.

---

## 28. Performance and index plan

Current `incident` indexes: `pk_incident`, `ix_incident_assignment_group`,
`ix_incident_number`, `ix_incident_opened_at`, `ix_incident_priority`,
`ix_incident_state`, `ix_incident_sys_updated_on`.

| Query | Filter | Index today |
|---|---|---|
| R1, R4, R5, R6-opened | `opened_at` | **`ix_incident_opened_at`** |
| R2, R3, R6-resolved | `resolved_at` | **none** |
| S1, S2 | `active` | none (full aggregate anyway) |

`resolved_at` is the one plausible gap — the same shape Phase 13 found on
`date_end_actual_db`, and it is the filter on every resolution metric.

**Follow the Phase 13 precedent: measure first.** Extend
`scripts/benchmark_change_analytics.py` (or add a sibling) to build a synthetic
incident corpus at 5k / 100k / 500k rows with a realistic resolved fraction,
capture the SQL off the engine while the real service functions run, and record
`EXPLAIN (ANALYZE, BUFFERS)` with and without a candidate index on
`resolved_at`. Record the numbers in this document.

Propose an index **only if a plan demonstrates a real problem.** `incident` is
written continuously by the sync, so an index here is a write cost on every
upsert forever. Phase 13's outcome — roughly 10 ms saved on a ~190 ms page, and
therefore no index — is the expected shape here too, but it must be measured,
not assumed.

---

## 29. Migration decision

**No functional or schema migration is planned.** Every field in §10 already
exists and is populated by the accepted sync, and the state labels are a code
constant rather than a table. Nothing about Phase 14 requires the schema to
change.

**An index on `resolved_at` is a candidate, and only a candidate.** The
implementation must measure it per §28 — 5k, 100k and 500k rows, with
`EXPLAIN (ANALYZE, BUFFERS)` over the actual service SQL, with and without the
index.

- If reproducible evidence shows a material benefit, an **index-only** migration
  is permitted. Nothing else may ride along with it.
- If it does not, Phase 14 adds no migration.

**The result is not pre-decided.** Phase 13 measured the same shape and found
the index not worth its write cost, which makes that the *expected* outcome — not
the assumed one. Record the measured numbers either way.

**No denormalised dashboard tables** in any case: a summary table needs
refreshing, and a stale summary is worse than a slow correct query.

`alembic/` stays untouched unless the measurement justifies the index.

### 29.1 Measured outcome — **no migration**

Reproduce with:

```bash
python scripts/benchmark_incident_analytics.py --rows 500000 --compare-index --repeats 3
python scripts/benchmark_incident_analytics.py --rows 500000 --show-plan summary
```

Corpus: 120 assignment groups, priorities 1-5, ~50% of rows carrying a
resolution timestamp, and ~2% of those deliberately inverted so the contributor
rule is exercised at scale. Window: 1 June - 1 September 2024 (`Asia/Jerusalem`).

**These figures were re-measured after the CV-14-001 snapshot consolidation.**
The two snapshot endpoints became single CTE statements, which begin with
`WITH` rather than `SELECT` - and the benchmark's capture filter matched only
`SELECT`, so it briefly reported them as zero work while still printing a
whole-page total. The filter now accepts both, and the numbers below include
the snapshot endpoints.

Whole page, all six endpoints:

| Corpus | Without index | With index |
|---|---|---|
| 5,000 | 3.4 ms | 3.2 ms |
| 100,000 | 62.4 / 63.1 ms | 58.1 / 59.1 ms |
| 500,000 | 228.8 / 231.8 / **227.1** ms | 237.7 / 238.0 / **241.3** ms |

**At 500,000 rows the index is not merely neutral - every indexed run was
slower than every unindexed one.** There is no benefit to weigh against its
write cost.

The plans explain why. PostgreSQL does adopt the index when it exists, but the
window selects roughly half of ~250,000 resolved rows, scattered across the
heap, so the bitmap heap scan still visits essentially the whole table. That is
the same work the parallel sequential scan was already doing, plus the bitmap.

The 100k row shows a ~4 ms edge and it inverts by 500k. Reading that as a reason
to index would mean trusting the size where it happens to favour the index and
ignoring the size where it does not.

**Decision: no index, and no Phase 14 migration.** `incident` is written
continuously by the ServiceNow synchronisation, so this would be a write cost on
every upsert forever in exchange for nothing measurable. `alembic/` is untouched
by this phase.

#### Snapshot query shape after CV-14-001

The consolidation replaced three statements with one on `/open`, and four with
one on `/open/oldest`. At 500,000 rows those cost 40.3 ms and 50.4 ms
respectively, and their plans are what the work requires rather than an
accident:

- `/open` — two parallel sequential scans of `incident`. Both are full
  aggregates by nature: "how many are open, by state" and "how many have an
  unknown open status" each have to look at every row. No predicate narrows
  them, so no index would.
- `/open/oldest` — an `Index Scan using ix_incident_opened_at` for the ranked
  rows, which is the ordered access that index exists for, plus a sequential
  scan for the two exclusion counts and a small scan of `teams`.

Consolidating did not make either endpoint slower than the statements it
replaced; it removed the round trips between them. Nothing here changes the
index decision, which is about `resolved_at` on the range endpoints.

Revisit if the corpus greatly exceeds 500,000 rows, or if a future endpoint
needs resolved rows *ordered* rather than aggregated — that is the access
pattern which would actually reward the index.

---

## 30. Read-only and no-AI boundary

- **No AI.** No LLM, gateway, embedding, retrieval, RAG, assistant or
  classification module may be imported or reached by any Phase 14 file. These
  are SQL questions; a number a model summarised is worse than one the database
  computed.
- **No Phase 10/11 tables.** No analytics statement may reference
  `search_index_generations`, `search_documents`, `search_chunks`,
  `ai_conversations`, `ai_messages` or `ai_message_sources`.
- **Read-only.** Every statement any endpoint issues is a `SELECT`.
- **ServiceNow read-only.** Nothing writes back.

Enforce these as tests, in the CV-13-011/012 style: derive the owned-table set
from the model classes, inspect compiled SQL rather than source tokens.

---

## 31. Test matrix

Organised by the rule each group protects, not by a target count. **The plan
does not bind an exact number of test cases** — an implementer who adds cases
should not have to edit this document, and a count in a contract invites padding
toward it. Every category below is required; how many cases each takes is an
implementation judgement.

Prefer **behavioural PostgreSQL fixtures** over source-token inspection
throughout. Where a rule can only be checked structurally, inspect **compiled
SQL**, per the CV-13-011/012 precedent.

### A — Opening authority

`opened_at` is the business opening axis, and `sys_created_on` is not.

- Fixture rows where `opened_at` and `sys_created_on` fall in **different**
  ranges, so the two are distinguishable.
- Assert R1, R4, R5 and the R6 opened series all follow `opened_at`.
- **Mutation:** swap `opened_at` for `sys_created_on` in the opened population →
  must fail, in each of R1, the grouped endpoints, and the trend series.

### B — Resolution authority

- **Mutation:** swap `resolved_at` for `sys_updated_on` → must fail.
- **Mutation:** filter R3 on `opened_at` instead of `resolved_at` → must fail.
- **Mutation:** let an unresolved row contribute a duration of 0 → must fail.

### C — Invalid resolution interval (§10.1)

Three fixtures, one per case, plus a NULL-open row:

| Fixture | Expected |
|---|---|
| `resolved_at > opened_at` | qualifying **and** contributing |
| `resolved_at = opened_at` | qualifying, **not** contributing |
| `resolved_at < opened_at` | qualifying, **not** contributing |
| `opened_at IS NULL`, `resolved_at` in range | qualifying, **not** contributing |

Assert the average never becomes `0` and never becomes negative, that
`qualifying_count` and `contributing_count` differ by exactly the excluded rows,
and that an all-invalid population yields `average: null`.

### D — Current-mirror semantics

- Compile the SQL for R2 and R3 and assert **no history table participates** —
  no `change_state_history`, and no incident history table (none exists, and
  the guard states the intent so it survives one being added).
- Assert no response field or documented semantic claims resolution-event
  completeness.

### E — `active` is the open-membership authority

- **Mutation:** replace `active IS TRUE` with `state IN (<known open states>)` →
  must fail.
- Fixture: **unknown** state value with `active IS TRUE` → still counted as
  currently open.
- Fixture: state 1 ("New") with `active IS FALSE` → **not** counted as open.
- Fixture: `active IS NULL` → in `unknown_active_count`, not in any open bucket
  and not in `total_open`.

### F — Priority

- Unknown integer (e.g. `99`) → preserved, labelled from the raw code, not
  dropped and not renamed.
- `NULL` → its own explicit bucket, sorted last.
- Ordering across `1, 2, 10` → numeric order `1, 2, 10`, never lexicographic.
- No severity name (`Critical`, `High`, …) appears in any response or rendered
  label.

### G — Cancelled incidents in range-opened facts

Fixture: state Canceled (8), `opened_at` inside the range.

- R1 counts it; R4 and R5 count it; the R6 opened series counts it.
- **Range-opened facts are never filtered by current state.** What was raised in
  a period was raised, whatever became of it later.
- The resolved series and R2/R3 are decided **only** by `resolved_at`
  membership, independently of state.

### H — Mixed axes, crossed fixtures

Incident **A**: `opened_at` inside range, `resolved_at` outside.
Incident **B**: `opened_at` outside range, `resolved_at` inside.

- `opened_count`, R4, R5 and the opened trend series see **A only**.
- `resolved_count`, R3 and the resolved trend series see **B only**.
- `/summary` carries **per-metric** axis metadata identifying each figure's axis.
- `/trend` carries **per-series** axis metadata.
- **Mutation:** add an envelope `axis_field` (either value) to `/summary` or
  `/trend` → must fail.
- Assert `/by-team` and `/by-priority` **do** carry singular envelope metadata —
  the rule is "singular only where true", not "never singular".

### I — One-sided trend

| Case | Expectation |
|---|---|
| opened > 0, resolved = 0 | response **non-empty**; resolved series zero-filled |
| opened = 0, resolved > 0 | response **non-empty**; opened series zero-filled |
| both zero across every bucket | truthful empty state |

Pinned on both sides: the backend emits both series, and the frontend renders a
chart in the first two cases and the empty state only in the third.

### J — Snapshot range independence

- API signature: `/open` and `/open/oldest` **do not accept** `from`, `to` or
  `timezone`. Assert against the OpenAPI parameter list, not by sending them.
- Frontend: snapshot query keys contain no range, normalised or raw.
- Changing the range produces **no** snapshot request and **no** snapshot key
  change, while range panels do refetch.
- **Mutation:** add the range to a snapshot query key → must fail.

### K — Snapshot capture, age and eligibility

- `captured_at` comes from the database-side statement clock, is timezone-aware,
  and is present on both snapshot responses.
- **`/open` and `/open/oldest` each carry their own.** No test may assert the
  two are equal — they are separate requests (§21.5).
- `opened_at < captured_at` → `age_seconds > 0`.
- `opened_at = captured_at` → `age_seconds = 0` is permitted.
- `opened_at > captured_at` → excluded from the list, `invalid_future_opened_at_count`
  increments, and **no negative age is ever emitted**.
- `opened_at IS NULL` with `active IS TRUE` → excluded, `missing_opened_at_count`
  increments.
- Frontend: age is rendered from `age_seconds`; **no component calls
  `Date.now()`** to compute it.

### L — Snapshot freshness

- A range change alone creates no new snapshot query key and triggers no
  snapshot request.
- Phase 14 introduces no `refetchInterval`.
- Do not assert wall-clock or browser-timing behaviour; assert keys and
  request counts.

### M — Team mapping

`mapped`, `unmapped`, `ambiguous`, `none`; identical-name duplicates collapse to
the shared name; duplicate rows cannot inflate a count; reversing insertion
order cannot change which name is shown; no lowest-`teams.id` selection.

### N — State display

- Unknown integer state with `active IS TRUE` → preserved in the open grouping,
  displayed as `מצב <n>`.
- `NULL` state → its own explicit bucket, distinct from unknown-integer.
- Neither is dropped.

### O — Bounds and determinism

`/open/oldest`: default 10, cap 50, order `opened_at ASC, sys_id ASC`.
**Mutation:** remove the `sys_id` tie-break → a fixture with identical
`opened_at` values must expose the nondeterminism.

### P — Range and boundary semantics

Exact `from` included; exact `to` excluded; adjacent ranges count a boundary
record once — on **both** axes independently.

### Q — Trend bucketing

Application timezone, not UTC; weeks begin **Sunday**; 31-day and 184-day
granularity boundaries tested exactly at and just past each threshold; interior
quiet buckets zero-filled.

### R — Frontend states

Placeholder replaced; each range panel states its axis; the snapshot section
states it ignores the filter; stale range responses cannot render as current;
summary failure shows error and a working retry, never `—` or `אין נתונים`; one
panel's failure leaves the others mounted; malformed responses (`states: "x"`,
`points: null`, a missing average) fail only their own panel; a malformed metric
is never read as zero; every chart family exposes an accessible exact-value
table.

### S — Cross-phase isolation

At least as strong as Phase 13's: no import from `app.services.{ai,assistant,
search,change_classification}`; no module whose path segments include
llm/gateway/embedding/retrieval/rag; no Phase 10/11-owned table in any compiled
statement, with the forbidden set **derived from the model classes**; every
statement is a `SELECT`; the analytics surface is exactly the six routes in §20;
Phase 15 routes remain placeholders.

---

## 32. Cross-phase regressions

Must remain green and untouched:

- **Phase 10** — search generation, freshness, reconciliation suites.
- **Phase 11** — assistant, API and search suites. **No incident filter may
  enter an assistant request**, and no assistant file may change.
- **Phase 12** — shell, navigation, provider, selector and preset suites. The
  only permitted change is flipping `implemented` for the incidents route.
- **Phase 13** — the Change Activity dashboard. **No metric definition, axis,
  endpoint or response field may change.** If §18's shared extraction is done,
  Phase 13's 114 API and 65 integration tests are the gate and must pass with
  **no edits to their expectations**.

Run the full backend suite in both fixed and randomised order, and the full
frontend suite.

---

## 33. Phase 15 boundary

No request analytics, problem analytics, Big Project, Activity Coordination,
Grafana/DCI, Cloud Teams editing or cross-dashboard analytics. Those routes keep
their placeholders. Do not build a generic "dashboard engine" for phases that
have not started — §18 names the three helpers worth sharing, and that is the
whole of the intended reuse.

---

## 34. Implementation sequence

1. Add `INCIDENT_STATE_LABELS: dict[int, str]` beside `CHANGE_STATE_LABELS`.
2. Evaluate the §18 shared-helper candidates. If **all five** preservation
   conditions hold, perform only the mechanical extraction/import update into
   `app/services/analytics/common.py` and run Phase 13's full suite unchanged.
   Otherwise leave Phase 13 untouched and duplicate the required small helpers
   inside Phase 14.
3. `app/services/analytics/incident_activity.py` — the six service functions.
4. `app/schemas/incident_analytics.py`.
5. `app/api/routes/incident_analytics.py`; register in `api/router.py`.
6. Backend tests (schema, then contract).
7. Frontend types, API layer with validation, charts, page.
8. Frontend tests.
9. Flip `implemented: true` for the incidents route.
10. Benchmark and record §28; decide §29.
11. Full verification, then stop for independent review.

---

## 35. Acceptance gates

1. Every metric computes from stored accepted facts; nothing is invented.
2. Every range metric states its axis; no metric uses `sys_updated_on`.
3. Snapshot data is never presented under the time filter, and snapshot
   endpoints take no time parameters.
4. NULL is never rendered as zero; averages expose coverage counts.
5. Team grouping is by stable identity; duplicates cannot inflate; ambiguity is
   reported, not tie-broken.
6. Priority is shown as a number; no severity names.
7. No sysid is presented as a service, customer or person name.
8. States use verified choices; unknown values survive as raw numbers.
9. No AI, search or classification dependency; all SQL is `SELECT`.
10. No endpoint returns unbounded rows.
11. Sunday-aligned, application-timezone trend buckets with zero-fill.
12. Loading, empty, error and malformed states are truthful and isolated.
13. Charts have accessible exact-value tables.
14. Phase 10/11/12/13 regressions green, with Phase 13 expectations unedited.
15. No functional migration. An index on `resolved_at` only if §28 evidence justifies it, index-only, with the measured numbers recorded.
16. No Phase 15 implementation.
17. Working tree left uncommitted for independent review.

---

## 36. Known limitations

- **No history, so no backlog trend.** The single largest limitation. Only
  arrival (axis A), completion as currently mirrored (axis B) and the current
  snapshot are knowable.
- **Resolution figures are current-mirror, not event history.** R2 and R3
  describe the timestamp each incident's row carries **now**. A resolve/reopen/
  resolve cycle is invisible: CloudVision stores one row per incident and no
  transitions, so earlier cycles cannot be recovered and are never synthesised
  from `state`, `active` or `sys_updated_on`. R2 is therefore not a throughput
  count of resolution events.
- **`resolved_at` may originate from `closed_at`** on instances lacking the
  former. It is a genuine business timestamp either way, but it is "resolution
  or closure time", and the UI wording says טיפול rather than claiming a precise
  resolution semantic.
- **Snapshot endpoints are not mutually atomic.** `/open` and `/open/oldest` are
  separate reads with separate `captured_at` values, and a busy instance can
  change between them.
- **Team mapping is largely empty in the current development dataset** — zero
  `teams` rows. Most buckets will read `unmapped`, which is truthful and will
  improve as mapping is populated. This is an observation, not a rule.
- **No service, customer or caller dimension** until a catalogue exists.
- **Priority has no names**, only numbers.
- **`comments` / `work_notes` hold only the latest journal entry**, so no
  response-time or conversation metric is possible.

---

## 37. Final implementation checklist

- [ ] `INCIDENT_STATE_LABELS: dict[int, str]` added; unknown states survive as raw numbers
- [ ] Shared helpers **either** extracted under the five conditions in §18 with
      Phase 13's suite green and unedited, **or** duplicated in Phase 14
- [ ] Six endpoints exactly, per the §20 matrix — four range, two snapshot
- [ ] `/summary` and `/trend` carry **no envelope axis**; per-metric and
      per-series axis metadata instead
- [ ] `/by-team` and `/by-priority` carry singular envelope axis metadata
- [ ] Snapshot endpoints accept no `from`/`to`/`timezone` at all
- [ ] `captured_at` from the database statement clock, per endpoint, never equal
      by assumption across the two
- [ ] `age_seconds` computed in PostgreSQL; no `Date.now()` in the frontend
- [ ] Future `opened_at` excluded and counted; never a negative or clamped age
- [ ] R2/R3 documented and worded as **current-mirror**, not event history
- [ ] R3 contributes only when `resolved_at > opened_at`; equal and inverted
      intervals qualify but never contribute, and never contribute zero
- [ ] Range-opened facts never filtered by current state (cancelled still counts)
- [ ] Averages carry `qualifying_count` / `contributing_count`; NULL stays null
- [ ] Four-state `mapping_status`; no canonical-row selection
- [ ] Priority as number; NULL bucket last
- [ ] Page split into range and snapshot sections, separation stated in Hebrew
- [ ] Every chart has an accessible exact-value table
- [ ] Runtime response validation; malformed payload fails one panel only
- [ ] Query keys carry the normalised range; snapshot keys carry none
- [ ] No AI/search/classification import; no owned-table SQL; `SELECT` only
- [ ] `EXPLAIN (ANALYZE, BUFFERS)` recorded in §28; §29 decided on evidence
- [ ] Phase 10/11/12/13 regressions green
- [ ] `implemented: true` flipped for `/statistics/incidents`
- [ ] `git diff --check` clean; nothing committed
