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
| Parent form | `GET /api/activity-coordination/activities/{sys_id}` — summary from the mirror, form read live from ServiceNow using the instance's own Default-view form layout (`detail.py`, `metadata.py`). **Superseded by §9**: the record now carries only the eleven fields the owner named, and the files and first related rows with them |
| Read-only adapter | Existing `ServiceNowClient` behind `ReadOnlyTransport` (GET only). Two new read methods: `get_records_page`, which returns the `X-Total-Count` total, and `get_attachment_file`, which reads one attachment's bytes (§9) |
| Six related sections | `GET /api/activity-coordination/activities/{sys_id}/related/{section}`; fixed catalogue in `related.py`. Since §9 the record carries each section's first rows and this route serves the rest ("load more") |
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
| Backend, API contract | `backend/tests/api/test_activity_coordination_api.py` | window contract, 422s, uniform 404, catalogue-only section keys, not-configured states, paging bound; since §9 the record, the batch and the file route |
| Backend, fake instance (§9) | `backend/tests/services/activity_coordination/test_source_reads.py`, `test_record_metadata_and_files.py` | the narrow field list and dictionary reads, files by column value / by `ZZ_YY` name / loose, per-piece states, twenty records for the requests of one, rows divided by parent, the row limit and the page cap, the metadata cache, malformed identities, the file read and its refusals |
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

## 8. Addendum, 2026-10-01: approving an activity

The coordination meeting walks the board and agrees activities one by one. The
page now records that: an **"מאושר"** button in the activity's record stamps it as
approved, and a small round stamp shows on its card.

**Where it lives.** Migration `0031_activity_approval_events` adds one table. It is
**append-only** - one row per approval or withdrawal, never updated or deleted; the
latest row for a Change is its state - so withdrawing is not erasing, and an
activity that was approved, withdrawn and approved again keeps all three rows.
It is keyed by the Change's `sys_id` with **no foreign key to the mirror**: a full
re-import rebuilds the mirror, and an approval is something a person did here, so
it must neither block that rebuild nor be cascaded away by it. **ServiceNow is not
involved and stays read-only.** The two new routes write to this table only.

**Approved for which plan.** An approval stores the mirror's planned window at the
moment it was given. When the window later differs, the approval is still reported
but with `plan_changed`, and the page shows "אושרה לתזמון קודם" (orange, with what
was agreed), offers "אישור מחדש" and counts it apart from the approved ones: the
meeting did not agree to the plan the activity now has. Whether it differs is the
server's judgement; the page never compares two windows.

**API.**

| Route | Does |
| --- | --- |
| `POST /activity-coordination/activities/{sys_id}/approval` | Approves for the plan the mirror holds now. Idempotent for that plan (the first stamp is kept); a changed plan approves again as a new event. 404 for an unknown or malformed id. |
| `DELETE /activity-coordination/activities/{sys_id}/approval` | Writes a withdrawal. Safe to repeat - nothing is written when nothing is approved. Needs no mirror row. |
| `GET .../activities`, `GET .../activities/{sys_id}` | Now carry `approval` (or `null`). The board's is one query for the whole window. |

Neither write takes a body: the browser names the activity and the server reads the
plan. Both verbs were already in the CORS allow-list; its comment in `main.py` now
names these routes.

**Page.** A stamp beside the card's title (a mark, never a colour - a card's colour
is its team's); the card's accessible name ends with "מאושר" or "אושרה לתזמון קודם";
a chip in the record's header; a bar at the top of the record with the stamp (it
lands with a short animation), the time it was given in the application zone, and
the buttons; and a line above the board, "אושרו N מתוך M פעילויות". A failed save
says so and changes nothing. (The bar was afterwards reduced to a small control at
the record's top right - the chip carries the status and lands with the animation;
see §9.)

**Tests.** `backend/tests/schema/test_activity_approvals.py` (PostgreSQL: latest
event decides, plan snapshot, append-only, one statement per window, no foreign
key), `tests/api/test_activity_coordination_api.py` (contract: only the identity is
read from the request, only two verbs, the reads still refuse writes),
`frontend/tests/ActivityCoordinationPage.test.tsx` and
`coordinationApprovalParsing.test.ts`.

**Not done, on purpose.** No approver identity: the application has no sign-in, so
an approval records when, not by whom. If the company adds one, `approved_by`
belongs on the event row.

**Carry-forward for the specification pass.** `PROJECT_SPEC.md` §27.4 describes the
coordination page as three read endpoints. The approval is the one write on it, to
CloudVision's own table (migration `0031`), and the two routes above are the only
new ones; the specification was not edited, at the owner's instruction.

## 9. Addendum, 2026-10-01: the record shows what the owner named

After using the page the owner specified the record exactly: the eleven fields in
the Change form, the form's two file fields ("תחקירים קודמים"), anything attached to
the Change, and the six related tables as they were. Everything else the first
version read - the form's layout, its narrative, risk and impact, the assignee, the
"more details" disclosure and the list of fields it left out - is gone. It was a
request for hundreds of fields in order to display eleven.

**One record is one answer.** `GET /activity-coordination/activities/{sys_id}` now
returns an `ActivityRecordResponse`: the mirror's summary, the approval, the form
fields, the files, and the six sections with their first rows. Every piece has its own
state (`loaded`, `forbidden`, `not_found`, `unavailable`, `error`, ...), so a piece that
could not be read is a state the page draws and the others are whole.

| Piece | How it is read |
| --- | --- |
| Form fields | One `change_request` read with `sysparm_fields` of exactly `number`, `assignment_group`, `business_service`, `cmdb_ci`, `short_description`, `description`, `u_state`, `u_type`, `start_date`, `u_duration`, `end_date` (plus the file columns). Only those the instance's dictionary has are shown, with the instance's own label, in form order; the technical name travels with every value. Dictionary: two narrow `sys_dictionary` queries (the named elements; the `file_attachment` / `user_image` columns) instead of the table's several hundred rows, cached per instance (`metadata.py`) |
| Files | One `sys_attachment` read for the Change's attachments (`table_name` is `change_request`, or `ZZ_YYchange_request` - the name ServiceNow files a file column's attachment under). A file belongs to the column that holds its identity, or whose name it carries; anything left is "קבצים מצורפים". A column with no file is still listed ("לא הועלה קובץ"): nothing uploaded is a statement, not an absence. The bytes are not read here |
| Six sections | The existing resolution (§2), unchanged, with the first 50 rows each; `total` is the activity's count when the read reached the end of the table and unknown when it stopped at its page cap, and `has_more` says whether to offer "טען עוד", which asks the section's own route for the rows after the first ones |

**Several records cost about one.** `GET /activity-coordination/records?ids=a,b,...`
takes up to twenty identities (an unknown one is reported in `unknown`, a malformed one
is a 422) and returns their records. Every ServiceNow request inside it asks for all
of them at once - `sys_idIN` for the form fields and the files, `<parent>IN` for each
related table, answers divided up by parent afterwards - and the eight requests run
side by side. Against the connected instance, 17 records took 0.70 s and the same 17
one at a time 11.37 s; the two answers were identical.

**Files are served by this server**, because the browser has no ServiceNow
credentials: `GET /activity-coordination/attachments/{id}/file[?inline=true]`
(`attachments.py`). In order: the attachment must be a Change's (an incident's, an
article's or a user's is the same 404 as a missing one); that Change must be one the
mirror knows; its size - from the attachment record, before a byte is downloaded - may
not exceed 25 MB, and the bytes are checked again; the content type is the stored one
only if it is a plain `type/subtype`, and only a short list of picture types
(never SVG) is ever shown in place - everything else is sent as opaque bytes, as a
download, with `nosniff` and a sandboxing policy. GET only, through the client whose
transport refuses every other verb.

**The page.** As soon as a filter puts activities on the board, `useRecordPrefetch`
loads their records in the background - earliest first, twenty to a request, one
request at a time, skipping any that is already fresh or on its way, and starting over
(stopping the job in flight) when the set of activities changes. A failed request is
silent; the record then loads on the click with its own error and retry. A record
written while its batch was in flight - opened and approved - is not overwritten by the
older answer. The records go into the cache entry the modal reads (fresh for two
minutes, kept for thirty), so opening one is instant, and an older one is shown at
once and refreshed behind. A short line above the board says how far the load has got.

The modal: the **approval controls** are a small control at the top right of the
record (the status is the header's chip), not a row of their own; **"הצג field_name"**
sits at the top left and puts the real technical name beside every field, file column
and table column (remembered in the browser); the fields are a grid of facts followed
by the two long texts; the files panel lists each column's files and the record's own,
with a preview for a picture and a download for the rest; the six tables are as they
were. If the form cannot be read the page says why and shows the mirror's copy of the
nine fields it keeps - it does not invent the configuration item or the description.

**Verified live (read-only).** On the connected instance the eleven fields come back
with exactly the labels on the owner's form ("Number", "Assignment group", "Service",
"Configuration item", "Short description", "Description", "סטטוס פעילות", "סוג פעילות",
"Planned start date", "משך מתוכנן", "Planned end date"), the batch equals the single
reads, and the six tables are `unavailable` as in §3. **Not verifiable there:** the
instance has no file-attachment column on the Change form and no attachment of a Change,
so how the file columns store their file is covered by test doubles only (the fake
instance answers both ways ServiceNow is known to link one). Check one real Change on
the company instance first.

**Found only in a real browser.** At the height of an ordinary laptop screen the
files panel collapsed to a line: the body of the modal is a column, a column's items
shrink to fit it, and a part with `overflow: hidden` has no minimum height to stop it.
Every part of the body now keeps its height (`.coord-dialog__body > *`) and the body
scrolls; `coordinationDialogLayout.test.ts` pins the rule on the stylesheet, because
jsdom lays nothing out and no component test could see the collapse.

**Tests.** Backend: `tests/services/activity_coordination/test_source_reads.py` and
`test_record_metadata_and_files.py` (above), `tests/api/test_activity_coordination_api.py`.
Frontend: `ActivityCoordinationPage.test.tsx` (the record, the field names, the files,
load more, the background load), `useRecordPrefetch.test.tsx`,
`coordinationRecordParsing.test.ts`, `coordinationRecordHelpers.test.ts`,
`coordinationApprovalParsing.test.ts`, `coordinationDialogLayout.test.ts`.

**Captures.** The images under `docs/phases/18/captures/` were not regenerated; they
show the record as it was reviewed in §4. `frontend/scripts/coordination-fixtures.mjs`
and `capture-coordination.mjs` follow the new record contract, so the next capture
run shows the new record.

**Carry-forward for the specification pass.** `PROJECT_SPEC.md` §27.4 lists the
coordination endpoints; the record route now also serves files and the first rows of
the six tables, and two routes were added: `/records` and `/attachments/{id}/file`.
The specification was not edited, at the owner's instruction.
