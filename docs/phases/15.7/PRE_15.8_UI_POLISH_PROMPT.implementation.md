# CLOUDVISION — PRE-15.8 UI POLISH IMPLEMENTATION CONTRACT

## 1. Purpose

Implement the user's nine final UI corrections before Phase 15.8.

This task is a targeted behavior/visual refinement, not a new redesign phase.

Primary visual reference:

`visual-references/page-changes.png`

---

## 2. Baseline and ordering

Expected baseline when written:

`241461115a00bf82adba9dd6f30d57938850fcb9`

If the Change-category remediation was committed first, use that newer clean `origin/main` as baseline.

Never work concurrently with another Claude implementation task in the same repository.

---

## 3. Statistics dropdown architecture

Audit the existing global navigation implementation.

Implement a single controlled open state.

Close triggers:

- destination selection
- pointer/click outside
- Escape

Do not create multiple document listeners per render.

Clean listeners on unmount.

Use refs to define the trigger + menu interaction boundary.

Preserve accessibility:

- `aria-expanded`
- menu trigger semantics
- keyboard focus
- Escape

### Icons

Use inline SVG or current icon library.

Required conceptual mapping:

| Destination | Icon |
|---|---|
| פעילויות | bar chart / analytics |
| תקלות | warning triangle |
| בקשות | document/request |
| טיקטים | ticket |

Style icons consistently with the reference.

---

## 4. Changes title external link

Find the existing page-title icon.

Convert the decorative icon into a real safe external link.

Prefer existing helpers for:

- ServiceNow base URL
- external links

Target all Change records.

Do not append credentials.

Use:

- target blank
- noopener noreferrer
- accessible label

If configured instance base is null, follow current non-clickable/fallback conventions.

---

## 5. Knowledge source popup

Audit:

- trigger component
- popup positioning
- portal usage if any
- containing blocks/overflow

The fix must be viewport-safe.

Do not merely change `left` to `right` if that can clip at another viewport.

Prefer:

- anchor alignment appropriate to RTL
- `max-width`
- viewport inset
- portal/floating positioning if current architecture already provides it

The user specifically wants the popup to expand toward the right compared with current behavior.

Verify it visually.

Use database cylinder icon like reference.

---

## 6. Cloud Teams visible label

Change the visible product name from:

`לצוותי הענן`

to:

`צוותי הענן`

Audit:

- navigation config
- route title
- page heading
- tests
- aria-labels

Do not rename route `/teams` solely because visible text changes.

---

## 7. Rolling time-range semantics

This is a deliberate contract update.

### Last week

`שבוע אחרון`

means:

```text
end = now
start = now - 7 days
```

### Last month

`חודש אחרון`

means:

```text
end = now
start = now - 30 days
```

Use the same clock source/testing injection currently used by TimeRangeProvider.

Do not calculate by subtracting a calendar-week/month unit that yields previous-calendar behavior.

### URL state

Audit current enum/query names.

Canonical values should express rolling semantics, e.g.:

```text
last_week
last_month
```

Use repository naming conventions.

Update all shared dashboards consistently if TimeRangeSelector is shared.

### Legacy URL normalization

If practical:

```text
previous_week -> last_week
previous_month -> last_month
```

Accept legacy input, but serialize canonical new values.

Do not preserve old semantics behind new labels.

### Remove UI sentence

Remove the applied-window/timezone line from Changes.

Do not remove internal timezone correctness or backend logging.

---

## 8. Five-team chart limit

Trace each of the three chart endpoints.

Determine where 2 is enforced.

Potential locations:

- query param
- API endpoint default
- SQL LIMIT
- frontend `slice(0, 2)`
- chart series transformation

Change to:

```text
5
```

for all three charts.

If a shared backend endpoint's default is used elsewhere, prefer an explicit Changes request limit if that avoids unintended other-page changes.

Use real rows only.

Test ranking with 6+ teams.

---

## 9. Table activity-name column

Change both headers:

`תיאור` -> `שם הפעילות`

Keep the underlying data field if it remains `description`.

This is a presentation-label change, not schema change.

Give the column a wider basis/min-width.

Recommended behavior:

- activity-name column gets the largest flexible share
- number/team/durations remain compact
- one-line ellipsis allowed
- full text remains available via title/tooltip
- table container scrolls if viewport becomes too narrow

Do not reduce Change number/link readability.

---

## 10. Lifecycle geometry

Use the actual screenshot dimensions/proportions as the guide.

Current correction:

- reduce chevron width
- increase terminal circle diameter
- increase circle z-index
- overlap circle over gray connector
- hide connector termination behind circle

Use CSS variables for geometry where possible, e.g.:

```text
--lifecycle-chevron-point
--lifecycle-stage-gap/overlap
--lifecycle-terminal-size
```

Do not hardcode many unrelated pixel literals.

Preserve RTL ordering.

---

## 11. Equal filter widths

The filter card must be a true equal-column grid.

Desktop:

```css
grid-template-columns: repeat(2, minmax(0, 1fr));
```

Both child controls:

```css
width: 100%;
min-width: 0;
```

Ensure shared TimeRangeSelector internal wrappers do not impose intrinsic width that defeats the grid.

Verify computed widths in browser.

---

## 12. Change-category regression protection

The accepted effective category seam remains:

- fallback `תחזוקה`
- provenance separate
- no user-facing `לא סווג`

Audit Changes stacked chart after all edits.

Do not reintroduce a grey `לא סווג` legend entry.

---

## 13. Browser verification

Reuse the proven Chrome/headless workflow from the visual-parity task.

Reference viewport:

`1449x1086`

Capture/inspect the real Changes page.

Interaction verification requires actual clicks:

### Dropdown

- open Statistics
- click outside -> closes
- open -> click dashboard item -> closes/navigates
- open -> Escape -> closes

### Knowledge popup

- open
- confirm all content visible
- inspect bounding box within viewport

### External link

Inspect anchor href/target and optionally intercept/open behavior.

### Computed filter widths

Read bounding boxes of the two controls and assert equal width within ~1 px.

### Charts

Where DEVELOPMENT has enough teams, verify five.
If DEVELOPMENT still has fewer than five Changes teams, rely on fixture/API tests for the 5 limit and state that live data only contains N teams.

### Lifecycle

Compare directly with reference:
- stage widths
- terminal diameter
- overlap

---

## 14. Cross-page regression

Because the changes touch shared navigation / time selector:

render or test at minimum:

- Changes
- Tickets
- Knowledge/Teams
- AI shell

Ensure:

- dropdown positioning works
- renamed Teams label intentional
- time selector changes do not break route parsing
- Knowledge popup does not clip

---

## 15. Testing

Frontend:

```text
npx vitest run
npx tsc -b --noEmit
npm run lint
npm run build
```

Backend if chart-limit/time-range server logic changes:

- focused analytics tests
- route/API contract tests
- relevant time-window tests
- appropriate backend regression

Repository:

```text
git diff --check
```

---

## 16. Acceptance

Ready for Phase 15.8 only if all nine requested changes are implemented and visually verified, with no regression to:

- ServiceNow GET-only
- Phase 15.7 cursor
- Phase 15.5 RAG freshness
- Change effective-category semantics
- real-data-only dashboard behavior
