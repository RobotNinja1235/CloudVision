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

## 10. Addendum, 2026-10-02: the nature, similar activities, and a redesigned record

**Nature and type are two different things.** `u_type` ("סוג פעילות") is ServiceNow's
activity type: תיאום פעילות יחידתי, נוהל תקלה, פעילות מתפרצת. The **nature** ("מהות
הפעילות") is what the activity is in essence - תחזוקה, שדרוג, גיבוי ושחזור, מיגרציה,
גריטה, חידוש תעודות, טיפול בתקלה - and it is not a ServiceNow field: ChangeForge's
classifier chooses it and it is stored as `change_request.db_change_type`. The record
now shows both, and the Big Project activity table's "סוג" column is "מהות" (its sort
key is `nature`, not `type`).

**One rule for "the nature of an activity"**, shared by the record, the check for
similar activities, the dashboards and the Big Project page: the effective category -
`db_change_type`, and תחזוקה when it is empty or unknown (`effective_change_type`).

| Piece | Where |
| --- | --- |
| Nature with provenance | `app/services/activity_coordination/nature.py`: `Nature(value, source, confidence, classified_at, model)`. `source` is `ai` only when an accepted, current row of `change_classifications` backs the value that is shown; `default` when the activity has never been classified (or only has a pending default); `unknown` when the stored value has no current classification that agrees with it. A default is never presented as the model's decision |
| Similar activities | `app/services/activity_coordination/similar.py`. Computed per request from the mirror, **not stored**: one SQL statement per batch (a `VALUES` join with `count() over` and `row_number() over`), so the twenty records of a background batch cost one query, about 2 ms with `ix_change_request_planned_window` on 50 000 synthetic rows |

**Similar means** the same business service (compared after trimming) **and** the same
effective nature, planned in the two calendar months before the activity's own planned
start - or the last two months counted from now, when the activity has not started
yet. The activity itself and cancelled activities are excluded. When the activity has
no service or no planned start the answer is `unknown` with a reason (`no_service`,
`no_planned_start`) rather than "no". At most 25 are returned, newest first, with the
true `total`; the record says how many are shown of how many.

**The record's API.** `ActivityRecordResponse` gained `nature` and `similar`; both are
computed in the single route and in `/records`, so they ride the background load that
already fetches the records, and the record's own fields are ten (the configuration
item, `cmdb_ci`, is no longer read). The layouts of the related tables changed
(`rollback` wide, `rollback_total` narrow, `risk` full) so that "סהכ זמן חזרה לאחור"
sits beside "שלבי חזרה לאחור" and "ניהול סיכונים" has a row to itself.

**The record's design** (`frontend/src/features/coordination/`):

- **Hero**: the number, the short description and the description, in larger type -
  the description is the thing the meeting reads. The header title is centred.
- **The schedule is one thing** (`ScheduleRibbon`, `schedule.ts`): start on the reading
  side, end opposite, the planned duration between them in a pill, and under it a ruler
  of the days the activity touches, positioned by elapsed time (a 25-hour day is drawn
  at its length), with the activity marked on it, a line for the clock when it falls
  inside, and a sentence for where the clock stands (starts in N, running now, ended N
  ago). The duration is always the gap between the dates; if the stated duration
  disagrees by more than a minute the record says so quietly and shows both.
- **Facts**: team, service, status, type, nature and the check for similar activities,
  each in a card with an icon. The nature carries an "AI" badge (a gradient-bordered
  sparkle that shimmers; a card on hover or focus says it was set automatically by a
  model, how sure it was, when, by which model, and that ServiceNow does not hold it).
  The two fields CloudVision makes itself are shown in violet with "show field names"
  and say they are not ServiceNow's.
- **"האם היו פעילויות דומות לאחרונה?"** answers כן with a count, לא, or "לא ניתן לבדוק"
  with the reason; when there are some, the record lists them (number linked to
  ServiceNow, name opening that activity's record in the same window, team, planned
  start, state).
- **Files** take no row when there are none: a small chip in the top bar says
  "אין קבצים מצורפים" (or why the files could not be read, with a retry for a failure).
  The panel appears only when there are files.
- **Today** is tinted softly on the board: its column in the team timeline, its cell in
  the month, and the day view when the day shown is today, whatever the filter. The
  window that does not contain today is not tinted.

The motion (the badge's shimmer and sparkle) always runs; there is no switch for it, at
the owner's instruction.

**Checked in a real browser** at 1912 px and at 1344x752 (the body scrolls, nothing
collapses) and at 800 px (the schedule stacks). `coordinationDialogLayout.test.ts` still
pins the rule that keeps the body's parts at their height.

**Tests.** Backend: `tests/schema/test_activity_similar.py`,
`tests/api/test_activity_coordination_api.py`, `test_source_reads.py`,
`test_record_metadata_and_files.py`, `tests/services/assistant/test_nature_vocabulary.py`.
Frontend: `ActivityCoordinationPage.test.tsx` (the ten fields and the two CloudVision
makes, the schedule, the nature and its mark, the similar activities, the files chip,
today's tint), `coordinationSchedule.test.ts`, `coordinationRecordHelpers.test.ts`,
`coordinationRecordParsing.test.ts`.

**Carry-forward for the specification pass.** `PROJECT_SPEC.md` should say that the
record carries a nature and a similar-activities check that are CloudVision's own and
not stored, and that "סוג" on the Big Project table is now "מהות". Not edited, at the
owner's instruction.

## 11. Addendum, 2026-10-06: the record reads PostgreSQL, not ServiceNow

> **Amended the same day - §11.2 supersedes two statements below.** There is no `live` or
> `shadow` mode any more (`ACTIVITY_RECORD_SOURCE` has one value, `db`), and a file is no
> longer read from ServiceNow when opened: its bytes are stored in PostgreSQL.

Opening a record - and, because the page loads a board's records in the background as
soon as a filter is chosen, filtering the board - read the form fields, the files and the
six related tables live from ServiceNow: about eight requests per twenty activities, for
every user and every filter. The Change mirror already holds all ten form fields (the
synchronisation runs every ten minutes by `sys_updated_on`), so the live form read was
redundant; the six tables and the files are not in the mirror.

**The change.** A background synchronisation collects the related tables and the files'
metadata into four tables (migration `0032`) and the record is built from PostgreSQL.
(At the time of this addendum `ACTIVITY_RECORD_SOURCE` was `live`, `shadow` or `db`; see §11.2.)
Details, operation and rollout are in `docs/operations/ACTIVITY_RECORD_SYNC.md`; what matters
for the design:

- **Detect, then refresh.** Each related table and the attachments have a cursor of their
  own (`(sys_updated_on, sys_id)`, the Change mirror's keyset walk). A changed row only
  *marks its activity waiting*; the refresh reads that activity whole. A child changing
  does not touch its Change, which is why the Change's watermark cannot find it.
- **One activity, one moment.** A batch of up to twenty activities reads every stream and
  publishes only if all were read, in one transaction; a failure leaves the previous
  version, and the activity backs off. A capped read splits the batch.
- **A verified mapping, not a guess.** `activity_child_sources` stores the parent column
  and the kept columns per section; the synchronisation reads only that. A moved mapping
  stops that section's publication (`changed`) until `--accept`.
- **Deletions need the nightly comparison**, at 03:00 `Asia/Jerusalem` (cron trigger with
  that zone, DST included), once per local date, never at start-up, never run late, and
  never concluding anything from an incomplete or implausible read.
- **Honest states.** `not_synced` is not "empty"; `freshness` separates published,
  checked and reconciled, and the page warns when no cycle has completed for 15 minutes.
- **A file** was still read from ServiceNow when opened (25 MB cap), and in `db` mode only
  if the copy listed it. (Superseded: §11.2.)

**Tests.** `tests/schema/test_activity_children_sync.py` and `test_activity_children_runtime.py`
(real PostgreSQL, an in-memory instance that honours the queries sent),
`tests/sync/test_activity_children_scheduling.py`, `tests/api/test_activity_record_source.py`,
`tests/services/activity_children/test_compare.py`, and on the page
`ActivityCoordinationPage.test.tsx`, `coordinationRecordParsing.test.ts`.

**Not verified.** The development instance has none of the six tables and no attachment of
a Change. The related-table streams, the file-column mapping and the deletion comparison
are exercised against a double only; the company instance has to be checked (shadow mode,
`--compare`) before `db` is used there.

**Carry-forward for the specification pass.** `PROJECT_SPEC.md` should say that the record
is served from synchronised PostgreSQL tables, add the four tables and the nightly job, and
note the `ACTIVITY_RECORD_SOURCE` switch. Not edited, at the owner's instruction.

### 11.1 Review and development-demo verification, 2026-10-06

The owner created and populated the six tables in the development instance (CHG0030071).
What was checked and what changed:

- **Source and mapping.** Read through the production client: every table exists, the
  parent is `u_change` (a reference to `change_request`, from the form's related list),
  17 rows for CHG0030071 and no rows for any other Change, rollback 5 + 10 + 10 = 25 minutes
  and the total row 25 minutes. The six mappings are stored with the owner's column lists;
  legacy columns are not kept. The parent override is now **checked** against the metadata:
  one that names a different column than the metadata resolves leaves the section
  `unmapped` instead of being believed.
- **Source/API comparison.** CHG0030071, CHG0030086 and CHG0030089 compared field by
  field (state, columns, row ids in order, totals, kind, raw value and display of every
  cell, file metadata): no difference. The comparison found that the copy gave an integer
  state the kind `choice` where the live record gives `number`; fixed, and the CLI
  comparison now compares kind and label as well as value.
- **Deletions.** The refresh used to retire whatever a read did not return, so an empty page
  (an ACL change) emptied sections. Removals that look like a read problem are now held back
  (migration `0033`, `pending_removals`) until a later complete read, a confirmation time
  later, still reports them; the comparison marks, the refresh decides. Incomplete reads
  (failed, 403, a failed second page, a page cap) conclude nothing.
- **Interrupted runs** are closed as failed after two hours and do not block a retry.
- **Freshness** now says whether this record's refresh failed (and when it was published),
  whether a change is waiting, and which streams failed in the latest cycle.
- **Files.** The 25 MB limit is enforced on the streamed bytes, not on the metadata.
- **Not verifiable.** No attachment of CHG0030071 is visible to the service account; the
  attachment path was verified on the real files of CHG0030086 and CHG0030089, and the demo
  stays on `live` until a file attached to CHG0030071 can be read.

### 11.2 DB-only operation and the files' bytes, 2026-10-06 (later)

The owner changed an earlier decision: **a file's metadata alone is not enough - its bytes
are stored in PostgreSQL, and nothing a person does in the application may cause a request to
ServiceNow.** Until then opening a file still asked ServiceNow twice (the attachment's record,
then its bytes), `ACTIVITY_RECORD_SOURCE` was still `live` on the running development
application (the old process logged 1,755 `servicenow_request` lines, including the two per
file opened), and the DB-only record had been tried only in a temporary instance.

**What changed.**

- **Storage.** Migration `0034_attachment_content`: `activity_attachment_content` (one row per
  file, `BYTEA`, its length, SHA-256, the source version it belongs to, name, type, size, publication
  time - the database checks that length and digest describe the bytes) and, on
  `activity_attachment_files`, the instance (`source_instance`; the identity is now
  `(source_instance, sys_id)`), the version as the source wrote it, and the durable state of the download
  work (`content_status`, failure classification, attempt, count, back-off). Existing files stay
  metadata-only and `pending`: that is the backfill, no watermark is reset.
- **Work is data.** A file is work when its stored version is absent or older than the observed one
  (`sys_updated_on`), and its back-off has passed - so a failed download survives a cursor that moved on,
  a crash and a restart, and an unchanged file is never fetched again. The content step runs at the end of
  the cycle and of the nightly comparison; there is no second scheduler.
- **Replacement.** Stream into a temporary file (counted, hashed, 25 MiB enforced on the bytes received),
  revalidate a whole round against the source in one batched read, then publish in a short transaction that
  locks the row and refuses to put an older version over a newer one. Identical bytes under a newer version
  advance the version without a rewrite. A failed or mismatched download leaves the previous valid version
  served, and the record names it as such (`outdated`).
- **Deletions.** The existing `pending_removals` protection extends to the bytes: a confirmed removal sets
  the tombstone and deletes the bytes in one transaction; a disappearance that reverses cancels it.
- **The request boundary is code.** The HTTP middleware marks each request; the ServiceNow client (both its
  methods and its transport) refuses while it is marked, with an error that is not a `ServiceNowError`.
  `ACTIVITY_RECORD_SOURCE` accepts only `db`; `live` and `shadow` fail at start-up. The record, the batch the
  page loads in the background, a section and a file are served from PostgreSQL; a file whose bytes are not
  stored is a deliberate local 409, never a fetch or a redirect.
- **The page** says what is stored for each file (current, an earlier version with the reason the newer
  one is not here, waiting, failed, above 25 MB), puts the stored version in the file's address, shows no link
  for a file it cannot deliver and no address of ServiceNow anywhere.
- **Operator tools.** `--attachments` (backfill / repair), `--status` (files, bytes, oldest outstanding work,
  removals awaiting confirmation) and `--compare N --content` (size and SHA-256 of every file against the
  source). A mapping verified against another instance stops the cycle until it is accepted.

**Tests.** Backend, against real PostgreSQL and an in-memory instance that honours the queries and streams the
bytes: `tests/schema/test_attachment_content_versions.py` (versions, replacement, races),
`test_attachment_content_integrity.py` (bytes, limit, failures, concurrency), `test_attachment_content_removal.py`
(deletions), `test_attachment_content_lifecycle.py` (backfill, start-up, locks, the night),
`test_attachment_content_migration.py` (0034 on populated data, both ways), `test_activity_record_db_only_api.py`
(the real application with the network rigged to fail), `tests/servicenow/test_request_boundary.py`,
`tests/api/test_activity_record_source.py`, `tests/sync/test_activity_children_scheduling.py`. Frontend:
`coordinationRecordFiles.test.tsx`, `coordinationRecordParsing.test.ts`, `ActivityCoordinationPage.test.tsx`,
`useRecordPrefetch.test.tsx`. Measured at scale on the test database: `tests/perf/measure_activity_record_sync.py`.

**Verified on the running development application.** Migration `0034` was applied by the start script
(`start-cloudvision.cmd -Restart`), `ACTIVITY_RECORD_SOURCE=db` set in `.env` (it was unset, which meant `live`), and
the start-up cycle fetched the six files that had been metadata only: 159,477 bytes, none failed. Then, against
ServiceNow with the manual tool: `--compare 0 --activity CHG0030071 ... --content` - **6 of 6 files identical in size and
SHA-256**, and no difference in the records of CHG0030071 (participants 3, preparations 3, execution 4, rollback 3, rollback
total 1, risk 3), CHG0030086, CHG0030089 and CHG0030093. The service account now sees two files on CHG0030071 (the owner added
them). Through the running API the three records and five files were served in 0.22 s, each file in 5-16 ms against 1,162 ms
(and two ServiceNow requests) for the same file on the previous `live` process, and **the API process logged no
`servicenow_request`** at all. At scale on the test database: 2,000 activities, 48,000 related rows, 200 files - the first fill and
backfill 24 s in one cycle (198 files and 246 MB stored, 2 above the limit left alone), an unchanged cycle 0.1 s and no binary
request, 10 changed files 10 downloads and 188 skipped, a batch of 20 records 35 ms and 15 SQL statements with no file bytes
(`docs/operations/ACTIVITY_RECORD_SYNC.md`, "Measured"). **Negative control:** with the file route temporarily given
back its old call to ServiceNow, 13 of the application tests fail - with the in-code boundary on (the handler is refused) and,
with the boundary switched off, because the rigged transport trips; the route was then restored byte for byte.

**Not verified.** That replacing a file's content changes its `sys_attachment.sys_updated_on` (fixtures only; the
development instance was read-only for this work); the field-attachment (`ZZ_YY<table>`) representation of a file
(the development instance has no file column); anything on the company instance (ACLs, the real size distribution).

**Carry-forward for the specification pass.** `PROJECT_SPEC.md` should say that the files' bytes are stored in
PostgreSQL (one table, the current version), that ServiceNow is read only by the scheduled synchronisation, the
nightly comparison and manual tools, and that there is no per-request source read. Not edited, at the owner's
instruction.
