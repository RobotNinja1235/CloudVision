# Revision of 2026-10-01: the owner's review of the dashboards, DCI, Big Project and coordination

Status: **implemented and tested; not committed.** This note is the umbrella for the
rounds of changes the owner asked for after using the product. The parts that belong
to a phase are recorded in that phase's own notes (Phase 18 §8-§10, Phase 19 §10-§11,
Phase 20 §10-§11); the rest is recorded here. `PROJECT_SPEC.md` and `PHASES.md` were
**not** edited, at the owner's instruction, so what they say about these areas is
the earlier design, and the carry-forward items below are for the later
specification pass.

Standing constraints, all observed: nothing deleted or reset (no volumes, database,
model caches, WhatsApp exports or project data); ServiceNow is read-only and
GET-only - no ServiceNow write was added; Grafana is read-only (one dashboard GET,
one datasource query POST); no commit and no push.

| Area | What changed | Recorded in |
| --- | --- | --- |
| Header, all pages | Larger navigation text; a hover effect between destinations; an arrival effect on the page you choose; CSS only | §1 |
| Knowledge sources | A link icon on the ServiceNow card and on the Grafana dashboard card | §2 |
| פעילויות | Teams with no bar are left out of the two timing charts; a wider filter card for a custom range | §3 |
| טיקטים / תקלות / בקשות | The same filters as פעילויות, a team selector on each, the Changes page format | §3 |
| Custom dates, every dashboard | "מתאריך" and "עד תאריך" are as wide as their value and the calendar icon | §3 |
| הפרויקט הגדול | The dashboards' range control in the page head, sortable activity columns, wider columns, cancelled activities gone, no status filter; then a compact filter card and "מהות" in place of "סוג" | §4, §8 |
| קווי הDCI | Redundancy states, "השבתה", site drawer, when a line fell, new header and filters; then hour presets, hours in the custom range, coloured connections, a circuit glyph, "סוג" for the family, a redesigned history | Phase 19 notes §10-§11, Phase 20 notes §10-§11, §5 |
| תיאום פעילויות | An "approved" button that stamps an activity; then a record of exactly the owner's fields, files, background loading and technical field names; then the nature, a similar-activities check, a redesigned record and today's tint | Phase 18 notes §8-§10, §6, §8 |
| Every time filter | The default is the last three months | §9 |
| Start and stop scripts | Faster, honest exit codes, logs, fail-fast, no false "ready", narrow `.cmd` wrappers | §7, `docs/operations/RUNTIME_ORCHESTRATION.md` |

## 1. Header and motion

The navigation text is larger (1.12 rem, semi-bold; never above weight 700, whose
heavier cuts have no Hebrew). **Hovering** a destination grows an underline from the
middle of its label, lifts the label a pixel and steps the other links back, so the
one under the pointer is the one you see. **Choosing** a page makes the new link
pop, spreads a ring of light from it and crosses it once with a band of light in the
direction the text is read; a press dips and springs back. All of it is CSS - nothing
is measured and no script runs for it, so nothing can fall behind the pointer. The
"סטטיסטיקות הענן" dropdown keeps its entrance animation, which the owner singled out.

**There is no switch for motion, and nothing gates it.** A first version offered a
button to turn animations off, and read the operating system's reduced-motion
flag. The owner did not ask for that and rejected it: the animations are part of
the product and must always run, and on the owner's Windows the flag reports
"reduce" - so honouring it made every animation silently disappear. The button, its
state and the flag are gone. `tests/headerMotion.test.tsx` scans `frontend/src` and
fails if a `prefers-reduced-motion` query, a `matchMedia` call or a `data-motion`
attribute appears anywhere, including in a comment.
That supersedes the Phase 16.1 note that asked for reduced-motion to be honoured.

## 2. Knowledge sources

The ServiceNow card and the Grafana dashboard card each carry a link icon that opens
the configured address in a new tab (`rel="noopener noreferrer"`). Both addresses
are the application's own configuration, validated as http(s) on the server and
again in the browser; the browser never calls either system.

## 3. The four statistics dashboards

**פעילויות.** The two timing charts no longer list a team that has no bar - a team
with nothing to draw said nothing and took a row. The tables are unchanged. When
"טווח מותאם" is chosen the filter card widens on its leading edge, to give the two
dates room.

**Custom dates are as wide as their content.** On every page that shows the shared
custom range - the filter card has `.time-range__custom` - "מתאריך" and "עד תאריך"
are exactly as wide as the date and its calendar icon, and so narrower than "טווח
זמן" and the team selector beside them. It is one CSS rule on the card
(`.stats-filters:has(.time-range__custom)`: a `max-content` column for the range
selector and the two date fields sharing what is left), so the pages cannot drift
apart. **The DCI history filter is the one exception**: its two fields hold a time
as well as a day (§5), and are sized for that.

**טיקטים, תקלות, בקשות.** Each page now has the Changes page's filter card and a
team selector, and its layout follows the Changes page: the lifecycle strip, the
charts, the top tables - each in the form that suits what it counts. "תקלות" is the
Problem dashboard (it was "בעיות"); "טיקטים" is Incidents.

**The team filter contract.**

- `team` is a ServiceNow assignment group's `sys_id`. It is a bound query parameter,
  never interpolated, at most 64 characters. Absent or empty means every team.
- The options come from `GET /api/analytics/{incidents|requests|problems}/teams`.
  They are not scoped to the date range, leave out the unassigned, and are
  validated by the page (every named option is mapped; every id is unique).
- Snapshots ("מצב נוכחי") take `team` but never a range; the range sections take
  both. The page keeps the two apart with a scope chip on each section.
- The Problem drill-down keeps its own spelling, `team_id`.
- The URL carries the choice, so a link reopens the same view.

**What the pages still refuse to do:** show a zero while a section is loading, invent
a label the data does not have, or accept a response whose totals do not add up.
Records that cannot be placed (no team, no resolution time) are counted and said,
not dropped.

## 4. The Big Project page

**Size and weight.** Each section is a larger card with more room and a minimum
height. What each is *for* is the largest and darkest thing in it: the message text
(1.1 rem, the heading colour) with the sender in bold and the time muted, and the
activity's name (1.08 rem, semi-bold) with the record number bold. The labels around
them are smaller. The page itself is wider - up to 125 rem, about 1600 px on a
1912 px screen - so both columns have room on both sides.

**The phrase that put a record on the page is marked where it occurs.** Both
endpoints already say which configured term matched (`matched_terms`); the page
wraps it in a `<mark>` (a soft highlight, bold). Nothing about the text changes - the
same characters in the same order - and the match follows the server's rule as far
as a browser can (case-insensitive; the whitespace the project contract counts,
including the two no-break spaces, matches a space). A term that differs only in its
Unicode composition is simply not marked.

**One range, the dashboards' own control.** An earlier version gave each section its
own pair of dates. The owner asked for the field the Activities page has, with that
page's logic, in the page head at the title's height. So the route now opts into the
shared range (`usesTimeFilter: true`): the same `StatisticsHeader`, the same
`טווח זמן` selector with its presets and its "מתאריך" / "עד תאריך" fields, the same
state - a second implementation written to look alike is where "last month" would
start to mean two things. The per-section date pairs, and the helper that built them
(`dateWindow.ts`), are gone rather than kept beside it.

The page sends the one range to both endpoints, which place their records on their
own clocks:

| | Messages | Activities |
| --- | --- | --- |
| Placed in the range by | when the message was sent | the Change's **planned start** - exactly how the Activities dashboard's lifecycle strip places one, so a range selects the same activities on both pages |
| Other filters | free text, sender, order | free text, team, service |
| Order | newest first, or oldest | any column (below), newest planned start by default |

- The API takes optional `from` and `to`: timezone-aware instants, half-open
  (`from <= t < to`), either may be absent. The contract is `OpenWindow` in
  `app/schemas/time_range.py`. A change of range returns both lists to page one.
- **What the range leaves out is said.** A Change with no planned start has no place
  on a calendar, so a range cannot include it; the activity section reports how many
  ("N פעילויות ללא תאריך התחלה מתוכנן אינן נכללות בטווח הזמן"), so "nothing this
  week" and "nothing dated this week" do not read the same.
- **Every activity column sorts.** Clicking any header sorts the whole list by that
  column, descending the first time and reversed on the next click; another column
  starts descending again. It is the server that sorts (`sort` and `direction`,
  NULLs last, `id` as the tie-break) because the table is paged - a browser sorting
  the page it holds would reorder 25 rows of thousands - and a new order returns to
  page one.
- **Columns** are named "מספר", "שם הפעילות", "צוות", "שירות", "תאריך התחלה",
  "תאריך סיום", "סטטוס", "סוג" (the last four were "התחלה מתוכננת", "סיום מתוכנן",
  "מצב", "סוג פעילות").
- **Cancelled activities (`u_state = 4`) are not part of the page** - not in the
  list, not in its count, and not as the activity shown under a message.
- **There is no status filter.** It was removed together with the logic behind it
  (the `state` parameter is gone from the API); the "סטטוס" column stays.
- "ניקוי סינון" appears in a section's header only while it is filtered.

**Why a message says "לא אותרה פעילות ServiceNow מקושרת".** The line is the page's
way of saying that Phase 09 holds no link between that message and a Change. Phase 09
links a message to a record only when the message **names** it - a record number such
as `CHG0030079`, or a pasted ServiceNow link, which carries the `sys_id` - and exactly
one row of the local ServiceNow mirror answers to that name. The one inference it makes
is that the replies in a conversation belong to the record when every explicit
reference in that conversation points at the same one. So the line appears when the
message names no record, or names one the mirror does not hold (not synchronised yet,
or gone from ServiceNow), or names one that more than one row answers to, or a
reviewer rejected the link. (Where it found several possible activities and declined
to choose, the page says that instead: "שויכו N פעילויות אפשריות — לא נבחרה אחת".)
There is no way to request a link from the page: writing the Change number in the
message (or its conversation) is what makes one, after the next WhatsApp
import and correlation run.

**Tests.** `backend/tests/schema/test_big_project_membership.py` and
`test_big_project_messages.py` (PostgreSQL: the half-open edges, overlap, undated,
sorting with NULLs, cancelled, escaping, composition, paging),
`tests/api/test_big_project_api.py`, `tests/api/test_time_range.py` (`OpenWindow`),
and on the frontend `BigProjectPage.test.tsx` (the shared range, the sortable
headers, the renamed columns) and `bigProjectSegments.test.ts`.

## 5. DCI: the second round

The state rules are in Phase 19 notes §10 and the page's first revision in Phase 20
notes §10. This round, all on the DCI page only:

- **Hours.** Three presets no other page has - "שעה אחרונה", "3 שעות אחרונות", "12
  שעות אחרונות" - and a custom range whose "מתאריך" and "עד תאריך" fields hold a
  **day and a time** (to the minute; the end is exclusive and must fall after the
  start). The page holds that selection in its own hook (`useDciRange`), not in the
  shared state the other dashboards read, so an hour preset cannot leak onto a page of
  Changes that has no way to name it. A rolling hour keeps rolling: the clock is read
  again every minute while an hour preset is selected.
- **History buckets follow the span**, because the source is read every five minutes:
  up to 3 hours - five-minute buckets, up to 12 hours - quarter-hours, then hours, then
  days. The wire contract gained `five_minutes` and `fifteen_minutes`; the frontend
  validator knows them.
- **A connection's line has its tile's colour** (healthy, partial, at risk, outage,
  unknown), in hues strong enough for a graphic on the pale canvas (3:1,
  `dciContrast.test.ts`).
- **A circuit glyph replaces "↔"**: a ring at each end and a line with heads at both
  ends, in SVG (`PairGlyph`). An arrow says "to"; a circuit is two places and the link
  between them.
- **"משפחה" is "סוג"** everywhere on the page (the DATA and OOB groups of lines).
- **Everything under "טופולוגיית DCI" was redesigned**: the history is a strip of four
  cards (outages that began, the peak number of lines seen down, the duration of the
  outages whose two ends are both confirmed, and observation coverage - how many of the
  range's periods anybody observed), two charts in the map's own colours, one line for
  the metrics the source cannot supply, and an outage table that says which starts are
  confirmed and which are only the first time anyone saw the line down. Nothing is
  invented: a period with no observation is not drawn as zero.

## 6. תיאום פעילויות: the record

The record (the modal that opens from a card) was rebuilt to show **exactly what the
owner named**. The design and its evidence are in Phase 18 notes §9; in short:

- The form fields were the eleven in the ServiceNow form, read with a field list of
  exactly those names and shown with the instance's own labels ("Number", "Assignment
  group", "Service", "Configuration item", "Short description", "Description", "סטטוס
  פעילות", "סוג פעילות", "Planned start date", "משך מתוכנן", "Planned end date"). The
  configuration item was dropped in the second round (§8); the record reads ten. The
  rest of the form is not read.
- **Files**: the form's file-attachment columns ("תחקירים קודמים" and its twin) and
  whatever is attached to the record, listed with name, size and uploader and opened
  through the server; a picture is previewed in place. The six related tables stay as
  they were.
- **Opening is instant.** As soon as a filter puts activities on the board, their
  records are loaded in the background - twenty to a request, earliest first, one
  request at a time - so the click finds the record already there. A batch of twenty
  costs about what one record does (against the connected instance: 17 records in
  0.7 s, against 11.4 s one by one, with identical content). In a real browser on the
  running stack, with a month of 36 activities loaded in two requests, a click put the
  whole record on screen in 43 ms and made no request of its own.
- **"הצג field_name"** at the top left of the record shows the real ServiceNow
  technical name beside every label, file column and table column. The choice is
  remembered in the browser.
- **The approval is a small control**, not a row of its own: the "מאושר" button sits at
  the top right of the record, with the field-names choice at the top left.

## 7. The start and stop scripts

The owner asked for a review of `start-cloudvision.ps1`, `stop-cloudvision.ps1` and
their `.cmd` entry points after errors on first use, and for them to be run and
tested. What was wrong, and is fixed (the full description is in
`docs/operations/RUNTIME_ORCHESTRATION.md`):

1. A forced stop took about 51 seconds: the polite close request is refused by
   hidden-console processes, and each was waited for in full. Stop now asks once,
   waits briefly, and then ends a re-validated process tree.
2. The exit code was lost when the script was run with `-File`, and dot-sourcing it
   leaked its variables into the caller. Both scripts now end with explicit codes and
   re-run themselves out of process when dot-sourced.
3. Failures were slow and silent. Every service's output now goes to
   `.runtime\logs\`, and a wait gives up the moment the process it is waiting for has
   died.
4. "Backend ready" could be a different program on the same port. Readiness now needs
   the health answer **and** the listener to belong to the process this script started.
5. The ownership rule existed twice; it is now one set of helpers in
   `scripts/cloudvision-ownership.ps1`, with tests (`Test-CloudVisionOwnership.ps1`,
   122 checks, and `Test-CloudVisionLifecycleSafety.ps1`, 27).
6. The `.cmd` wrappers pass only an allow-list of switches, forward the exit code and
   print usage for anything else.

Verified live: stop, start, restart, a cold start, repeating each, a port taken by a
stranger, and a service that dies on start. A restart of the whole stack now takes
about fifteen seconds.

## 8. The second round on the record, the nature, and the Big Project filter (2026-10-02)

**The nature and the type are different fields.** "סוג פעילות" is ServiceNow's `u_type`
(תיאום פעילות יחידתי, נוהל תקלה, פעילות מתפרצת). "מהות הפעילות" is the activity's
category - תחזוקה, שדרוג, גיבוי ושחזור, מיגרציה, גריטה, חידוש תעודות, טיפול בתקלה -
which ChangeForge's classifier chooses (`change_request.db_change_type`); ServiceNow
does not hold it. The record shows both. Where the product said "סוג" and meant this
category, it now says "מהות": the Big Project activity table's column and its sort key
(`nature`). The assistant understands "מהות", "מהות הפעילות" and "מהות השינוי" as the
grouping by category, and still accepts "סוג" for it, so no earlier question breaks.
The rule for the value is the one the dashboards already use: the stored category,
and תחזוקה when there is none. The record marks it as the model's decision only when an
accepted current classification backs the value; an activity nobody classified says
"ברירת מחדל".

**The record, redesigned** (design and evidence in Phase 18 notes §10):

- the start, the end and the planned duration are drawn as one interval with a ruler of
  the days it touches, the clock on it, and a sentence for where the clock stands; the
  duration is always the gap between the dates, and a disagreement is mentioned quietly;
- the description and every value are larger; the title is centred;
- the nature has a small shimmering "AI" badge that explains itself on hover or focus;
- the configuration item is gone; "משך חזרה לאחור כולל" sits beside "שלבי חזרה לאחור" and
  "ניהול סיכונים" has its own row;
- no files: one small chip in the top bar instead of a row and a paragraph;
- a new answer that is not stored anywhere, "האם היו פעילויות דומות לאחרונה?": the same
  service and the same nature in the two months before the activity (or the last two
  months, if it has not started). When it is כן, the similar activities are listed in
  the record, and each opens its own record. It is computed with the record and rides
  the same background load, so it is there when the card is clicked;
- on the board, today's column (team timeline), cell (month) or day is tinted softly,
  whatever the filter.

**The Big Project filter** is a compact card: the range select alone at about 328 px,
and with a custom range the select with "עד תאריך" and "מתאריך" beside it at about
550 px, as in the owner's two pictures. It is the dashboards' control with a `compact`
layout, not a second control.

## 9. The default time range

Every time filter in the product now opens on **the last three months** (it was the
last week): the statistics dashboards and the Big Project page (the shared provider),
the Change pages (an address with no range is read as the last three months) and DCI.
A range in the address, or one the user picks, is untouched. The coordination board is
not a time filter of this kind (it has its own week presets) and is unchanged.

## 10. The record reads PostgreSQL (2026-10-06)

The record no longer has to ask ServiceNow: a background synchronisation keeps the six
related tables and the files' metadata in PostgreSQL (the ten form fields were already in
the mirror), and the whole record is served from there, with no ServiceNow request for
opening a record, filtering the board or loading records in the background. A nightly
comparison at 03:00 Israel time finds rows ServiceNow deleted. Design and rollout: Phase 18
notes §11 and `docs/operations/ACTIVITY_RECORD_SYNC.md`.

**Amended later the same day: the files' bytes are in PostgreSQL too, and there is no live
mode.** Metadata alone was not enough: opening a file still asked ServiceNow, twice. The
synchronisation now stores each file's bytes (migration `0034`, 25 MiB per file, the current
version only), and opening, previewing or downloading a file reads PostgreSQL. ServiceNow is
read only by the scheduled synchronisation (start-up and every ten minutes), the nightly
comparison, and explicit manual commands; the client refuses to make a request while a user's
request is being served. `ACTIVITY_RECORD_SOURCE` has one value, `db`: `live` and `shadow` are
refused at start-up.

## 11. Open points for the owner

1. **The assistant's words.** The dashboards now call Problems "תקלות" and Incidents
   "טיקטים". The assistant's own vocabulary (`app/services/assistant/domain.py`) was
   not changed: it still reads "תקלות" as incidents and "בעיות" as problems, so the
   same Hebrew word means different things on a page and in a chat answer.
2. **Phase 19 needs its reviewer again** (Phase 19 notes §10-§11): the pair states and
   the read contract changed after the review began, and the history now has two finer
   buckets.
3. **`PROJECT_SPEC.md` §27.5.5** still lists four DCI pair states; `AT_RISK` and
   `down_lines` are not in it. Deliberately untouched.
4. **Migration `0031`** is new and is applied by the start script's `alembic upgrade
   head`. Its downgrade drops `activity_approval_events`, whose rows exist nowhere
   else.
5. **Teams with zero delay** are hidden from the פעילויות timing charts along with
   teams that have no data at all, because a bar of zero width is a team with
   nothing to draw. The tables still list them.
6. **No approver identity** is recorded with an approval: the application has no
   sign-in.
7. `scripts/generate_data_dictionary.py` is out of step with the hand-maintained
   `docs/DATA_DICTIONARY.md` (it still describes a fingerprint identity for
   WhatsApp messages), so the dictionary was edited by hand for the one new table and
   not regenerated.
8. **File columns are verified against test doubles only.** The connected development
   instance has no file-attachment column on the Change form, no attachment of a
   Change, and none of the six related tables, so how "תחקירים קודמים" and its twin are
   stored there could not be observed. The code accepts both ways ServiceNow is known
   to link such a file - the column holds the attachment's identity, or the file is
   filed under `ZZ_YYchange_request` with the column's name - and anything it cannot
   place appears under "קבצים מצורפים" rather than being dropped. **Check one real
   Change on the company instance first:** that each file column lists its file under
   its own label.
9. **The development mirror holds Changes the instance no longer has** (19 of the first
   20 September activities on the board are not in ServiceNow now). Their record opens
   from the mirror's copy with a line saying ServiceNow does not have the record; it
   is not an error of the page.
10. **The assistant keeps "סוג" as a spoken alias** for the nature, because the owner's
    earlier questions used it, even though the product's own screens now say "מהות".
    Say if the alias should go.
11. **Similar activities compare the service by its text**, trimmed, because the mirror
    keeps the service as a display name; two services that differ only in spelling are
    different services. A record whose activity has no service answers "לא ניתן לבדוק",
    not "לא".
12. **The check is only as good as the classification.** Activities nobody classified
    carry the default nature (תחזוקה), so they match each other; the record says
    "ברירת מחדל" beside such a nature so the answer is not read as the model's.
13. **The copy is unverified against the company instance.** The development instance has
    none of the company's six tables, so what was proven is the mechanism, against a double
    and against the demo. Before relying on the copy on the company instance, run
    `--compare N --content` there (the related tables, and every file's size and SHA-256
    against the source).
14. **The copy widens who sees the six tables - and the files.** ServiceNow's per-user ACLs
    do not follow the copy: whoever can open the page sees what the integration account could
    read, and can download the stored files. Confirm that is acceptable for the participants,
    risk and rollback tables and for every attachment the account can see.
15. **A deletion shows up at the next completed nightly comparison**, not within ten
    minutes; the record says when it last completed. If it looks like a read problem (an
    activity's only files vanishing, a large share at once) it waits a further six hours for
    confirmation - about thirty hours after the deletion in the worst case - and its bytes are
    deleted when it is confirmed.
16. **Storing the files makes the database larger** - up to 25 MiB per file, 5 GiB for 200 of
    them in the worst case, in every backup - and **the design assumes that replacing a file's
    content changes its `sys_attachment.sys_updated_on`** (or creates a new attachment). That
    could not be tested without writing to the source; check it once on the company instance.
