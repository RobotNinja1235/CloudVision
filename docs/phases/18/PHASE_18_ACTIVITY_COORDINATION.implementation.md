# Phase 18 — Activity Coordination

## Implementation specification and visual contract

**Project:** CloudVision  
**Revision:** 1.0 — 2026-09-29  
**Companion:** `PHASE_18_ACTIVITY_COORDINATION.prompt.md`  
**Target folder:** `docs/phases/18/`  
**Product language:** Hebrew, with English operational names and isolated LTR values  
**Status:** Implementation-ready product specification; repository paths and source-field mappings require discovery in the actual project.

> Build the activity-coordination page from the five supplied reference images. The images define the visual target. This document defines the working behavior, data correctness, integration constraints, and acceptance evidence. A static imitation or a generic calendar does not satisfy Phase 18.

---

## 0. How to use this document

Read this entire document, its companion prompt, and all five images before changing application code. Inspect the real repository and adapt the implementation to its existing architecture. Do not treat illustrative component names, API paths, or type definitions in this document as proof that those artifacts already exist.

The documents were prepared from the user's requirements and the five attached images. The actual repository, current `PROJECT_SPEC.md`, current `PHASES.md`, deployed ServiceNow dictionary, and existing Phase 18 code were not supplied for this authoring run. Consequently:

- Visual requirements and interaction decisions below are the Phase 18 contract.
- Existing database tables, API routes, field mappings, test commands, and authentication mechanisms must be discovered rather than invented.
- Proposed contracts can be adapted to existing conventions without changing their meaning.
- Sample records, people, phone numbers, activity counts, and September 2026 dates in the images are demonstration content.
- Live integration completion requires evidence from the actual authorized source.

### 0.1 Authority and conflict resolution

Apply this order:

1. The user's latest explicit product requirements.
2. This document's explicit decisions resolving image inconsistencies.
3. The five images, each within its assigned visual responsibility.
4. Existing repository contracts and conventions where compatible with the above.
5. Earlier brainstorming, older images, and illustrative implementation suggestions.

Security, authorization, truthful timestamps, and source-data integrity remain mandatory throughout. If a repository limitation makes a requirement impossible, report the concrete limitation and complete independent work; do not silently replace the requirement.

The latest user instructions supersede earlier equal-width weekend columns, side drawers, status-colored activities, and meeting-approval concepts. The final design uses narrower Friday/Saturday columns, team colors, a centered record modal, and read-only ServiceNow integration.

### 0.2 Scope of this documentation iteration

The requested artifacts are exactly:

- `PHASE_18_ACTIVITY_COORDINATION.implementation.md`
- `PHASE_18_ACTIVITY_COORDINATION.prompt.md`

Keep the existing `PROJECT_SPEC.md` and `PHASES.md` unchanged during this iteration and during execution of this prompt unless the user subsequently authorizes their update. The user plans a separate pass to add the agreed Phase 18, 19, and 20 information to those files while preserving existing material.

Do not implement, redesign, or rewrite Phase 19 or Phase 20 as part of Phase 18. Phase 18 must not depend on their completion. Preserve shared navigation and contracts that those phases may use.

### 0.3 Decisions made to close unspecified behavior

The user established the main interaction and visual requirements. The following precise defaults are design decisions made in this specification to make implementation deterministic; they are not claims that the user previously specified these exact details.

| Open detail | Decision in this specification |
| --- | --- |
| Exact amount of weekend compression | Friday and Saturday each use 0.5 of a weekday's width |
| Clicking the only selected preset again | Keep that preset selected |
| Clicking an interior selected week | Reset to that clicked week as a singleton |
| Clicking a selected interval boundary | Remove that boundary while retaining a contiguous interval |
| Entering calendar mode from presets | Anchor to the first currently visible local date |
| Active meeting at a week rollover | Preserve the captured range until the user applies the refresh notice |
| Inconsistent button order in references | One stable RTL reading order across all screens |
| Inaccurate daily time geometry in the image | Preserve styling and use a truthful vertical time grid with concurrent columns |

These defaults can be revised by an explicit later user instruction. Until then, implement and test them consistently rather than making a different choice in each component.

### 0.4 Navigation through this long specification

- [Reference inventory and visual authority](#2-reference-inventory-and-exact-filenames)
- [Selection state and toolbar](#4-page-structure-and-time-selection-state)
- [Time and interval correctness](#6-time-and-interval-correctness)
- [Weekly and multiweek rendering](#8-weekly-and-multiweek-rendering)
- [Daily view](#9-daily-view)
- [Monthly view](#10-monthly-view)
- [Record modal](#11-record-modal-and-complete-parent-details)
- [Six related tables](#12-six-required-servicenow-related-tables)
- [Backend contracts](#13-backend-integration-and-read-contracts)
- [Verification matrix](#20-verification-matrix)
- [Visual acceptance](#21-visual-acceptance-procedure)
- [Definition of Done](#24-definition-of-done)

---

## 1. Product purpose

CloudVision needs a page used regularly in activity-coordination meetings with the CEO and operational teams. The meeting normally covers next week and may extend through the following two or three weeks. Participants need to see which teams are active, which activities run concurrently, which extend over multiple dates, and the complete source record behind any activity.

The first screen should answer these questions quickly:

1. Which time window are we reviewing?
2. Which teams have activities in that window?
3. When does each activity start and end?
4. Which activities overlap, including activities belonging to the same team?
5. What is the relevant operational detail in ServiceNow?

### 1.1 Required outcomes

- A wide desktop workspace with the existing CloudVision navigation across the top.
- A single compact page toolbar with relative-week presets on the physical left, the date/range centered, and day/week/month choices on the physical right.
- Team-row timelines for one or several complete weeks.
- A daily time grid with correctly placed simultaneous activities.
- A monthly calendar overview with correct Hebrew RTL date progression.
- At least ten activities in a day without an arbitrary ten-item cap.
- Several concurrent activities for one team, each independently visible and clickable.
- Multi-day activities, including intervals crossing Friday, Saturday, and week boundaries.
- A large centered modal with the parent Change Request and all six required related-table sections.
- A verified external link to the original ServiceNow Change Request.
- Read-only behavior toward ServiceNow.

### 1.2 Explicit exclusions

Do not add these features without a new request:

- Creating, editing, rescheduling, dragging, resizing, approving, rejecting, or deleting changes.
- A separate meeting mode or decision workflow.
- New KPI cards, summary dashboards, charts, or a second page-level filter row.
- Team, service, owner, environment, status, or risk filters in the page toolbar.
- A left navigation sidebar or a details drawer.
- Automatic conflict severity inferred merely from overlapping times.
- Browser-to-ServiceNow credential handling.
- An iframe containing the ServiceNow form.
- A new hosted website or replacement CloudVision application.
- Broad dependency upgrades, framework replacement, or unrelated refactoring.

The application's existing global header may retain its existing search, notification, and profile controls. Those controls are distinct from the page's time-selection toolbar.

---

## 2. Reference inventory and exact filenames

The user has already placed these files in the Windows project:

```text
C:\VSCode Projects\CloudVision\docs\phases\18\all_month.png
C:\VSCode Projects\CloudVision\docs\phases\18\nextWeek_next2Weeks_next3Weeks.png
C:\VSCode Projects\CloudVision\docs\phases\18\open_record.png
C:\VSCode Projects\CloudVision\docs\phases\18\only_next_week.png
C:\VSCode Projects\CloudVision\docs\phases\18\all_day.png
```

Use repository-relative paths for implementation notes and tests. Do not reference the temporary upload names containing `(1)` or `(2)`. Do not overwrite or regenerate the originals.

| ID | Repository-relative image | Inspected dimensions | Required state | Visual responsibility |
| --- | --- | --- | --- | --- |
| REF-01 | `docs/phases/18/only_next_week.png` | 1942 × 809 | Presets active; only next week selected | Main shell, full-width weekly board, team gutter, compact pastel bars, stacked Database activities |
| REF-02 | `docs/phases/18/nextWeek_next2Weeks_next3Weeks.png` | 2048 × 682 | Presets active; next week, +2, +3 selected | Three consecutive weeks in one continuous horizontal board, grouped week headers, compact density |
| REF-03 | `docs/phases/18/all_day.png` | 1944 × 809 | Calendar mode; day selected | Daily grid, left time labels, same card treatment, dense simultaneous activity presentation |
| REF-04 | `docs/phases/18/all_month.png` | 1944 × 809 | Calendar mode; month selected | Month grid, Hebrew weekday headers, compact colored activities in date cells |
| REF-05 | `docs/phases/18/open_record.png` | 1344 × 752 | One activity modal open | Modal size, overlay, title/status, field blocks, six related tables, source-record link |

### 2.1 Chain of custody for visual comparison

The following SHA-256 values identify the copies inspected while preparing this specification. A different hash can simply mean the user has updated an image; inspect the current file and document the difference rather than rejecting it automatically.

| Canonical filename | SHA-256 of inspected copy |
| --- | --- |
| `only_next_week.png` | `66be22466af0d956e1927f1b0d7ee6c2f37c4c514d74c40684e22a97c32515f3` |
| `nextWeek_next2Weeks_next3Weeks.png` | `1aec1bb1a087b2e926be357115e51533bbe8ca7bc66411f57b3590e4c100fee9` |
| `all_day.png` | `d3ef8b59cea93e697f9341eeaa9679f4fa3cf9e236073339f0fa6ce5a96a24f0` |
| `all_month.png` | `479f237f0cae05869c9674c715b6f5e812fde9d26ac3db84f61e858a2a0408bf` |
| `open_record.png` | `6832f3c8d3ad9317d8bf4754e600aef41e68bbea502efeb478e3cc60d1f22dbe` |

### 2.2 What each reference means

#### REF-01 — Only next week

Preserve the dark navy CloudVision header, blue active navigation underline, pale page background, restrained grid borders, and compact upper toolbar. The team-label gutter is on the physical left of the board. The chronological date axis runs from the earliest date on the physical right to the latest on the physical left. These two choices intentionally coexist.

Each team occupies a horizontal band. Activity rectangles have a pale team-colored fill, a stronger colored accent at the physical left edge, dark readable text, and modest corner rounding. Titles and times occupy two compact lines when space permits. The Databases band demonstrates two independent green activities stacked vertically.

Only `שבוע הבא` is active. The right day/week/month group has no selected item. There are exactly seven actual dates and seven weekday headers.

#### REF-02 — Next week through week +3

Preserve the same shell and row styling as REF-01. Do not create a different visual theme for a longer range. Show a single shared team gutter and a continuous 21-date board. The earliest week is the rightmost block; the latest week is the leftmost block.

The week header must span the sum of its seven date columns. Each header names the relative week and its correct date range. All three requested preset buttons are blue. Current week is inactive. All calendar-mode buttons are inactive.

The reference demonstrates density, not permission to misplace activity dates. A card's painted dates must match the normalized interval even if that differs from the illustrative image.

#### REF-03 — Day

Preserve the light grid, left time gutter, centered Hebrew date, top navigation, and team-colored activity treatment. Day is the only selected calendar-mode item. All week presets are inactive.

The image contains several cards whose vertical positions conflict with their printed times. The implemented daily grid must use its vertical axis truthfully: start and end determine top and height; overlapping activities occupy separate horizontal lanes. This is an explicit correction to the mockup, not an invitation to redesign the page.

#### REF-04 — Month

Preserve the full-width month matrix and compact two-line cards. Month is the sole active mode. The day order is Sunday through Saturday when reading from right to left. Dates must form a real calendar for the displayed month.

Apply the final narrower-weekend requirement here as well, even though the supplied month image uses nearly equal columns. Multi-day events must remain identifiable across cells and week-row breaks.

#### REF-05 — Record modal

Use this image for the centered white dialog and its contents. It is not the authority for the background header theme, its older calendar layout, or its inconsistent selected controls. Behind the modal, retain whichever final Phase 18 view the user actually opened it from.

The reference's information density is intentional: a compact summary, narrative sections, four full-width related tables, and a final row containing total rollback and risk management. This remains a real accessible modal, with a readable scrollable body when content exceeds the viewport.

### 2.3 Authorized corrections to generated-image mistakes

| Image issue | Required implementation decision |
| --- | --- |
| September 7, 2026 appears under Sunday in weekly images | Generate real weekdays; September 7, 2026 is Monday |
| Duplicate or missing weekday/date columns | Exactly one column per actual date; no duplicate Thursday/Friday or omitted dates |
| Day image repeats the +3 preset and omits +2 | Render the four canonical labels exactly once |
| Different physical button order between images | Use one stable order across all views, defined in §4 |
| Bars do not align with their printed dates/times | Compute geometry from normalized data; preserve visual styling |
| Day cards float at unrelated hours | Use the true vertical time-axis layout specified in §9 |
| Month dates are not a valid calendar | Compute the complete month grid from real dates |
| Month weekends appear equal width | Use the final Friday/Saturday width ratio specified in §5 |
| Modal background uses an older light shell | Keep the final dark application shell under the overlay |
| Example people, values, typos, and technical fields | Use real authorized data and verified field mappings; examples remain fixtures only |
| Modal shows selection inconsistencies in its background | Preserve the actual mutually exclusive selection state |

Any other visible departure needs a specific explanation in the final visual review. A blanket statement that the images are only inspiration is unacceptable.

---

## 3. Repository reconnaissance and integration gate

Before choosing files to change, inspect:

1. Applicable repository instructions and working-tree status.
2. Root `PROJECT_SPEC.md` and `PHASES.md`, read-only for context.
3. Existing Phase 18 files, routes, tests, and current screenshots.
4. The main CloudVision shell, navigation, page container, and styling tokens.
5. The frontend's actual package manifest, lockfile, routing, server-state library, and test setup.
6. The backend's actual routes, models, schemas, migrations, authentication, and source adapters.
7. Existing Change Request identity, schedule fields, team mapping, and ingestion behavior.
8. Existing modal/dialog and table components, including RTL and accessibility support.
9. ServiceNow configuration and read-only integration capabilities without exposing credentials.
10. Existing scope, organization, workspace, tenant, and permission boundaries.

The known project context includes a FastAPI/SQLAlchemy/Alembic backend and a React frontend, but the checked-out repository is authoritative. Do not pin or upgrade packages based on remembered versions.

### 3.1 Required discovery output

Produce a concise implementation note or existing-project-equivalent record containing:

| Subject | Evidence to capture |
| --- | --- |
| Existing route | Actual route and page component |
| Shell | Component responsible for global header and page width |
| Source adapter | Existing backend read/sync interface |
| Identity | Source instance + table + source ID; local record identity |
| Schedule | Verified planned-start/planned-end fields and source time semantics |
| Teams | Verified canonical identity and display-name mapping |
| Parent details | Field groups available to the current user |
| Six related tables | Parent relationship, field list, sort, access, pagination |
| Authorization | Where record and table scope is enforced |
| Tests | Exact commands supported by the repository |
| Gaps | Missing evidence or access and the narrow behavior affected |

Do not invent a second integration stack if one already exists. Extend the existing domain boundary where possible. Keep independent design/layout work moving when a source-specific mapping remains unresolved.

### 3.2 Safe changes

- Preserve unrelated working-tree changes.
- Do not reset, clean, force-push, or overwrite user work.
- Add migrations only when the inspected persistence model requires them.
- Do not modify already-applied migrations.
- Do not duplicate canonical source records or create a parallel person/team universe.
- Prefer additive schemas, routes, and components that preserve existing consumers.
- Follow existing commit conventions; never fabricate validation results.
- Publishing, deployment, and unrelated external actions are outside this implementation request.

---

## 4. Page structure and time-selection state

### 4.1 Physical layout contract

The page has three visual layers:

1. Existing full-width CloudVision application header.
2. One compact time-control row.
3. The active calendar/timeline filling the remaining content width.

The toolbar uses three physical zones:

| Physical zone | Contents |
| --- | --- |
| Left | Four relative-week preset buttons |
| Center | Active date or date range; compact range subtitle where present in the reference |
| Right | Day/week/month single-selection group |

At desktop reference widths, the centered title must be centered in the page content area rather than merely centered in the leftover space between unequal controls. Use explicit layout regions; do not rely on `justify-between` alone.

Canonical physical order, left to right:

```text
Left preset group:   שבוע +3 | שבוע +2 | שבוע הבא | השבוע הנוכחי
Right mode group:    חודש | שבוע | יום
```

The natural reading order inside each Hebrew group is right to left. Keep this same physical order in every view. Exact labels are:

- `השבוע הנוכחי`
- `שבוע הבא`
- `שבוע +2`
- `שבוע +3`
- `יום`
- `שבוע`
- `חודש`

Do not render duplicated labels, synonyms such as `WEEK`, or an additional preset called `השבוע הבא` if it conflicts with this canonical list.

### 4.2 State model

Use a discriminated state so contradictory selections cannot exist:

```ts
type WeekOffset = 0 | 1 | 2 | 3;
type CalendarView = 'day' | 'week' | 'month';
type TimeSelection =
  | {
      kind: 'presets';
      fromWeek: WeekOffset;
      toWeek: WeekOffset;
      anchorToday: string; // business-zone local date, YYYY-MM-DD
    }
  | {
      kind: 'calendar';
      view: CalendarView;
      anchorDate: string; // business-zone local date, YYYY-MM-DD
    };
```

This is an illustrative type contract. Equivalent names are acceptable. Keep selected activity ID, modal state, data freshness, and display preferences separate from the time-selection discriminant.

**Initial state:** next week only, equivalent to preset interval `[1, 1]`, unless a valid deep link restores another state.

### 4.3 Contiguous preset-selection algorithm

Represent the selection as an inclusive integer interval `[a, b]`, where `0 ≤ a ≤ b ≤ 3`. This representation prevents gaps by construction.

On clicking preset `k`:

1. If calendar mode is active, switch to presets `[k, k]`.
2. If `k = a - 1`, extend the interval to `[k, b]`.
3. If `k = b + 1`, extend the interval to `[a, k]`.
4. If `k < a - 1` or `k > b + 1`, replace the selection with `[k, k]`.
5. If `a = b = k`, keep that singleton selected; do not create an empty board.
6. If `k = a < b`, remove the lower boundary: `[a + 1, b]`.
7. If `k = b > a`, remove the upper boundary: `[a, b - 1]`.
8. If `a < k < b`, replace the selection with `[k, k]`.

Rules 5–8 settle deselection behavior not fully specified in the earlier discussion. They are deliberate product decisions: never show disconnected weeks and never enter an undefined empty state. Provide concise accessible help for the contiguous-selection behavior without adding a permanent instructional block above the calendar.

| Before | Click | After | Reason |
| --- | --- | --- | --- |
| `[1]` | `2` | `[1,2]` | Adjacent extension |
| `[1,2]` | `3` | `[1,2,3]` | Adjacent extension |
| `[2,3]` | `1` | `[1,2,3]` | Adjacent extension backwards |
| `[2,3]` | `0` | `[0]` | Gap causes replacement |
| `[0,1]` | `3` | `[3]` | User's explicit reset example |
| `[0]` | `2` | `[2]` | A missing week is never inserted implicitly |
| `[1,2,3]` | `1` | `[2,3]` | Remove boundary |
| `[1,2,3]` | `3` | `[1,2]` | Remove boundary |
| `[1,2,3]` | `2` | `[2]` | Interior click produces a singleton |
| `[1]` | `1` | `[1]` | Single selection remains valid |
| `[0,1,2]` | `3` | `[0,1,2,3]` | Four consecutive weeks are valid |
| Calendar month | `2` | `[2]` | Switch families and select one preset |

Never silently fill an unselected gap. Clicking +3 after current+next must not select all four weeks.

### 4.4 Calendar mode

The day/week/month group permits exactly one selected item when calendar mode is active. Clicking any mode clears all preset highlights atomically. Clicking a preset clears all calendar-mode highlights atomically.

On entering calendar mode from presets, anchor to the first local date of the visible preset range. This preserves the period the meeting is currently reviewing. When switching among day, week, and month, retain the existing calendar anchor date. The week containing that date begins on Sunday.

Clicking the already-selected calendar mode is a no-op. Do not reset the date or refetch unnecessarily.

### 4.5 Date navigation

Small previous/next controls may flank the centered title in calendar mode, as shown in the day/month references. In RTL, the physical right arrow moves to the earlier period; the physical left arrow moves to the later period. Accessible names must say previous/next date, week, or month explicitly.

- Day: move by one local calendar day.
- Week: move by seven local dates, aligned to Sunday.
- Month: move by one calendar month with deterministic day clamping.
- Presets: no hidden date-navigation offset; presets remain relative to the business-zone current date.

The browser's Back/Forward navigation should restore the relevant range and selected-record state if the application already supports URL state. Do not create duplicate history entries for no-op interactions.

### 4.6 URL and restore rules

Use existing route conventions. An illustrative state representation is:

```text
?time=presets&fromWeek=1&toWeek=3
?time=calendar&view=day&date=2026-10-06
?time=calendar&view=month&date=2026-10-01&activity=<local-record-id>
```

Validate dates, bounds, modes, record IDs, and scope. On an invalid or contradictory URL, normalize to the documented default and show a concise explanation only when useful. Treat untrusted query values as input, never as a source query expression.

Do not serialize credentials, unrestricted ServiceNow queries, or private detail data into the URL. A direct link to a modal still requires backend authorization.

---

## 5. Visual tokens, density, and RTL geometry

### 5.1 Starting measurements

These values are implementation starting points derived from the references, not measurements of an existing application stylesheet. Refine by screenshot comparison against the actual reference files.

| Token | Starting target |
| --- | --- |
| App header | Approximately 50–56 px tall at desktop reference size |
| Page background | Very pale blue/gray, approximately `#F5F9FD` |
| Header background | Dark navy, approximately `#08283C` |
| Primary text | Deep navy, approximately `#101B53` |
| Active controls | Saturated blue, approximately `#087CFF`, white text |
| Grid borders | Pale blue-gray, approximately `#DCE7F2`, 1 px |
| Content side margin | Approximately 20–30 px at 1944 px width |
| Toolbar | Approximately 68–80 px including vertical spacing |
| Preset/mode controls | Approximately 36–40 px tall, restrained 4–6 px radius |
| Team gutter | Approximately 145–165 px at reference widths |
| Week/date headers | Approximately 42–58 px per header tier |
| Activity cards | Approximately 34–42 px in normal weekly density |
| Dense activity cards | Approximately 30–34 px; desktop text normally at least 12 px |
| Card accent | Approximately 4–6 px at the physical left edge |
| Card padding | Approximately 8–12 px horizontally, 3–5 px vertically |
| Card radius | Approximately 3–5 px, not pill-shaped |
| Card vertical gap | Approximately 4–6 px |
| Modal overlay | Muted dark translucent layer comparable to REF-05 |

Use the existing project font if it matches the references. Do not add a remote font solely for a mockup match. Keep Hebrew and Latin text legible at desktop density.

### 5.2 Team palette

Color identifies the team, not status or risk. Two Database activities must have exactly the same team palette, including simultaneous MongoDB and PostgreSQL upgrades.

| Demonstration team | Color family from the references |
| --- | --- |
| Cloud Platform | Blue |
| Databases | Green / mint |
| Network | Pink / coral |
| Security | Amber / pale yellow |
| Infrastructure | Purple / lavender |
| Applications | Cyan / light blue |
| DR & Backup | Teal / green |
| Maintenance | Rose |
| Projects | Violet |
| Other | Blue or neutral fallback according to the verified team registry |

These are example teams, not a mandate to create ten production teams. Use actual authorized team identities and the existing ordering if one exists. The reference fixture should include this representative set to validate appearance.

Store or derive palette assignment from stable team identity. Do not assign colors by current array position, activity index, random choice, or activity status. New data and sorting changes must not recolor an existing team. Unknown team identity receives a stable neutral palette and a truthful display label.

Status and risk may appear as distinct badges inside the modal. They must not overwrite the calendar's team color. Selected cards can use a visible outline without changing team identity.

### 5.3 Date-column weights

For weekly, multiweek, and monthly views:

```text
Sunday–Thursday: weight 1.0 each
Friday:          weight 0.5
Saturday:        weight 0.5
```

A complete week therefore has six width units. Friday and Saturday remain present, labeled, selectable where applicable, and capable of displaying activity continuation. Never hide weekend dates, shorten their actual duration, or skip their data.

All weekly geometry must use one shared source of column boundaries. Date headers, week-group headers, grid lines, card spans, hit testing, and continuation markers must align to those same boundaries.

For a date `i` in chronological order, let `w[i]` be its weight, `W` the date-grid width excluding the team gutter, and `P[i]` the sum of weights strictly before it:

```text
right_edge(i) = W - W * P[i] / sum(w)
left_edge(i)  = W - W * (P[i] + w[i]) / sum(w)
```

Keep data in chronological order. Convert to RTL physical geometry once at the rendering boundary. Do not reverse the source data, reverse the DOM again, and also apply a transform.

### 5.4 Directionality boundaries

- Hebrew labels, prose, and weekday progression are RTL.
- Team labels may remain LTR when the real team name is English, matching the left gutter in the references.
- Change numbers, times, ISO dates, table/field identifiers, English activity names, and URLs use isolated LTR spans.
- Mixed titles use direction-aware isolation such as `bdi` or the project's equivalent.
- Do not reverse digits or punctuation to make a screenshot look correct.
- Do not apply blanket `direction: rtl` to mathematical coordinates.
- Keep the daily time gutter on the physical left, as in REF-03.
- Month week rows progress right to left; rows themselves progress top to bottom.

### 5.5 Empty space and content width

The board must use nearly all available page width. Do not reserve space for a hidden drawer, a second sidebar, or a permanently empty detail column. Team rows should size from their actual lane counts, with consistent compact padding.

Do not create a large blank gap above or below an activity band merely to align all rows to the tallest team. A team with one lane can be shorter than a team with three lanes. A modest empty background below a short board is acceptable; a manufactured empty band inside it is not.

Preserve day/week grid structure when there are no activities. Empty weekends remain intentional dates, not defects to remove.

---

## 6. Time and interval correctness

### 6.1 Business timezone

Use the configured CloudVision business timezone. In the absence of an existing explicit setting, this specification uses `Asia/Jerusalem` as the product default. Do not infer the business timezone from the browser or from the server operating system.

Store and exchange instants using the project's canonical UTC representation. Compute day/week/month boundaries using the named business timezone. A local calendar date is not a UTC midnight timestamp.

Treat parsed source timestamps and source display values separately. ServiceNow display dates can depend on source-user settings; the exact source raw format and timezone handling must be verified in the existing adapter before normalization.

### 6.2 Week boundaries and relative offsets

The business week begins Sunday at local 00:00 and ends at the next Sunday local 00:00, exclusive. Offset 0 is the week containing business-zone today; offsets 1, 2, 3 are the following weeks.

For preset interval `[a,b]`:

```text
start_date = current_week_sunday + a calendar weeks
end_date_exclusive = current_week_sunday + (b + 1) calendar weeks
visible_date_count = 7 * (b - a + 1)
```

Display the final included local date in the title, while API queries use the exclusive end boundary.

Example with business-zone today fixed to September 29, 2026:

| Selection | First included date | Last included date | Exclusive end |
| --- | --- | --- | --- |
| Current week | 2026-09-27 | 2026-10-03 | 2026-10-04 |
| Next week | 2026-10-04 | 2026-10-10 | 2026-10-11 |
| Week +2 | 2026-10-11 | 2026-10-17 | 2026-10-18 |
| Week +3 | 2026-10-18 | 2026-10-24 | 2026-10-25 |
| Next through +3 | 2026-10-04 | 2026-10-24 | 2026-10-25 |

These are test examples, not production constants. Production presets must follow the actual business-zone date.

### 6.3 Half-open intervals

Normalize scheduled activities as `[start, end)`. An activity intersects a requested interval `[rangeStart, rangeEnd)` exactly when:

```text
start < rangeEnd && end > rangeStart
```

Activities starting before the visible range or ending after it must still appear if they overlap it. Clip only their visual segment, not their stored timestamps.

An activity ending at local midnight does not occupy the following date. Two activities meeting at exactly the same instant are not semantically overlapping. They may still require separate display lanes when their card footprints would collide.

### 6.4 Planned versus actual schedule

The page coordinates planned work. Use the verified planned-start/planned-end pair already established by CloudVision or the relevant source integration. Do not silently mix a planned start with an actual end, substitute `sys_created_on`, or select the first plausible custom date field.

Actual start/end can be shown separately in the modal when available. The calendar's schedule source must be consistent and documented. If the repository already defines an authoritative precedence rule, reuse it and test it.

### 6.5 Missing and invalid schedules

| Source condition | Required treatment |
| --- | --- |
| Valid start and end, end later than start | Render normally |
| End exactly equals start | Treat as a milestone only if the source contract explicitly supports milestones; otherwise mark invalid |
| End earlier than start | Exclude from positioned bars; surface a data-quality state |
| Missing start or missing end | Do not invent an interval; expose through a compact unscheduled/incomplete-data section if such records are within the selected source scope |
| Unparseable timestamp | Retain source identity; report invalid schedule without guessing |
| Activity overlaps range but starts earlier | Render clipped segment with continuation cue |
| Activity ends at range start | Exclude |
| Activity starts at range end | Exclude |

A source-data issue must not crash the complete page. Do not flood the primary toolbar with validation cards; use an unobtrusive board-level notice or existing error pattern with details on demand.

### 6.6 DST and clock changes

Use calendar arithmetic for dates and weeks, not fixed `24h` or `7 × 24h` additions to UTC timestamps. A local day can contain 23 or 25 elapsed hours.

The daily time axis must support missing/repeated local hours. Use a monotonic instant-based coordinate within the day's actual boundaries and format ticks in the business timezone. When an hour repeats, distinguish its occurrences with an offset or equivalent accessible label. Do not render two different instants at the same geometry accidentally.

Include fixtures for the configured timezone's actual DST transitions. With `Asia/Jerusalem` timezone data used for this specification, March 27, 2026 is a 23-hour local day and October 25, 2026 is a 25-hour local day. Derive transitions from the runtime timezone database in tests rather than implementing hardcoded seasonal rules.

### 6.7 Midnight rollover during a meeting

Do not silently move an open meeting to a new week while a user is reading a record. Capture the preset anchor date on entering the page or restoring preset state. At business-zone date rollover, detect the change and offer a small refresh notice when the effective preset range would change. Applying it recomputes the range atomically.

This preserves relative-week meaning without unexpectedly replacing the board during a meeting. A new page load uses the new business-zone date immediately.

---

## 7. Activity representation and canonical identity

Use one normalized read model shared by week, multiweek, day, month, and modal selection. Do not maintain separate inconsistent demo arrays in each component.

An illustrative summary contract:

```ts
type ActivitySummary = {
  id: string;                    // existing CloudVision record identity
  source: {
    instanceKey: string;
    table: 'change_request';
    sysId: string;
    number: string | null;
  };
  title: string;
  team: { id: string | null; label: string; paletteKey: string };
  plannedStart: string | null;    // ISO instant, explicit UTC/offset
  plannedEnd: string | null;
  scheduleState: 'valid' | 'missing' | 'invalid' | 'milestone';
  status: { value: string | null; label: string | null };
  service: { id: string | null; label: string | null };
  environment: { value: string | null; label: string | null };
  updatedAt: string | null;
};
```

Adapt this shape to existing schemas. Do not create these fields in ServiceNow. Keep raw identity and user-facing display values distinguishable.

### 7.1 Identity requirements

- Canonical source identity includes source instance and table where the existing model requires them.
- Do not key records solely by title, date, display number, or array index.
- A multi-day event has one logical identity and possibly several rendered segments.
- Segment keys add view/row/date information without changing the logical activity ID.
- Every segment opens the same authorized record.
- A renamed team or activity must not become a different identity.
- Duplicate ingestion or overlapping API pages must not duplicate cards.

### 7.2 Team ownership

Verify whether the project's team model derives from an assignment group, service ownership, a mapped custom field, or another existing canonical relationship. Do not infer team ownership by searching a title for words such as MongoDB or Network.

Where multiple ownership fields exist, record a deterministic precedence rule grounded in the actual project. Represent unassigned/unknown ownership truthfully. Do not place unauthorized or unmapped data into a misleading named team.

### 7.3 Summary payload boundaries

The calendar list needs a compact summary, not all parent narrative fields and six related tables for every activity. Fetch detail on demand. Avoid including phone numbers, long rollback plans, arbitrary raw payloads, or attachment content in the list response.

Keep a stable sort for rendering: team order, clipped visual start date/instant as appropriate, longer visual extent first for equal starts, then canonical activity identity. Preserve an existing domain-specific ordering where required by the repository.

---

## 8. Weekly and multiweek rendering

### 8.1 One renderer for one to four weeks

Use the same team-timeline engine for:

- Preset singleton: one week.
- Any two adjacent presets: two weeks.
- Any three adjacent presets: three weeks.
- All four presets: four weeks.
- Calendar `שבוע`: the week containing the calendar anchor date.

Calendar week and next-week preset can show identical dates while having different selection families. Do not mark both buttons selected just because their dates happen to match.

The reference multiweek screen is one horizontal timeline, not three separate calendars, three repeated team gutters, or vertically stacked week panels. Its major week boundaries must remain readable at full desktop width.

### 8.2 Date-scale semantics

Week and multiweek views are date-based planning boards. Their horizontal columns represent local calendar dates, not a precise hourly axis. Within these views:

- A same-day activity occupies its date column with compact horizontal insets.
- A multi-day activity occupies all dates touched by its half-open interval.
- Printed times communicate the precise start/end; the daily view provides precise hourly geometry.
- A same-day 07:00–19:00 event and a same-day 10:00–16:00 event both occupy that date's column and use separate display lanes.
- Do not imply that a full-width day card necessarily lasts 24 hours.

This deliberate date-scale treatment preserves the broad, readable activity bars in the references, particularly over 21 days. It avoids converting short activities into almost invisible slivers.

The title/time label must remain truthful. Multi-date labels include both boundary dates. The modal always shows complete timestamps regardless of the current view.

### 8.3 Segment geometry

For each activity:

1. Validate and normalize its source interval.
2. Compute overlap with the visible instant range.
3. Determine the included local dates touched by the overlap.
4. Convert those dates to the shared column boundary map.
5. Calculate one horizontal rectangle within the relevant team band.
6. Apply a small consistent inset; do not let it cross unrelated dates.
7. Add continuation cues at clipped range edges.

In a continuous multiweek board, a valid activity can span a week separator without splitting into unrelated records. If the implementation uses several visual segments for technical reasons, their identity, lane placement, and continuation must make the continuity obvious.

For RTL chronology, an interval continuing before the visible range has its continuation at the physical right edge. An interval continuing after the visible range has its continuation at the physical left edge.

### 8.4 Collision-free team lanes

Allocate lanes independently for each team using the **painted date interval**, not merely the true instant interval. Two cards with overlapping visual footprints require separate lanes even if their precise times do not overlap.

A deterministic allocation can:

1. Sort activities by painted start date, descending span length for ties, then stable ID.
2. Maintain the painted end position occupied in each lane.
3. Assign each activity to the first lane whose prior painted extent ends before the new extent begins, accounting for card gaps.
4. Add a lane only when none is available.
5. Derive team-band height from lane count, card height, gap, and compact padding.

If expanded hit targets or minimum-width labels would collide, include those footprints in collision handling. Do not fix collisions by increasing z-index or allowing one card to cover another.

The same data and viewport must produce the same lane allocation after refresh. A changed view range may legitimately alter packing, but should not produce random ordering.

### 8.5 Required Database example

At minimum, the acceptance fixture contains, on the same local date:

| Activity | Team | Start | End | Required color |
| --- | --- | --- | --- | --- |
| MongoDB Upgrade | Databases | 07:00 | 19:00 | Database green |
| PostgreSQL Upgrade | Databases | 10:00 | 16:00 | The same Database green |
| Redis Maintenance | Databases | 11:30 | 14:15 | The same Database green |

All three are visible independently. The overlap is a normal schedule condition, not automatically an error, and does not turn the cards red.

### 8.6 Density and overflow

Ten activities in a day is a required supported case, not a maximum. For the reference desktop sizes and representative fixture, show all ten as individual visible cards without replacing them with `+N more`.

At higher density, increase the relevant team band's height and permit board/page vertical scrolling. Do not shrink all typography until it becomes unreadable, discard activities, stack them directly on top of one another, or leave only an inaccessible canvas rendering.

On 2048 px desktop width, the three-week reference should fit the 21 date columns horizontally using the weighted weekends. Four weeks or smaller screens may require horizontal scrolling to preserve legibility. Keep the team gutter and relevant headers sticky where compatible with existing layout.

Avoid unannounced column clipping. If horizontal scrolling is needed, provide a subtle discoverability cue; do not imply that the visible partial range is the complete selected range.

### 8.7 Card content

Normal weekly cards show:

1. Activity title.
2. Time range for same-day work; date/time boundaries for multi-day work.

Optional supporting values belong in the modal or an accessible tooltip, not extra permanent lines that inflate every row. Use a compact summary only when the available span cannot hold the full title. Every card retains an accessible full name, precise schedule, and route to its complete details.

Do not put the title outside its card over another activity. Do not substitute an empty colored line when the user needs a recognizable activity.

---

## 9. Daily view

### 9.1 Time-axis contract

The day view has a vertical time axis at the physical left. Time increases downward. It covers the complete selected business-zone day, including overnight activity; it must not permanently exclude events before 06:00 or after 22:00.

Use the full available height at reference size. A sensible desktop scale is approximately 24–40 px per elapsed hour, adjusted to the viewport and accessibility constraints. Permit vertical scrolling when required. Initial scroll positioning may prioritize the occupied interval only if all other hours remain reachable and the behavior is predictable.

For a normal 24-hour day:

```text
top = (clipped_start - day_start) / elapsed_day_duration * time_grid_height
height = (clipped_end - clipped_start) / elapsed_day_duration * time_grid_height
```

Use instant durations, not string comparison or a local-hour subtraction that breaks during DST.

### 9.2 Simultaneous activity columns

Build overlap components for all visible activities, not only activities belonging to the same team. Assign non-overlapping horizontal columns within each component using a deterministic interval-partitioning algorithm.

- Events that overlap in time must never cover one another.
- Disjoint time components can reuse the full available width.
- Same-team events keep the same palette even when adjacent.
- Column placement follows one documented RTL convention; do not change it per team.
- No activity gains all the width while hiding a concurrent event behind it.

At the desktop target, ten simultaneous activities must be individually visible. If unusually large concurrency exceeds readable width, allow horizontal scrolling for the timeline while retaining the left time gutter. Do not replace the complete layout with a hidden count.

### 9.3 Short intervals and visible footprints

Preserve the exact start/end geometry through a marker or line when a short interval cannot fit a two-line card. A minimum-height readable card or associated label must not falsely imply a longer interval.

Compute overlap placement against any expanded painted footprint, or reserve a separate non-overlapping label region. Merely setting `min-height` on positioned event blocks is insufficient because it can cause newly overlapping boxes.

Keyboard focus and pointer targets must remain usable even for very short events. Exact timestamps are available through the accessible name and modal.

### 9.4 Multi-day activity in day mode

Clip an interval to the selected day's actual boundaries. Preserve the original start/end timestamps in its label or detail affordance. Mark that it began earlier or continues later where useful.

An event covering an entire selected day appears across the day's duration. Do not assign it a fake local 00:00 start in the source model. Clicking it opens the original multi-day record.

### 9.5 Required corrected example

For a date with MongoDB 07:00–19:00 and PostgreSQL 10:00–16:00:

- MongoDB begins at the 07:00 coordinate and ends at 19:00.
- PostgreSQL begins at 10:00 and ends at 16:00.
- Both are visible side by side during their overlap.
- Both use identical Database green.
- Neither is placed at a decorative unrelated hour to match the erroneous mockup geometry.

This is the primary daily-view correctness check.

---

## 10. Monthly view

### 10.1 Month grid

Generate the month using the calendar anchor and business timezone. The first column in reading order is Sunday at the physical right. Saturday is the physical leftmost column. Use the same 1/0.5 weekday/weekend width policy.

Include leading and trailing dates needed to complete week rows. Use the minimum complete number of rows required by that month: four, five, or six. Do not omit a partial week or duplicate dates. Adjacent-month dates use muted date labels while retaining correct event semantics.

The title names the displayed month and year in Hebrew. Calendar month is selected; all presets are inactive.

### 10.2 Event layout

Month cells use the same team palette and compact two-line activity language as the other views. Maintain a common row height across all seven cells within a week row.

For multi-day activities, render a connected span across the dates in a week row. Split at the row boundary when necessary. Preserve the logical ID, palette, full interval, and clear continuation markers. Do not repeat the complete source activity as unrelated data in every cell.

Allocate span lanes first, then fit same-day cards without collision using a unified week-row layout or equivalent well-defined algorithm. Cross-cell borders must not obscure a continuous bar.

### 10.3 Dense dates

Do not impose a two-card or three-card visible limit copied from the sparse reference fixture. A date containing ten activities must expand its week row sufficiently to display them. The entire month can become vertically scrollable; preserving readable cards is more important than forcing every month into one viewport.

Do not reduce month text to illegible sizes or silently hide events behind `+N more` in the mandatory ten-activity case. At extreme density, use a clearly documented accessible overflow strategy only after the individually visible requirement has been satisfied for the supported reference cases.

### 10.4 Month boundary examples

Verify:

- An activity starting before the first of the month and ending inside it.
- An activity beginning in the month and ending in the following month.
- A Friday-to-Sunday interval crossing a week-row break.
- An interval ending exactly at Sunday 00:00, which occupies no part of Sunday.
- A leap-year February and a month requiring six rows.

Do not use copied date numbers from REF-04 as the source of truth.

---

## 11. Record modal and complete parent details

### 11.1 Modal layout

Clicking any card opens a centered dialog over the existing board. Preserve the underlying range, scroll, selected family, and card selection. Do not navigate away from the coordination page or squeeze the board into a side panel.

At REF-05's 1344 × 752 viewport, the target dialog is approximately 828 px wide, centered horizontally, with about 58 px top space and a compact bottom margin. Use an adaptive maximum width around 1040–1160 px at larger desktops where needed for readability; the exact value should be tuned by the modal reference comparison.

At smaller widths, expand toward the available viewport width with safe margins. The body may scroll. Keep the title/close control reachable and the source-link footer usable. Avoid nested vertical scrolling in every small table unless the actual row count requires it.

The modal contains:

1. Header: activity title, small contextual icon, source status badge, close button.
2. Compact parent-record summary grid.
3. Narrative/plan sections.
4. Six related-table sections in the prescribed order.
5. External source-record link with link/open-external icon.

Use the existing accessible dialog primitive when available and compatible with the visual target.

### 11.2 Parent-field completeness

The user requested all relevant information present in the company's Change Request form, not just the fields visible in the small reference screenshot. Inventory the actual form fields available through the authorized integration and the existing CloudVision mapping.

Create an explicit parent-form field map recording:

| Field-map property | Purpose |
| --- | --- |
| Source field name | Verified ServiceNow column or existing normalized property |
| User-facing label | Verified Hebrew/English form label |
| Type | Text, choice, reference, timestamp, duration, boolean, rich text, etc. |
| Presentation group | Summary, description, planning, execution, rollback, additional details |
| Value/display handling | How raw values and display labels are preserved |
| Availability | Available, empty, restricted, unsupported, or mapping unresolved |
| Ordering | Form-compatible display order |

Do not equate “all form information” with dumping every database column or an unrestricted raw JSON object. Include authorized form-visible information and the six required related lists, using a curated verified field map. Record any unavailable form fields explicitly in integration acceptance.

### 11.3 Summary fields

The initial summary should cover, when present:

- Change Request number.
- Activity short description/title.
- Planned start and planned end.
- Service.
- Environment.
- Assigned owner/responsible person.
- Responsible team or assignment group.
- Source state/coordination state and source display label.
- Risk and impact as separate fields where the source distinguishes them.
- Actual start/end if relevant and available, separately labeled.

Do not assume that `state`, approval, coordination readiness, and execution status are the same field. A green badge in a mockup does not establish a production mapping. Unknown status must not be labeled approved.

### 11.4 Narrative groups

Preserve the compact multi-column layout of the reference where space allows. Include verified fields corresponding to:

- Description and business/operational purpose.
- Implementation plan.
- Validation/testing plan.
- Rollback/backout plan.
- Dependencies or prerequisites.
- Operational notes and other form sections exposed by the approved mapping.

Long text wraps normally. It must not be permanently cut off after two lines. Collapsible sections are acceptable when all content remains accessible and the reference information hierarchy is retained.

Treat text from ServiceNow as untrusted content. Render plain text by default; rich-text fields require the project's existing sanitization policy. Do not execute HTML, embedded scripts, arbitrary URLs, or inline handlers from source values.

### 11.5 Display values and unknowns

For a reference field, show a verified display label, not a raw `sys_id` as the default user-facing value. Keep identifiers available internally for linking and consistent identity.

Distinguish:

- Empty source value: `לא הוזן` or the established empty-value copy.
- Failed retrieval: `לא ניתן לטעון כעת`.
- Known permission denial: `אין הרשאה להצגת המידע`.
- Unverified mapping: an explicit unavailable/mapping state in implementation evidence; do not invent a value.

Do not assume an omitted field is empty. ServiceNow access restrictions or field-selection mistakes can also cause omission.

### 11.6 Link to ServiceNow

Footer text should clearly mean `פתיחת הפעילות ב־ServiceNow` and include the external-link icon. Construct the link server-side or through the existing trusted URL builder using the configured source instance and verified `change_request` source ID.

- Use the correct source instance when more than one exists.
- Do not hardcode a company hostname from an unrelated previous task.
- Reject non-HTTPS or non-allowlisted source origins according to project configuration.
- Do not place credentials or tokens in the URL.
- Use safe new-tab behavior consistent with the project.
- The entire text/icon target is keyboard accessible.
- If the source URL cannot be verified, show an honest unavailable state rather than a fabricated working link.

Attachment sections, if present in the existing form integration, remain read-only and use the project's authorized download path. This phase does not invent an attachment proxy or copy files into a public location merely to fill a modal.

---

## 12. Six required ServiceNow related tables

### 12.1 Exact table identities

These six section identities are required by the user's design:

| Order | Display purpose | Exact source-table identifier | Layout in REF-05 |
| --- | --- | --- | --- |
| 1 | Activity participants / List Activity Promotions | `u_list_activity_promotions` | Full width |
| 2 | Preliminary actions and preparations | `u_preliminary_actions_preparations` | Full width |
| 3 | Change execution steps | `u_perform_change` | Full width |
| 4 | Rollback steps | `u_roll_back` | Full width |
| 5 | Total rollback duration | `u_total_roll_back` | Lower row, narrower section |
| 6 | Risk management | `u_risk_management` | Lower row, wider section |

On wide modal layouts, total rollback and risk management share the final row, approximately one-third/two-thirds. On narrow layouts, stack them in this order. Each section keeps its own loading/error/empty state.

### 12.2 Screenshot-visible columns are discovery candidates

The current reference image shows the following apparent column labels. They are useful for the UI inventory, but an AI-generated image does **not** prove the production dictionary spelling, data type, or relation to the parent Change Request.

| Table | Apparent columns in the image; all require source verification |
| --- | --- |
| `u_list_activity_promotions` | `u_name`, `u_facility`, `u_number_mobile`, `u_role`, `u_seniority`, `u_team` |
| `u_preliminary_actions_preparations` | `u_change_action`, `u_operating_factor`, `u_execution_state`, `u_comments` |
| `u_perform_change` | `u_order`, `u_type`, `u_subject`, `u_action_perform`, `u_operating_factor`, `u_duration`, `u_state` |
| `u_roll_back` | `u_order`, `u_type`, `u_subject`, `u_action_perform`, `u_operating_factor`, `u_duration`, `u_state` |
| `u_total_roll_back` | `u_duration_roll_back` |
| `u_risk_management` | Human-readable labels resembling risk, hardware, reasonability, risk level, response/correction; technical field names are not established by the image |

Project history indicates that `u_user`, a reference to `sys_user`, has replaced a legacy `u_name` field in activity participants. Verify the currently deployed mapping and prefer the verified canonical user reference. Do not reintroduce a deprecated production column simply because the mockup prints `u_name`.

Likewise, do not infer a user-reference join or duplicate mobile-number logic if the existing adapter already supplies the correct authorized display value.

### 12.3 Required source relationship discovery

For **each** table, verify:

1. Whether the table exists in the configured source instance.
2. Whether the integration identity can read the table and required fields.
3. Whether the form section is a direct parent reference, an M2M relationship, or a defined/derived related list.
4. The exact verified parent-link field or supported read path.
5. Whether parent identity is a source `sys_id`, a different key, or an established local relationship.
6. The actual column names, data types, reference displays, and choice labels.
7. The established row order and a stable tie-breaker.
8. Pagination behavior and total/continuation semantics.
9. Whether the source returns rich text, durations, references, or empty objects requiring normalization.
10. How unavailable or restricted data is represented.

Do not assume the parent field is named `change_request`, `u_change_request`, `parent`, or `u_change`. Do not query the whole table and filter in the browser. Do not attempt to recreate a defined related list with a guessed encoded query.

If a relationship cannot be established from the repository, existing API contracts, or authorized source metadata, isolate that section as unresolved, continue the rest, and report the exact missing mapping. Mock data cannot close this integration gap.

### 12.4 Descriptor-driven related-list adapter

Prefer one reusable read adapter configured by verified descriptors rather than six inconsistent fetch implementations. An illustrative descriptor is:

```ts
type RelatedSectionDescriptor = {
  key: string;
  sourceTable: string;             // server-controlled allowlist
  label: string;
  relationship: VerifiedRelationship;
  columns: VerifiedColumn[];
  order: VerifiedSort[];
  supportsPagination: boolean;
};
```

`VerifiedRelationship`, `VerifiedColumn`, and `VerifiedSort` denote repository-specific verified structures, not preexisting types. Do not accept a table name, field list, or source filter from a browser and forward it unrestricted.

### 12.5 Table presentation

- Use real semantic tables for tabular data.
- Keep header text and cell alignment readable in mixed Hebrew/English content.
- Follow source/domain row ordering for execution and rollback steps.
- Preserve zero values, `false`, empty strings, and missing values distinctly where meaningful.
- Do not confuse a duration with a wall-clock date or render an epoch date to represent a duration.
- Long comments wrap or expand; they are not silently discarded.
- Allow horizontal table scrolling when needed rather than crushing every column.
- Retain the compact pale-blue section headers and table borders from REF-05.
- Small collapsible section controls are allowed and keyboard operable.
- In the modal reference fixture, the six sections start expanded with compact representative data.
- Sensitive contact fields are shown only when authorized; never log their content for debugging.

Use verified human-friendly labels as primary column headers. Where the user's reference requires identifying the source table, a small secondary technical name can appear in the section header. Technical identifiers should not overwhelm the business content.

### 12.6 Data states per section

Each section must distinguish at least:

| State | Meaning | User treatment |
| --- | --- | --- |
| Loading | Request is in progress | Compact in-section skeleton |
| Loaded with rows | Retrieval succeeded | Show rows and accurate count when known |
| Loaded empty | Retrieval succeeded and no matching rows exist | `אין רשומות קשורות` |
| Partial | Some pages/fields are still missing | Keep available rows; state that more data is pending/unavailable |
| Forbidden | Verified source/application access denial | `אין הרשאה להצגת המידע` |
| Error | Timeout, upstream failure, parse failure, etc. | Specific concise message and retry |
| Unsupported/unmapped | Relationship or source mapping is unavailable | Honest unavailable state; record the integration gap |

A failed request must never be rendered as an empty successful table. One failing table must not erase the other five or the parent details. Retry should target the failed section when possible.

### 12.7 Completeness and pagination

Show all authorized rows across pages. For larger tables, explicit pagination or load-more is acceptable inside the modal, with truthful row counts and continuation. Do not silently stop at the first source page.

A “total rollback” section may contain one or several source rows; do not force a guessed cardinality. If a total is computed, distinguish that derived value from a source-provided duration and document the arithmetic/units.

---

## 13. Backend integration and read contracts

### 13.1 Read-only boundary

All calls toward ServiceNow for this phase are read operations through the existing server-side integration. No create/update/delete/approval/reschedule operation is permitted. Do not add client-side ServiceNow credentials or write-capable UI actions.

Read-only ServiceNow does not prohibit normal local cache synchronization or existing CloudVision persistence. Any local writes must reuse established ingestion/identity rules and be justified by the existing architecture.

### 13.2 Proposed endpoint responsibilities

Reuse equivalent existing routes when available. Otherwise, these are example responsibilities and paths, not mandatory route names:

| Operation | Illustrative route | Responsibility |
| --- | --- | --- |
| Range summaries | `GET /api/v1/activity-coordination/activities` | Complete authorized set overlapping the requested interval |
| Parent detail | `GET /api/v1/activity-coordination/activities/{id}` | Authorized parent fields, normalized values, source link |
| Related section | `GET /api/v1/activity-coordination/activities/{id}/related/{sectionKey}` | One of six allowlisted section datasets and its state |

An existing aggregate detail endpoint may return several sections in one response if it preserves independent section state. Do not issue six serial calls when independent reads can use bounded concurrency. Avoid fan-out for every activity in the calendar list.

### 13.3 Range request

Use validated local-date boundaries plus a verified timezone or the project's equivalent UTC contract. Example:

```text
GET .../activities?start_date=2026-10-04&end_date_exclusive=2026-10-25&timezone=Asia%2FJerusalem
```

The backend must validate:

- Dates are real calendar dates in the expected format.
- End is later than start.
- Timezone is allowed/configured, not an arbitrary expensive expression.
- Range length is within a configured supported bound, large enough for a full six-row month grid.
- User/workspace scope is authorized independently of URL values.
- Source query construction uses trusted field mappings.

Do not interpolate arbitrary browser strings into an encoded source query. Use an established safe builder or strict validated serialization.

### 13.4 List response completeness

An illustrative envelope:

```ts
type ActivityRangeResponse = {
  range: {
    startDate: string;
    endDateExclusive: string;
    timezone: string;
  };
  items: ActivitySummary[];
  coverage: 'complete' | 'partial' | 'unavailable';
  nextCursor: string | null;
  snapshotId: string | null;
  asOf: string | null;
  warnings: Array<{ code: string; message: string }>;
};
```

`coverage` describes data completeness, not rendering or source freshness. `asOf` describes a known data timestamp, not a made-up time of perfect synchronization.

If the response is paginated, collect all relevant pages before claiming the board is complete, or explicitly show partial coverage while loading. Keep deduplication and stable ordering across pages. A loading failure after page one must remain visible.

Do not use an arbitrary first-100-record limit while reporting a successful full calendar.

### 13.5 Snapshot consistency

Prefer an existing local synchronized dataset for range summaries where the project already uses one. Avoid uncontrolled live-source fan-out for routine view switches.

If pagination can observe a changing upstream dataset, use the source adapter's established stable ordering, cursor, snapshot/version policy, or bounded retry strategy. Do not invent a guarantee of perfect cross-request consistency when the source does not offer one. Detect and deduplicate repeated identities; report partial/unstable coverage where appropriate.

The detail modal may be fresher than the calendar summary. If its verified schedule differs, update the list safely or present the newer detail with a concise freshness note. Do not silently present two contradictory schedules as the same snapshot.

### 13.6 Authorization and isolation

Apply the existing authorization policy to list, detail, and each related section. An activity ID alone does not authorize access.

Include applicable instance/workspace/organization/user-scope boundaries in cache keys. Prevent cross-scope cache reuse. On logout or scope change, clear or segregate data according to existing application policy.

Do not reveal unauthorized record titles through an error message or a related-table probe. Align 403/404 behavior with the repository's existing privacy convention.

### 13.7 Source failures

Handle rate limiting, timeout, authentication failure, schema mismatch, unexpected payload shapes, and unavailable tables through the established adapter. Use bounded retries for retryable read errors. Do not retry authorization failures indefinitely.

Log useful operation IDs, timing, status classes, and table keys without credentials, phone numbers, entire change narratives, or unrestricted raw source payloads.

The source's real roles, field access, and display-value behavior are governed by the configured ServiceNow release and instance. Verify them using the official Table API documentation and the existing authorized integration; the public API documentation does not establish any company custom-table schema.

---

## 14. Frontend architecture and state ownership

### 14.1 Suggested responsibilities

Use existing directory and naming conventions. The following decomposition is illustrative:

| Responsibility | Example module/component |
| --- | --- |
| Page integration and route state | `ActivityCoordinationPage` |
| Presets, calendar choices, title | `CoordinationTimeToolbar` |
| Team timeline for 7–28 dates | `TeamTimeline` |
| Precise daily time layout | `DayActivityGrid` |
| Month week-row layout | `MonthActivityCalendar` |
| Shared visual activity content | `ActivityCard` |
| Record overlay and details | `ActivityDetailsDialog` |
| One related-table section | `RelatedActivitySection` |
| Pure date/range calculations | `coordinationTime` |
| Pure lane/segment calculations | `coordinationLayout` |
| Existing server-state adapter | Project query hooks/client |

Avoid one monolithic component containing source fetches, timezone conversion, lane allocation, modal tables, and unrelated global navigation.

### 14.2 State ownership

| State | Owner |
| --- | --- |
| Active time family, anchor, selected range | Page/router state |
| Calendar records and coverage | Existing server-state/cache layer |
| Parent detail and section responses | Existing server-state/cache layer keyed by record and scope |
| Open modal record | Page/router interaction state |
| Expanded related sections | Modal UI state |
| Team/date geometry | Pure derived state |
| Hover/focus | Local component state |
| Source credentials | Backend only |

Do not mirror the same fetched records into multiple mutable component arrays. Derive filtered/segmented geometry from canonical normalized summaries.

### 14.3 Request races

Handle these explicitly:

- Switching from next week to month while the next-week response is still pending.
- Rapid clicks on several preset buttons.
- Opening record A, then record B before A finishes loading.
- Closing a modal while its related tables are loading.
- Changing workspace or source instance during a request.
- A background refresh finishing after the user has changed the range.

Use request cancellation where supported and ensure results are keyed to the correct range/record/scope even when cancellation cannot stop the server work. A late response must not repaint the current page with the wrong record or range.

Preserve an explicitly opened modal only while its record remains authorized. A range change need not close it, but closing it must return the user to the new active range correctly. Document the chosen behavior; the default is to keep the selected modal open unless scope changes.

### 14.4 Loading without misleading old content

During an initial load, show a skeleton matching the final geometry. During a range change, do not leave old activities under the new date title without an explicit loading treatment. Either retain the old title/content together until the new state is ready, or update the title and show an appropriately labeled loading board.

When refreshing the same range, existing data can remain visible with a subtle refreshing indicator. A failed refresh should retain the last successful data with a stale/error notice rather than erase the board or pretend the refresh succeeded.

### 14.5 Refresh strategy

Reuse the project's source synchronization cadence and query cache policy. Do not add uncontrolled browser polling against ServiceNow.

If the project has no freshness convention, make refresh intervals configurable and document a conservative implementation default. Avoid per-card timers and duplicate requests from remounting components. Pause unnecessary work when the document is hidden according to the existing project pattern.

### 14.6 Deep links and state restoration

Support the project's navigation conventions for opening an activity from a shared link. Validate record access before showing details. Browser Back closes or restores modal/range state consistently without losing the user's board scroll unexpectedly.

If direct modal links are new to the application, introduce them narrowly and document the route contract. Do not make a URL scheme change a prerequisite for rendering the page when an existing equivalent already works.

---

## 15. Error, empty, partial, and stale states

The normal successful state must visually match the references. Exceptional states must stay within the same shell and avoid misleading claims of completeness.

| Situation | Required behavior |
| --- | --- |
| Initial list loading | Geometry-preserving loading board |
| Complete successful range with zero activities | Correct empty calendar and concise empty-state copy |
| Partial pagination | Available records plus visible incomplete-data state |
| List request failure | Retryable board-level error; retain valid prior data only when clearly labeled |
| Source sync is stale | Show known as-of/freshness status unobtrusively |
| Invalid schedule records | Compact notice with discoverable details, without fake bars |
| Unknown team | Stable neutral palette and truthful label |
| Parent detail fails | Modal error with close/retry; underlying board remains intact |
| One related table fails | Local section error; other details remain available |
| Record removed or no longer authorized | Honest unavailable response; do not reuse cached private data |
| No source URL | Disable/omit link with a clear reason |
| Extremely long title | Visible useful truncation plus full accessible text and modal content |
| Unexpected source status | Display known source label or unknown state; never invent approval |

Use established Hebrew product copy where available. Suggested fallbacks:

- `אין פעילויות בטווח התאריכים שנבחר`
- `טעינת הפעילויות נכשלה`
- `מוצגים נתונים חלקיים`
- `מוצגים הנתונים מהעדכון האחרון`
- `לחלק מהפעילויות חסר תזמון תקין`
- `נסה שוב`

Do not display raw stack traces, source credentials, internal SQL, or full upstream error payloads to the user.

---

## 16. Accessibility and interaction quality

### 16.1 Controls and cards

- All time controls have semantic button/group behavior and visible focus.
- Presets expose selected state, such as `aria-pressed`; calendar choices expose a single selected item through the appropriate project pattern.
- Cards can be opened with keyboard activation as well as pointer input.
- Accessible card names identify title, team, schedule, and any continuation that affects interpretation.
- Color is accompanied by team labels and activity text.
- Small icons have accessible names when actionable.
- Tooltips are supplemental; essential information is not available only on hover.
- Preserve reasonable text contrast, zoom behavior, and touch targets without changing the reference into a sparse dashboard.

Do not assign an ARIA grid role unless the required grid keyboard behavior is actually implemented. A semantic grouping of real buttons and tables is preferable to incomplete custom widget semantics.

### 16.2 Modal behavior

Follow the W3C modal-dialog pattern: the background becomes inert, focus enters the dialog, Tab traversal stays inside it, Escape closes it, and focus returns to the invoking card or a sensible surviving fallback. The dialog has an accessible title. For long structured content, focus its title/introductory element and avoid treating all tables as one long description. The close button stays reachable. Use the project's tested primitive where possible.

Clicking the dimmed background may close this read-only modal if consistent with the application; clicking inside it must not. A pointer gesture beginning inside a table must not accidentally dismiss the dialog when released outside.

### 16.3 Table usability

Use proper header associations. Horizontal table scrolling must remain keyboard accessible. Collapsible section buttons expose expanded state and do not remove the table title from the accessibility tree.

Keep execution/rollback row ordering understandable. If sorting is allowed by an existing table primitive, expose the selected sort and provide a way to restore source order; do not introduce sorting that changes operational step order silently.

---

## 17. Responsive behavior

Desktop visual fidelity is the priority because the page is used during coordination meetings. Responsive behavior must still remain usable and complete.

| Width condition | Required treatment |
| --- | --- |
| Reference desktop widths, approximately 1942–2048 px | Reproduce the wide shell, single-row toolbar, and full three-week overview |
| Typical desktop, approximately 1440–1920 px | Preserve hierarchy; tighten spacing before sacrificing readability |
| Narrow desktop/tablet | Allow board horizontal scrolling with sticky context; toolbar can wrap into clearly grouped regions |
| Small mobile | Stack control groups while preserving family distinction; modal approaches full screen; related tables scroll horizontally |

Do not switch to an unrelated agenda list by default merely because an off-the-shelf calendar library prefers it. Preserve access to the requested timeline views.

On narrow layouts, the desktop physical-left/right toolbar arrangement can stack, but the groups must remain recognizable and selections mutually exclusive. The centered date title should remain prominent. No control should overlap the title or disappear behind the global header.

Honor reduced-motion preferences. Avoid layout transitions that make time columns slide unpredictably while a user is selecting an activity.

---

## 18. Performance and observability

### 18.1 Implementation expectations

- Use one normalized list per range and stable derived geometry.
- Avoid an API request per card.
- Avoid fetching six related tables for every calendar activity.
- Allocate interval lanes with sorting and suitable active-lane structures rather than repeated full-grid rescans.
- Memoize expensive calculations using stable inputs where profiling shows a need.
- Keep styles/layout calculations out of uncontrolled render loops.
- Prevent duplicate listeners, timers, and requests when changing views.
- Load parent/related data on demand with bounded concurrency.
- Reuse existing query cancellation and caching facilities.

Virtualization is optional and should be introduced only for a measured need. It must preserve keyboard access, correct sticky headers, complete counts, and screenshot acceptance. It must not become a way to hide the ten-activity requirement.

### 18.2 Representative workloads

Test representative fixtures at:

1. Sparse week: a few activities across several teams.
2. Dense day: at least ten activities, including several overlaps.
3. Dense single team: at least ten visible activities with three or more concurrent.
4. Three-week meeting: mixed durations across the representative team set.
5. Full month: hundreds of records with varied spans and a ten-activity date.
6. Larger stress range: approximately 1,000 summaries across four weeks, if realistic for the repository.

Do not make universal latency promises from an unmeasured development machine. Record environment, counts, cold/warm conditions, and observed bottlenecks. As a local engineering target, cached view changes should feel immediate and avoid long main-thread stalls; actual thresholds should follow existing project performance gates.

### 18.3 Useful diagnostics

Where an observability framework exists, capture:

- Range-query duration, result count, and coverage state.
- Source retrieval errors by class and allowed section key.
- Invalid/missing schedule counts.
- Detail load duration and section completeness.
- Duplicate identities removed during page aggregation.
- Cache hit/miss or equivalent existing diagnostics.

Do not introduce a new monitoring stack for Phase 18. Do not log record narratives, participant phone numbers, auth headers, or secrets.

---

## 19. Deterministic fixtures

### 19.1 Separate test data from production

Use the repository's test/fixture mechanisms. Fixture clocks and fabricated records must never become the production fallback when the real API fails. No `Math.random()` or current clock dependency in screenshot fixtures.

Reference comparison has two complementary fixture suites:

- **Visual suite:** representative September 2026 content and density comparable to the images, with corrected calendar semantics.
- **Behavior suite:** explicit dates and edge cases proving selection, overlap, midnight, DST, pagination, and race behavior.

### 19.2 Visual clock

For a September-oriented next-week visual fixture, freeze business-zone today to `2026-09-03T12:00:00+03:00`. Its next week is September 6–12, not the erroneous September 7–13 Sunday-based range in REF-01. Three selected weeks cover September 6–26 inclusive.

This is an authorized date correction. Capture the corrected range in the visual review notes. Do not falsify weekday labels just to lower a screenshot-difference score.

Use calendar day `2026-09-08` for the daily reference and September 2026 for the month reference. Modal content may use an independently selected representative record with consistent real dates.

### 19.3 Minimum dense-day fixture

The following local-time fixture can be implemented with test-only identities. It is intentionally synthetic and must not be mistaken for company records.

| ID | Title | Team | Local start | Local end |
| --- | --- | --- | --- | --- |
| FX-01 | MongoDB Upgrade | Databases | 2026-09-08 07:00 | 2026-09-08 19:00 |
| FX-02 | PostgreSQL Upgrade | Databases | 2026-09-08 10:00 | 2026-09-08 16:00 |
| FX-03 | Redis Maintenance | Databases | 2026-09-08 11:30 | 2026-09-08 14:15 |
| FX-04 | Cloud Migration — Phase 2 | Cloud Platform | 2026-09-08 08:00 | 2026-09-08 18:00 |
| FX-05 | Network Refresh — Core | Network | 2026-09-08 08:15 | 2026-09-08 14:00 |
| FX-06 | Security Patching | Security | 2026-09-08 10:20 | 2026-09-08 16:10 |
| FX-07 | DR Test — Site B | Infrastructure | 2026-09-08 08:30 | 2026-09-08 12:45 |
| FX-08 | Team Workshop | Applications | 2026-09-08 13:00 | 2026-09-08 17:00 |
| FX-09 | Backup Validation | DR & Backup | 2026-09-08 01:00 | 2026-09-08 06:00 |
| FX-10 | Certificate Renewal | Maintenance | 2026-09-08 09:10 | 2026-09-08 18:40 |
| FX-11 | Vendor Meeting | Other | 2026-09-08 11:00 | 2026-09-08 12:00 |
| FX-12 | New Region Deployment | Projects | 2026-09-08 10:40 | 2026-09-08 16:30 |

This gives more than ten activities and varied start/end minutes. Also create a separate fixture with ten truly simultaneous activities; ten spread across a day is not proof of ten-way concurrency.

### 19.4 Multi-day fixture coverage

Include all of these independently identifiable intervals:

- Sunday morning through the following Sunday afternoon.
- Thursday 22:30 through Sunday 04:15.
- Friday through Saturday with no weekday activity.
- Start before the visible range and end inside it.
- Start inside the range and end after it.
- Cover the entire selected three-week range.
- End exactly at a week boundary.
- Cross a month boundary and a month week-row break.

Give these records real test intervals and explicit IDs. Do not create impossible dates to match image text.

### 19.5 Modal fixture coverage

Provide one complete representative parent with all six related sections populated. Include:

- A user reference and a safe fake display name.
- Several preparation steps with different verified test statuses.
- Ordered execution and rollback rows.
- A duration value of zero and a nonzero duration.
- At least one long comment, mixed Hebrew/English text, and empty optional value.
- Risk rows with safe synthetic values.
- A trusted test source URL or a non-navigating verified test URL builder.

Also provide empty, partial, forbidden, and failing section variants. No real participant phone numbers or secrets belong in committed fixtures or screenshots.

---

## 20. Verification matrix

Run meaningful tests against the implementation's remaining risks. Reuse the repository's test framework. Do not create a large set of superficial tests that only restate component markup.

### 20.1 Selection and navigation

| ID | Scenario | Expected evidence |
| --- | --- | --- |
| SEL-01 | Fresh page without valid restored state | Only next-week preset selected |
| SEL-02 | Select next, then +2, then +3 | Three consecutive weeks and matching highlights |
| SEL-03 | Current+next, then +3 | Only +3 remains selected |
| SEL-04 | +2+3, then current | Only current remains selected |
| SEL-05 | +2+3, then next | Next+2+3 selected |
| SEL-06 | Remove selected boundary | Contiguous interval shrinks |
| SEL-07 | Click selected interior | Clicked week becomes singleton |
| SEL-08 | Click only selected preset | No empty selection |
| SEL-09 | Any preset state to day/week/month | Presets clear; exactly one calendar mode selected |
| SEL-10 | Calendar mode to preset | Calendar highlights clear |
| SEL-11 | All four adjacent presets | 28 actual dates; no gaps |
| SEL-12 | Invalid URL state | Safe normalized default |
| SEL-13 | Back/Forward restoration | Consistent range and modal state |
| SEL-14 | Midnight/week rollover while reading | No silent board jump; refresh policy applied |

### 20.2 Date and layout correctness

| ID | Scenario | Expected evidence |
| --- | --- | --- |
| TIME-01 | Sunday-based current-week computation | Correct local Sunday boundaries |
| TIME-02 | Known 2026-09-07 date | Monday, never Sunday |
| TIME-03 | Range overlap includes earlier-started event | Event is present and clipped correctly |
| TIME-04 | End at range start / start at range end | Excluded under half-open semantics |
| TIME-05 | End at local midnight | No false next-day occupancy |
| TIME-06 | Missing/invalid schedule | No invented bar or page crash |
| TIME-07 | Month and year boundaries | Correct date count and headers |
| TIME-08 | DST 23-hour and 25-hour days | Correct instant ordering and distinguishable repeated hour |
| GEO-01 | Weekly board | Seven date columns, Sunday rightmost |
| GEO-02 | Three-week board | 21 dates, three aligned group headers, earliest week on right |
| GEO-03 | Weekend columns | Approximately half weekday width; data retained |
| GEO-04 | Same-team overlaps | Separate lanes, identical team palette |
| GEO-05 | Ten-way concurrency | Ten distinct reachable activities |
| GEO-06 | Back-to-back events with touching labels | No painted-card collision |
| GEO-07 | Multi-day event through weekend | Continuous date coverage and correct clipping |
| GEO-08 | Month week-row split | Related segments open one record |
| GEO-09 | Day 07:00–19:00 / 10:00–16:00 | Correct time geometry and independent columns |
| GEO-10 | Refresh same data | Stable team order, colors, and lane allocation |
| GEO-11 | Empty/one-lane team next to dense team | No manufactured large blank band |
| GEO-12 | Small viewport | Scrollable complete content; no hidden dates or controls |

### 20.3 Data and security behavior

| ID | Scenario | Expected evidence |
| --- | --- | --- |
| DATA-01 | Source pagination exceeds one page | All pages or explicit partial state |
| DATA-02 | Duplicate IDs across pages | One logical activity |
| DATA-03 | Slow old range response | Cannot replace newer active range |
| DATA-04 | Open A then B rapidly | B never shows A's details |
| DATA-05 | One related table fails | Other five remain usable |
| DATA-06 | Empty vs forbidden table | Different truthful states |
| DATA-07 | Unknown choice/reference display | No fabricated label |
| DATA-08 | Changed source schedule | Summary/detail reconciliation is explicit |
| DATA-09 | Missing related-table parent mapping | No guessed broad query; unresolved section reported |
| SEC-01 | Unauthorized detail ID | Existing authorization policy enforced |
| SEC-02 | Cross-workspace/instance cache use | No data leakage |
| SEC-03 | Malicious source rich text | No executable content |
| SEC-04 | Malicious table/query/URL parameter | Rejected or safely normalized |
| SEC-05 | Calendar and modal network traffic | No ServiceNow write calls or browser credentials |
| SEC-06 | Logs and fixtures | No secret/contact/narrative leakage |

### 20.4 Interaction and accessibility

| ID | Scenario | Expected evidence |
| --- | --- | --- |
| UX-01 | Activate card by keyboard | Same modal as pointer click |
| UX-02 | Dialog open/close | Focus contained, Escape works, focus returns |
| UX-03 | Background while modal open | Cannot interact through overlay |
| UX-04 | Long parent description | Full readable content reachable |
| UX-05 | Wide related table | Horizontal scroll and header semantics remain usable |
| UX-06 | Close after board scroll | User returns to meaningful board position |
| UX-07 | Modal data loading | Stable shell; no wrong-record flash |
| UX-08 | Mixed Hebrew/English dates and IDs | Correct bidi rendering |

---

## 21. Visual acceptance procedure

### 21.1 Required capture states

Capture the actual running application, not HTML illustrations created separately from the implementation. Freeze test clock/data and wait for fonts and data to settle.

| Capture ID | State | Primary reference | Target viewport |
| --- | --- | --- | --- |
| VIS-01 | Next-week preset only | REF-01 | 1942 × 809 |
| VIS-02 | Next, +2, +3 presets | REF-02 | 2048 × 682 |
| VIS-03 | Calendar day | REF-03 | 1944 × 809 |
| VIS-04 | Calendar month | REF-04 | 1944 × 809 |
| VIS-05 | Centered record modal | REF-05 | 1344 × 752 |
| VIS-06 | Current + next | Derived from shared weekly renderer | 1944 × 809 |
| VIS-07 | Next +2 | Derived from shared weekly renderer | 1944 × 809 |
| VIS-08 | Calendar week | Shared shell and REF-01 geometry | 1944 × 809 |
| VIS-09 | Dense day with ten simultaneous activities | Corrected REF-03 semantics | 1944 × 809 |
| VIS-10 | Month date with ten activities | REF-04 extended density | 1944 × 809 or full-page capture |

The final five supplied references do not include separate images for two-week or calendar-week states. Implement them from the same renderer and test their behavior; do not invent a different design.

### 21.2 Region-by-region comparison

For each primary reference, inspect:

1. Global header height, color, logo placement, and active navigation indication.
2. Toolbar height and physical locations of the two groups.
3. Active/inactive button styling and exact labels.
4. Date-title centering and hierarchy.
5. Board margins and width.
6. Team-gutter width and alignment where present.
7. Week/date header geometry and grid borders.
8. Team palette, card accent, fill, radius, padding, and typography.
9. Lane separation, row density, and absence of unnecessary whitespace.
10. Weekend widths and RTL chronology.
11. Modal backdrop, size, field hierarchy, related-section layout, and footer link.

An existing global shell can be reused; do not duplicate it inside the page. If matching the active header requires a narrowly scoped shell change, evaluate other routes for regression and document it.

### 21.3 Comparison method

Use side-by-side screenshots and, where useful, difference/overlay images produced by the repository's screenshot tooling. Numeric pixel differences are supporting evidence only because generated reference text, corrected dates, and proper time geometry legitimately differ.

Before interpreting a diff, fix viewport, device pixel ratio, fonts, clock, data, browser version, and animation state. Do not mask the entire board or all activity cards to manufacture a low difference score.

Create an explicit deviation ledger:

| Region/state | Observed difference | Reason | Allowed by §2.3? | Resolved / remaining |
| --- | --- | --- | --- | --- |
| Example: week heading | September 6–12 instead of September 7–13 | Correct Sunday week boundaries | Yes | Intentional correction |
| Example: day bars | Overlaps occupy adjacent columns | Correct time positioning | Yes | Intentional correction |

Do not claim pixel-perfect identity. Claim visual acceptance only after inspecting the actual captures and listing any remaining deviations. A generic “looks close” statement without screenshots is insufficient.

### 21.4 Baseline strategy

The five user images remain immutable product references. After the implementation is visually reviewed, its corrected deterministic screenshots can become automated regression baselines in the project's normal test system. Do not replace the user references with new screenshots to hide a mismatch.

Do not add automated screenshot baselines that contain real company names, phone numbers, or sensitive change details unless the project's data-handling rules explicitly allow them. Use the synthetic acceptance fixtures.

---

## 22. Implementation sequence and gates

### Gate A — Understand the actual project

Read repository instructions, source contracts, relevant existing code, all five references, and both Phase 18 documents. Record verified integration points and unresolved field/table relationships. Establish the existing test commands before making changes.

**Exit evidence:** concrete files/routes/components to extend; no invented source schema.

### Gate B — Establish domain and time behavior

Implement or reuse canonical summary/detail types, source identity, timezone boundaries, interval overlap, preset state transitions, and stable palette mapping. Add focused tests for the reducer and interval/date edge cases.

**Exit evidence:** selection examples, correct Sunday-based dates, midnight/DST behavior, and no duplicate identities.

### Gate C — Match the shell and weekly reference

Build the full-width page, exact toolbar grouping, team gutter, weighted day columns, and compact card treatment. Use representative deterministic fixtures to compare REF-01 early.

**Exit evidence:** usable next-week board with same-team overlap, correct RTL, and no reserved drawer space.

### Gate D — Extend range and alternate views

Use the same weekly engine for two, three, and four weeks; add the accurate daily grid and monthly week-row renderer. Preserve visual tokens across views. Cover ten-way concurrency and multi-day intervals.

**Exit evidence:** all requested selection states, three-week capture, correct day geometry, and complete month data.

### Gate E — Integrate real read paths

Connect summaries to the existing authorized backend. Ensure complete overlap queries, pagination, partial states, freshness, and source identity. Replace any temporary component-level data with test-only fixtures or proper API reads.

**Exit evidence:** production path uses authorized data; no static mock fallback.

### Gate F — Build the record modal

Implement the parent-form field map and six descriptor-backed related sections, including source URL, independent loading/error states, accurate durations, and complete row access.

**Exit evidence:** complete representative modal; actual source mapping evidence or precise unresolved access notes for each required section.

### Gate G — Verify behavior and visual fidelity

Run focused automated checks, application build/type checks, interaction tests, actual screenshot comparisons, and a source-read smoke test when authorized access is available. Address concrete failures and remaining visual differences.

**Exit evidence:** recorded commands/results, screenshots, deviation ledger, and honest distinction between fixture validation and live validation.

### Gate H — Deliver

Summarize changed files, implemented behaviors, source mapping, validation evidence, and unresolved items. Keep the later root-document update separate. Do not call the phase complete if required integration or visual acceptance remains blocked.

---

## 23. Live acceptance and honest completion

### 23.1 Required live read checks when access exists

Using the existing authorized read integration:

1. Fetch a real overlapping date range and compare a small authorized sample to the source.
2. Verify planned start/end and business-zone display for at least one same-day and one multi-day change.
3. Verify at least one same-team overlap if the current data contains one; otherwise prove it with fixtures and state that live data did not contain that case.
4. Open an authorized parent record and verify key form fields.
5. Verify the parent relationship and field mappings for each of the six related sections.
6. Confirm empty and populated sections are distinguished correctly.
7. Confirm the source link resolves to the correct record/instance through the established link format.
8. Inspect application traffic/code paths to confirm ServiceNow read-only behavior.

Avoid exposing real data in committed screenshots or the final public report. Record results by safe identifiers or redacted examples where appropriate.

### 23.2 Completion levels

| Level | Meaning |
| --- | --- |
| Implemented | Code paths and UI exist |
| Fixture-verified | Deterministic automated/visual cases passed |
| Source-verified | Real authorized source mappings and reads were checked |
| Accepted | Mandatory behavior, visual review, and required integration evidence are all satisfied |

Do not collapse these levels into one success claim. If the environment cannot access ServiceNow, provide a working implementation and fixture evidence, but mark source verification pending with the exact missing capability. Do not ask for elevated write access to solve a read-mapping gap.

---

## 24. Definition of Done

Phase 18 is accepted only when all applicable mandatory items below are satisfied:

### Product and design

- [ ] The existing CloudVision navigation remains in the top header.
- [ ] The page has no left navigation sidebar or detail drawer.
- [ ] The only page-level time controls are the agreed preset group and day/week/month group.
- [ ] The date or range is centered and matches the displayed data.
- [ ] Default selection is next week unless valid state is restored.
- [ ] Preset selection is contiguous and follows every defined transition.
- [ ] Preset and calendar selection families are mutually exclusive.
- [ ] Day/week/month selection is singular.
- [ ] All views use the same design tokens and stable team colors.
- [ ] Friday/Saturday are narrower and remain fully functional dates.
- [ ] Dates progress right to left with Sunday first.
- [ ] Weekly and multiweek boards use the full available width.
- [ ] Team bands have compact, content-derived heights.
- [ ] The supplied images were actually opened and used in visual comparison.

### Schedule and density

- [ ] At least ten activities in a day are independently visible.
- [ ] Ten simultaneous activities are independently reachable and do not cover one another.
- [ ] MongoDB 07:00–19:00 and PostgreSQL 10:00–16:00 are separate, same-colored Database activities.
- [ ] Multi-day activities cross weekends and week/month boundaries correctly.
- [ ] Activities overlapping a range are included even when their start precedes it.
- [ ] Half-open midnight and boundary semantics are correct.
- [ ] Invalid/missing schedules do not become invented bars.
- [ ] Daily geometry agrees with actual start/end times.
- [ ] Monthly dates form a real calendar and dense days do not silently truncate records.
- [ ] Timezone/DST handling is tested using the configured business timezone.

### Modal and source integration

- [ ] Every visible segment opens the same correct logical record.
- [ ] A centered accessible modal preserves the underlying page state.
- [ ] The parent form field map covers all required authorized form information.
- [ ] All six required related-table identities are present.
- [ ] Their parent relationships and columns are verified or explicitly marked unresolved.
- [ ] Related sections distinguish empty, partial, forbidden, and failed retrieval.
- [ ] Pagination does not silently omit rows.
- [ ] Source durations, references, and choice labels are normalized correctly.
- [ ] The source-record link uses the correct configured instance and record identity.
- [ ] No ServiceNow write operations or browser-side source credentials were introduced.

### Engineering and evidence

- [ ] Existing architecture, authentication, scope, and canonical identities were reused.
- [ ] Late requests cannot paint the wrong range or record.
- [ ] Cache keys cannot mix users/workspaces/source instances improperly.
- [ ] Rich text and URLs follow existing trusted/sanitized handling.
- [ ] Focus, keyboard operation, and RTL/bidi behavior were checked.
- [ ] Relevant build/type/lint/test gates passed or exact failures are disclosed.
- [ ] Primary and derived screenshot states were inspected.
- [ ] All remaining differences are recorded, including the permitted corrections.
- [ ] Fixture validation and live-source validation are reported separately.
- [ ] `PROJECT_SPEC.md` and `PHASES.md` were left for the separately requested update pass.
- [ ] Phase 19/20 implementation and unrelated user work were preserved.

---

## 25. Required implementation report

The implementing assistant's final report should be concise enough to review but specific enough to verify. Use these headings:

1. **Implemented:** key page behaviors and modal sections.
2. **Changed files:** meaningful paths grouped by responsibility.
3. **Verified source mapping:** schedule/team/parent-field/related-table evidence and any gaps.
4. **Tests:** exact commands and results; distinguish not run from failed.
5. **Visual review:** screenshot paths, reference mappings, and remaining deviations.
6. **Live verification:** what was actually checked through authorized reads.
7. **Remaining blockers:** concrete unresolved conditions, if any.
8. **Later documentation update:** a short list of Phase 18 decisions to carry into the future `PROJECT_SPEC.md` / `PHASES.md` pass, without editing those files now.

Do not claim exact visual identity, complete source parity, or successful tests without the associated evidence.

---

## 26. Primary technical references

These sources support the accessibility and source-API boundaries. They do not define CloudVision's custom schema or replace repository inspection.

- [W3C WAI-ARIA Authoring Practices — Dialog (Modal) Pattern](https://www.w3.org/WAI/ARIA/apg/patterns/dialog-modal/): modal focus and background interaction behavior. Consulted 2026-09-29.
- [ServiceNow — Table API](https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html): source read operations, access requirements, field/display-value parameters, and pagination. Consulted 2026-09-29; use documentation appropriate to the actual instance release.

The image inventory and the user's latest requirements remain the authority for Phase 18's product design. Company-specific fields and relations require authorized source/repository evidence.

---

## Appendix A — Compact requirement traceability

| Requirement | Main sections | Acceptance coverage |
| --- | --- | --- |
| Exact supplied design language | 2, 5, 21 | VIS-01 through VIS-05 |
| Top navigation, wide board | 4, 5 | Product checklist and visual regions |
| Left contiguous presets | 4 | SEL-01 through SEL-08, SEL-11 |
| Right day/week/month, exclusive families | 4 | SEL-09, SEL-10 |
| Centered date/range | 4, 6 | Visual review, TIME-01/02 |
| RTL Sunday-first dates | 5, 6, 10 | GEO-01/02, TIME-01/02 |
| Narrower Friday/Saturday | 5, 8, 10 | GEO-03 |
| Same-team simultaneous activities | 5, 8, 9 | GEO-04/05/09 |
| Ten or more activities | 8, 9, 10, 19 | VIS-09/10, GEO-05 |
| Multi-day/week/month spans | 6, 8, 9, 10 | TIME-03/05, GEO-07/08 |
| Centered full-record modal | 11 | VIS-05, UX-01 through UX-07 |
| Six related tables | 12 | DATA-05/06/09, source verification |
| ServiceNow source link | 11 | Modal/source acceptance |
| Read-only ServiceNow | 13 | SEC-05 and live check 8 |
| Real API, no production mock fallback | 13, 14, 19, 23 | DATA tests and source evidence |
| Later root-doc update kept separate | 0, 22, 24, 25 | Final diff and report |

## Appendix B — Review red flags

Reject or fix an implementation that does any of the following:

- Describes the pictures as optional inspiration and substitutes a default calendar theme.
- Makes a single-week page but leaves two/three/four-week selection nonfunctional.
- Shows day and next-week selected at the same time.
- Uses status colors for two Database activities and gives them different palettes.
- Removes Friday/Saturday or makes them equal width despite the final requirement.
- Copies September date/weekday mistakes directly from the pictures.
- Draws inaccurate time positions to imitate REF-03.
- Uses absolute image overlays instead of an interactive data-driven board.
- Hides the sixth or tenth activity behind another card or an arbitrary count.
- Opens a drawer or a new full page instead of the centered modal.
- Implements only the parent record and omits one or more required related sections.
- Guesses the parent-link column or treats screenshot column text as verified schema.
- Shows an empty table when its request actually failed.
- Displays fabricated production records after an API failure.
- Reports a source integration as verified using only mocked tests.
- Updates root planning documents prematurely or changes Phase 19/20 scope.

**End of Phase 18 implementation specification.**
