# Phase 18 — Activity Coordination: implementation notes

Status: **Implemented and fixture-verified. Partially source-verified. Not accepted.**
The six related-table sections cannot be source-verified against the development
instance, because it does not have those tables (see §3).

This note is the "required discovery output" of the Phase 18 specification (§3.1)
plus the evidence the final report points at. `PROJECT_SPEC.md` and `PHASES.md`
were deliberately left untouched.

## 1. Integration map

| Subject | Where it lives |
| --- | --- |
| Page route | `/coordination`, existing navigation entry, now `implemented: true` (`frontend/src/navigation/routes.ts`); page `frontend/src/pages/ActivityCoordinationPage.tsx` |
| Shell | Existing `AppShell` / `AppNav`, unchanged. The page is a full-width `<main class="coord-page">`, not the `.page` measure |
| Activity summaries | `GET /api/activity-coordination/activities?start_date&end_date_exclusive&timezone` — local Change mirror (`backend/app/services/activity_coordination/schedule.py`) |
| Canonical identity | `change_request.sys_id` (card key, detail key, URL `?activity=`); `number` is display only |
| Planned schedule | `start_date` / `end_date`, half-open overlap `start < window_end AND end > window_start`, computed in SQL |
| Business timezone | `APP_TIMEZONE` via `GET /api/ui-config`; window boundaries are that zone's local midnights |
| Cancellation | `ACTIVITY_COORDINATION_EXCLUDED_STATES` (default `4`) on `u_state`; NULL `u_state` is never excluded |
| Team identity | `change_request.assignment_group`, which the Change mirror stores as the display name (ChangeForge contract). That name is the only team identity this page has; colour is a pure function of it (`frontend/src/features/coordination/teamPalette.ts`) |
| Parent form | `GET /api/activity-coordination/activities/{sys_id}` — summary from the mirror, form read live from ServiceNow using the instance's own Default-view form layout (`detail.py`, `metadata.py`) |
| Read-only adapter | Existing `ServiceNowClient` behind `ReadOnlyTransport` (GET only). One new read method, `get_records_page`, returns the `X-Total-Count` total |
| Six related sections | `GET /api/activity-coordination/activities/{sys_id}/related/{section}`; fixed catalogue in `related.py` |
| Authorization | CloudVision has no user authentication layer today; every endpoint is as open as the rest of the API. Nothing here widens that. Record identities are shape-checked and unknown/malformed ids return the same 404 |
| Source link | Existing `buildServiceNowRecordUrl` (`change_request.do?sys_id=`) over the sanitised `servicenow_base_url` from `/api/ui-config` |
| Commands | backend `pytest` (see §6), frontend `npx tsc -b --noEmit`, `npx eslint src tests`, `npx vitest run`, `npm run build`, `npm run check:offline`, `npm run check:visual`, and `node scripts/capture-coordination.mjs` |

## 2. How the six sections are resolved

The table identities are the product's decision and are fixed. Nothing else is
assumed. For each section the backend asks the configured instance, in order:

1. Does `sys_db_object` know the table? If not — `unavailable / table_not_found`.
2. Does the Change form's own Default-view related list name `<table>.<field>`?
   If exactly one field — that is the parent column (`form_related_list`).
3. Otherwise, does the table's dictionary hold exactly one reference column to
   `change_request`? If so — that column (`dictionary_reference`).
4. Otherwise — `unmapped` (`no_parent_reference` or `ambiguous_parent_reference`),
   and **no rows are queried**. A guessed parent column is never used.

Columns come from the table's Default list layout (`sys_ui_list_element`),
falling back to its dictionary; `sys_*`, journal and password columns and the
parent reference itself are not shown. Rows are ordered by `u_order` where the
table has one (execution and rollback steps are a sequence), otherwise by
creation time, with `sys_id` as the tie-breaker. Paging uses the source's
`X-Total-Count`. Every section has its own state: `loaded` (with or without
rows), `unavailable`, `unmapped`, `forbidden`, `not_configured`, `error`.

Because the legacy participant column (`u_name`) versus `u_user` question is
answered by whichever columns the instance's list layout or dictionary actually
has, neither name is hard-coded.

## 3. Source verification (development instance, read-only)

Performed through CloudVision's own read-only client on 2026-09-29.

| Check | Result |
| --- | --- |
| `u_list_activity_promotions` … `u_risk_management` | **None exist on the development PDI.** Table API: `400 Invalid table u_perform_change`; `sys_db_object` has no such rows. The only custom `u_` tables are five CMDB query-result tables |
| Change form related lists | 11 entries, all out-of-box (`change_task.change_request`, `task_ci.task`, …). None of the six |
| Change form layout | Readable: Default view has 6 placed sections (main, Planning, Schedule, Conflicts, Notes, Closure Information); `u_state`, `u_type`, `u_duration` are on the main section |
| Live parent read | `CHG0030061` and `CHG0030078` read successfully; form sections, narrative (description / implementation / test / backout plans), impact and assignee rendered from the live record |
| Excluded form fields | `comments`, `work_notes` (activity stream). Dot-walked elements would be listed too; there were none |
| Environment field | Not present in the instance dictionary; the summary does not invent one |
| Writes | None. Every request in the fake-instance tests is asserted GET; production goes through `ReadOnlyTransport` |

**Consequence:** on the development instance all six sections honestly render
"הטבלה אינה קיימת במופע ServiceNow המחובר". Whether the company instance's
tables are linked by a form related list or a single reference column — and
therefore whether they load without further work — can only be verified there
(Phase 25, or any earlier read access to that instance). If a table is linked
by a defined relationship (`REL:`), it will show `unmapped`, and a verified
descriptor has to be added to `related.py`.

## 4. Deviation ledger (visual review)

Captures are in `docs/phases/18/captures/` (synthetic fixture, frozen clock
2026-09-03 12:00 Asia/Jerusalem); `*.compare.png` stacks the reference above
the implementation. Captured at each reference's actual pixel size.

| Region / state | Difference from the reference | Reason | Status |
| --- | --- | --- | --- |
| Reference files | Four of five images differ from the hashes recorded in the specification; `nextWeek_next2Weeks_next3Weeks.png` is now 2172×724, not 2048×682 | The owner replaced them. Captures use each file's real size | Recorded |
| Global header | Existing CloudVision blue shell with Hebrew RTL navigation, not the reference's dark navy LTR header with search/avatar | The shell is shared by every page; the specification forbids a duplicate or unrelated global redesign | Intentional |
| Week headers / titles | Sep 6 – Sep 12 (and Sep 6 – Sep 26), not Sep 7 – 13 | 7 September 2026 is a Monday; weeks start on Sunday | Authorised correction |
| Toolbar order | One order everywhere: presets `+3 | +2 | הבא | הנוכחי`, modes `חודש | שבוע | יום` | The references disagree with each other; the day image even repeats +3 | Authorised correction |
| Day view | Cards sit at their true hours in side-by-side columns, not as full-width bars at unrelated hours | Truthful time geometry | Authorised correction |
| Day view | Opens at 06:00 like the reference; activities outside the visible hours are announced by "↑/↓ N פעילויות …" buttons | The full day is scrollable; nothing overnight is silently hidden | Addition |
| Month | Real September 2026 grid (Aug 30 – Oct 3), half-width Friday/Saturday, rows grow with density | Reference grid is not a valid calendar and has near-equal weekends | Authorised correction |
| Team order | Alphabetical, unassigned last | No team ordering exists in the data; the reference order is a fixture's | Intentional |
| Team colours | Reference teams keep their reference families; any other team name is hashed onto the same 12-family palette | Stable per identity; two teams can share a family, and the label disambiguates | Intentional |
| Status badge | Shows the record's `u_state` label (e.g. ממתין לביצוע), never "מאושר" | The reference's green "approved" is mockup data; approval is not the lifecycle | Intentional |
| Modal density | Same hierarchy (summary, narrative, four full-width tables, total + risk row, source link); type is slightly larger than the reference, so the lower tables scroll within the dialog | Legibility; the dialog body scrolls | Remaining difference |
| Modal last row | Total rollback narrow on the left, risk wide on the right | Matches the reference | — |
| Related tables | Plain text cells, no coloured state pills | The pills are the mockup's styling of source text; colouring would assert semantics the source does not declare | Intentional |
| Calendar buttons | Labels `היום / השבוע / החודש` (owner's edit). Each jumps to the *current* day, week or month; it is lit only while the board shows exactly that period, so stepping away with the arrows leaves every button dark and stepping back relights it. Week headers on the board select that relative week alone; date headers open that day, lighting nothing unless it is today | Owner request after first review; supersedes the specification's "anchor on the first visible date" default | Changed |
| Card titles | Full activity name always shown, wrapped over as many lines as it needs; a lane grows to fit. Cards one narrow weekend date wide use a smaller face. The day view is the exception: a card's height is its duration, so a very short activity can still clip its text (full name in tooltip, accessible name and modal) | Owner request after first review: no "…" on names | Changed |
| Four weeks at 1944 px | Horizontal scroll with a sticky team gutter | Legibility floors (weekday 5.25rem, weekend 2.625rem) | Intentional |

Browser-timezone independence: `VIS-01` captured with the browser in
`Asia/Jerusalem` and `VIS-01-LA` with it in `America/Los_Angeles` are
byte-identical (same SHA-256).

## 5. Live review captures

Taken against a separate working-tree API instance on port 8001 (the running
application was not touched), real development data, real clock. Kept outside
the repository because they contain source records: month September 2026, the
real 17-activity 4 September, a week, the current week, and the `CHG0030061`
modal with the live form and six `unavailable` sections.

## 6. Tests added

| Layer | File | Covers |
| --- | --- | --- |
| Backend, PostgreSQL | `backend/tests/schema/test_activity_coordination_schedule.py` | half-open overlap, midnight edges, NULL-safe cancellation, broken schedules, ordering, partial coverage, as-of, 25-hour DST day, window validation |
| Backend, fake instance | `backend/tests/services/activity_coordination/test_source_reads.py` | which relationship is believed, never guessing, row query/order/total, forbidden vs error vs empty, metadata cache, value conversion (instants, durations, markup, references), live form layout and exclusions, schedule drift, GET only |
| Backend, API contract | `backend/tests/api/test_activity_coordination_api.py` | window contract, 422s, uniform 404, catalogue-only section keys, not-configured states, paging bound |
| Frontend, pure | `frontend/tests/coordinationModel.test.ts` | every preset transition, URL round-trip and normalisation, Sunday weeks, 7/14/21/28 dates, month grids, DST, titles, weights and RTL edges, segments, lanes, day columns, ten-way concurrency, palette |
| Frontend, rendered | `frontend/tests/ActivityCoordinationPage.test.tsx` | defaults and requests, family exclusivity, arrows, Database overlap in one colour, multi-day spans, ten simultaneous, dense month, empty vs failed, late responses, schedule notice, modal focus/Escape/inert, six section states, source link |

Four existing lifecycle guards that used `/coordination` as "the unbuilt
destination" now use `/dci` (Phase 20).

## 7. Carry-forward for the later `PROJECT_SPEC.md` / `PHASES.md` pass

- Final references and their current sizes/hashes (§4).
- Selection state machine, URL form (`time`, `from`, `to`, `view`, `date`, `activity`), rollover notice.
- RTL Sunday-first dates, half-width weekends, date-scale weekly board, true-hour day view.
- Team colour rule and the display-name team identity limitation.
- The three endpoints, the configurable `u_state` exclusion, and the metadata-driven related-section adapter.
- Source verification is pending for the six tables on the company instance.
