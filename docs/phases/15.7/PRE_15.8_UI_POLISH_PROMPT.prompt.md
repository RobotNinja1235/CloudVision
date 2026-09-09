# CLOUDVISION — PRE-15.8 UI POLISH PROMPT

## Mode
**IMPLEMENTATION TASK — FINAL UI POLISH BEFORE PHASE 15.8**

Repository:

`C:\VSCode Projects\CloudVision`

Visual reference:

`visual-references/page-changes.png`

Target areas:

- global CloudVision header/navigation
- Changes / `פעילויות`
- shared time-range selector
- Knowledge Sources popup
- Cloud Teams visible naming

This task must be completed **before Phase 15.8**.

---

## Baseline

Baseline at the time this task was written:

`241461115a00bf82adba9dd6f30d57938850fcb9`

If the already-approved pre-15.8 Change-category remediation has been committed before this task starts, use that newer `origin/main` commit as the baseline and preserve it.

Before changing anything:

- branch must be `main`
- `HEAD == origin/main`
- tracked worktree clean
- no unrelated implementation in progress
- do not start Phase 15.8 in this task

Read the companion implementation contract completely:

`docs/phases/15.8/PRE_15.8_UI_POLISH_PROMPT.implementation.md`

Inspect the visual reference directly:

`visual-references/page-changes.png`

---

# PRIMARY GOAL

Implement the following nine user-requested UI/behavior corrections exactly.

Do not reinterpret them as a broad redesign.

Preserve the approved Phase 15.6/Changes visual architecture except where these requirements explicitly change it.

---

# 1. CLOUD STATISTICS DROPDOWN

The `סטטיסטיקות הענן` navigation item opens a white dashboard menu.

Fix its interaction behavior:

### Close after selection

When the user clicks any dashboard entry in the white menu:

- navigate normally
- close the menu immediately

The menu must not remain open on the destination page.

### Close on outside click

When the menu is open and the user clicks anywhere outside:

- the `סטטיסטיקות הענן` trigger
- and the white dropdown panel

the menu must close.

Use normal document-level outside-click handling / focus-safe behavior.

Do not close when interacting inside the menu before navigation.

### Keyboard behavior

Preserve/implement:

- Escape closes the menu
- focus remains sensible
- trigger exposes expanded/collapsed state accessibly

### Icons

Match `visual-references/page-changes.png`.

Every dashboard entry in the white menu must have its own inline SVG/icon:

- `פעילויות` — analytics/bar-chart icon
- `תקלות` — warning/alert triangle icon
- `בקשות` — document/request icon
- `טיקטים` — ticket icon

Use the existing icon system if available.

Do not use platform emoji.

The icons should use the same blue/navy visual language as the reference.

---

# 2. ACTIVITIES TITLE LINK ICON MUST WORK

The blue chain/link icon beside the `פעילויות` page title must no longer be decorative.

Clicking it must:

- open a **new browser tab**
- open the ServiceNow list of **all `change_request` records**
- use the configured ServiceNow instance/base URL already available to CloudVision
- contain no credential/auth information

Use the existing ServiceNow URL helper/builder if one exists.

The destination should be the normal `change_request` list view, conceptually equivalent to:

`change_request_list.do`

Do not add filters — the user explicitly wants the list of all activities.

Requirements:

- semantic `<a>` if possible
- `target="_blank"`
- `rel="noopener noreferrer"`
- accessible label such as:
  `פתח את כל הפעילויות ב-ServiceNow`

If the ServiceNow instance URL is unavailable, use the existing product convention for unavailable record links; do not fabricate a host.

---

# 3. KNOWLEDGE SOURCES BUTTON + POPUP DIRECTION

## Database icon

Change the icon for:

`מקורות הידע של CloudVision`

to a database/cylinder icon like the one shown in:

`visual-references/page-changes.png`

Use inline SVG / existing icon component.

Do not use an emoji.

Keep the current button behavior and truthful source statuses.

## Popup direction

The popup currently expands in the wrong direction and gets clipped/off-screen.

Change its anchoring so that when the button is clicked:

- the panel opens **toward the right side relative to its current behavior**
- the complete popup remains visible inside the viewport
- no source row is cut off
- RTL layout remains correct

Anchor it to the button using a viewport-safe strategy.

At minimum test:

- standard desktop
- reference-size desktop
- narrower desktop

Do not hardcode one screen coordinate.

Preserve exact popup title:

`מקורות הידע של CloudVision`

and existing source/status semantics.

---

# 4. RENAME CLOUD TEAMS VISIBLE LABEL

Change the visible page/navigation name:

from:

`לצוותי הענן`

to:

`צוותי הענן`

Apply consistently to user-facing places where this route/page name is presented, including:

- global navigation label
- page title if it currently says `לצוותי הענן`
- accessibility/navigation labels tied to the visible destination

Do **not** change the `/teams` route merely for this visible-label change unless route architecture explicitly requires it.

Do not implement Phase 21 team management.

---

# 5. TIME-RANGE UI + SEMANTICS + URL ROUTE/QUERY

This is an explicit user-requested semantic change.

## Remove applied-window text

Delete the line shown under the time-range control such as:

`היום - שעון ישראל (קיץ)`

and any equivalent applied-window explanatory sentence beneath the selector on the Changes page.

Do not display the raw timezone or the friendly timezone sentence there.

Timezone handling may remain internally correct; remove only this UI line.

## Rename presets

Change:

`שבוע שעבר`

to:

`שבוע אחרון`

Change:

`חודש שעבר`

to:

`חודש אחרון`

## Correct new semantics

The new labels must not keep the old previous-calendar-period semantics.

Implement:

### `שבוע אחרון`
A rolling window covering the **last 7 days up to now**.

### `חודש אחרון`
A rolling window covering the **last 30 days up to now**.

Do not interpret these as:

- previous calendar week
- previous calendar month

Keep all internal timestamp conversion deterministic and compatible with the accepted application timezone/UTC contracts.

## Route/query update

Update the URL/filter route representation so the canonical URL reflects the new semantics.

Audit the existing URL-backed filter contract.

Use clear canonical keys consistent with the repository, conceptually:

- `last_week`
- `last_month`

instead of keys meaning:

- previous week
- previous month

If the current key names differ, choose the repository-consistent equivalent.

Update consistently:

- `TimeRangeSelector`
- `TimeRangeProvider`
- URL parsing
- URL serialization
- dashboard API request construction
- tests
- all implemented dashboards that share these presets

Backward compatibility:

- old bookmarked values may be accepted and normalized if straightforward
- newly emitted URLs must use the new canonical keys

Do not leave the label saying `שבוע אחרון` while the query still means previous calendar week.

---

# 6. SHOW UP TO FIVE TEAMS IN ALL THREE CHARTS

The three Changes charts must be configured to show **up to 5 real teams**, instead of the current 2-team result limit.

The three charts are:

1. `חריגה ממוצעת מהזמן לפי צוות`
2. `איחור ממוצע לפי צוות`
3. `סוגי הפעילויות לפי צוות`

Audit whether the 2-team limitation is:

- frontend slicing
- API query limit
- backend default limit
- chart configuration

Fix it at the smallest correct layer.

Required target:

`top/team limit = 5`

Do not hard-code team names.

Do not invent fake teams or fake zero-value teams solely to reach 5.

If the filtered authoritative dataset genuinely has fewer than five real teams, show the real number available.

If five or more teams exist, render five.

Preserve deterministic ordering/ranking used by the current endpoint.

Add tests with at least six real fixture teams proving only the correct top five are rendered/returned.

---

# 7. TABLE HEADER + WIDER ACTIVITY NAME COLUMN

In both Changes Top tables:

- Top Overrun
- Top Delay

rename the column:

`תיאור`

to:

`שם הפעילות`

Apply to:

- visible table header
- accessibility header text
- tests

## Width

Give the `שם הפעילות` column more horizontal space.

The current real descriptions can be long.

Requirements:

- make this column noticeably wider than before
- reduce premature truncation
- preserve compact table density
- keep the full value available through existing title/tooltip behavior if still truncated
- do not let one long row destroy the dashboard layout

If necessary, slightly increase the analytics/table content width distribution inside the existing two-card layout, but preserve the approved overall dashboard architecture.

Do not turn table rows into cards.

---

# 8. LIFECYCLE STRIP GEOMETRY

Adjust:

`סטטוס פעילויות לאורך מחזור החיים`

to more closely match:

`visual-references/page-changes.png`

The current chevrons/arrows are slightly too wide.

## Required geometry

- make the four chevron stages slightly narrower
- preserve their interlocking continuous-arrow appearance
- increase the terminal `הסתיימו` circle noticeably
- position the terminal circle so it visually overlaps/covers the end of the gray connector/arrow behind it
- the gray arrow/connector ending must disappear behind the enlarged circle, exactly like the visual reference
- keep the circle fully readable
- keep the strip centered/balanced across the card

Do not change:

- lifecycle counts
- lifecycle data
- stage semantic colors
- stage order
- ServiceNow links
- `לא הועבר למנכ״ל`

Desktop reference parity is the priority.

Responsive fallback may continue using simpler blocks where already accepted.

---

# 9. EQUAL FILTER WIDTHS

Inside the Changes filter card:

- `טווח זמן`
- `שם צוות`

must have exactly equal visual width.

Use a true equal two-column layout such as:

`grid-template-columns: repeat(2, minmax(0, 1fr))`

or the equivalent in the existing styling system.

Requirements:

- same input/select width
- same control height
- same label alignment
- same internal horizontal padding
- same card-column width

The currently selected text must not change the physical width of either control.

---

# PRESERVE THE CHANGE-CATEGORY CONTRACT

The accepted Phase 15.1 contract remains binding:

- canonical effective fallback = `תחזוקה`
- fallback provenance separate
- `לא סווג` must never be user-facing

If the earlier category remediation has not yet been applied, include that correction in this task.

Do not display `לא סווג` in:

- chart
- legend
- tooltip
- table
- accessibility text

---

# VISUAL REFERENCE

Use:

`visual-references/page-changes.png`

as the direct visual reference for:

- dropdown icons
- database icon
- lifecycle strip geometry
- filter-card proportions
- equal field sizing
- dense table layout

This task does **not** request image creation.

Do not generate a new image.

---

# RENDERED BROWSER VERIFICATION REQUIRED

The previous Changes parity task established a real headless-Chrome verification path.

Reuse it.

Render the real page against DEVELOPMENT at:

`1449 × 1086`

or the exact reference size already used.

Verify visually:

1. statistics dropdown icons
2. outside-click/selection close behavior
3. title ServiceNow link icon
4. database icon
5. Knowledge Sources popup fully visible
6. `צוותי הענן` visible label
7. no applied-window line
8. `שבוע אחרון` / `חודש אחרון`
9. equal filter widths
10. up to five chart teams
11. `שם הפעילות` headers/wider columns
12. narrower lifecycle arrows
13. larger terminal circle covering connector

Also verify at least one narrower viewport.

Do not claim rendered parity from DOM tests alone.

---

# TESTS

Add/update focused tests for all nine requirements.

At minimum:

### Navigation dropdown
- opens
- closes after destination click
- closes on outside click
- closes on Escape
- four dashboard icons present

### Activities title link
- correct ServiceNow list URL
- opens new tab
- noopener/noreferrer
- unavailable-instance fallback

### Knowledge sources
- database icon
- popup remains visible/anchored
- existing title/source rows preserved

### Visible Cloud Teams name
- `צוותי הענן` present
- `לצוותי הענן` absent from current navigation/page label

### Time range
- `שבוע אחרון`
- `חודש אחרון`
- rolling 7-day semantics
- rolling 30-day semantics
- canonical URL keys
- old keys normalized if supported
- applied-window/timezone sentence absent

### Charts
- top limit 5
- fixture with 6+ teams gives correct 5
- no fake team names

### Tables
- `שם הפעילות` in both
- old `תיאור` header absent
- long activity name preserves usable layout

### Lifecycle
- geometry hooks/classes remain
- terminal circle class/state present
- accepted labels/count semantics unchanged

### Filters
- equal-width layout contract

### Category
- no user-facing `לא סווג`
- fallback `תחזוקה`

---

# VALIDATION

Run:

```text
npx vitest run
npx tsc -b --noEmit
npm run lint
npm run build
git diff --check
```

If backend files change for:

- chart team limit
- time-window semantics/API
- ServiceNow URL data

run focused backend tests and the appropriate backend regression suite.

Do not claim tests that were not run.

---

# BOUNDARIES

Do NOT start:

- Phase 15.8
- Phase 16
- Phase 21

Do not:

- change ServiceNow GET-only
- modify ServiceNow source records
- rebuild RAG
- retrain models
- reset DEVELOPMENT
- implement Grafana ingestion
- introduce fake production data
- undo Phase 15.7 compound watermarks
- undo Phase 15.5 freshness/concurrency fixes

---

# COMMIT / PUSH

After all nine requirements pass:

1. inspect final diff
2. rendered browser comparison
3. validate dropdown interactions
4. validate rolling time ranges
5. confirm no backend/source semantic regressions
6. commit
7. push
8. confirm `HEAD == origin/main`
9. confirm tracked worktree clean

Suggested commit:

`fix: polish activities dashboard before phase 15.8`

---

# REQUIRED FINAL REPORT

Return exactly:

# CLOUDVISION PRE-15.8 UI POLISH REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## Statistics dropdown
- close-on-selection
- outside click
- Escape
- icons

## Activities ServiceNow link
- destination
- new-tab behavior
- unavailable-instance behavior

## Knowledge Sources
- database icon
- popup anchoring/direction
- viewport verification

## Cloud Teams naming
- navigation
- page title
- route unchanged/changed

## Time range
- removed text
- new labels
- 7-day semantics
- 30-day semantics
- URL/query keys
- backward compatibility

## Charts
- previous limit
- new limit
- all three chart behavior
- real-data behavior

## Top tables
- `שם הפעילות`
- width/layout
- long-value behavior

## Lifecycle strip
- narrower chevrons
- terminal circle
- connector overlap
- reference parity

## Filters
- equal-width behavior

## Category contract
- fallback
- no user-facing `לא סווג`

## Rendered verification
- browser used
- viewport(s)
- visual comparison result

## Tests
Exact commands and exact results.

## Boundaries
PASS/FAIL:
- no Phase 15.8
- no Phase 16
- no Phase 21
- ServiceNow GET-only
- no RAG rebuild
- Phase 15.5 freshness preserved
- Phase 15.7 watermarks preserved
- no DEVELOPMENT reset
- no secrets exposed

## Final status

End exactly:

`CLOUDVISION PRE-15.8 UI POLISH COMPLETE — READY FOR PHASE 15.8`
