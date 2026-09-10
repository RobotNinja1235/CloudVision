# CLOUDVISION — PRE-15.8 CHANGES PAGE PIXEL-PARITY REMEDIATION

## Mode
IMPLEMENTATION TASK — FRONTEND VISUAL PARITY ONLY

Run this task only after Phase 15.7 has fully completed, been committed and pushed, and HEAD == origin/main with a clean tracked worktree.

Do not run this in parallel with Phase 15.7.

Repository:
C:/VSCode Projects/CloudVision

Accepted Phase 15.7 baseline HEAD:
d6b92cd9f509d199a2a260f7568ffe1afe74f36c

Before changing anything, verify:
- branch is `main`
- `HEAD == origin/main`
- tracked worktree is clean
- current HEAD is exactly `d6b92cd9f509d199a2a260f7568ffe1afe74f36c` unless the user explicitly approved a newer commit

Primary visual reference:
visual-references/page-changes.png

Target route/page:
Changes / פעילויות

This task must be completed before starting Phase 15.8.

# PRIMARY OBJECTIVE

Rebuild the פעילויות / Changes dashboard so that its visual architecture, proportions, spacing, hierarchy, component placement, card composition, colors, tables, filters, lifecycle strip, charts, and overall composition match visual-references/page-changes.png as closely as technically possible.

This is not an “inspired by” redesign.

This is a visual parity / one-to-one reproduction task.

Treat the screenshot as the binding visual target.

The final page should look like the screenshot was recreated directly in CloudVision using the real application data.

Do not reinterpret the layout.
Do not simplify the architecture.
Do not move major sections to different locations.
Do not invent a new design.

# CRITICAL DATA RULE

Copy the design and architecture one-to-one.

Do not copy fake screenshot values into production.

Every number, status count, team, Change number, duration, percentage, date, description, chart bar, and table row must continue to come from the real CloudVision data/API.

The screenshot defines:
- placement
- visual structure
- component sizing
- spacing
- color treatment
- table architecture
- chart architecture
- typography hierarchy
- dashboard composition

The database/API defines the actual values.

If real data produces fewer/more rows, bars, teams, or different values, preserve the exact visual structure while rendering the real data truthfully.

# DO NOT CHANGE BACKEND SEMANTICS

Prefer frontend-only changes.

Do not change:
- ServiceNow sync
- Change queries
- Change classification
- u_state lifecycle semantics
- time-filter semantics
- overrun calculations
- delay calculations
- assignment-group meaning
- ServiceNow record links
- RAG
- AI
- Knowledge Management
- database schema
- source-of-truth rules

If a backend change appears necessary merely to reproduce a visual element, stop and first verify that the same data already exists in the frontend payload or current API.

# SCREENSHOT ARCHITECTURE — COPY THIS EXACTLY

The page is an RTL enterprise dashboard.

Its major structure, from top to bottom, is:

1. global CloudVision header/navigation
2. page identity/title block on the upper-right
3. compact filter card on the upper-left
4. full-width lifecycle-status card
5. two equal-width analytics cards in one row
6. each analytics card contains:
   - title + icon
   - one horizontal bar chart
   - one Top table directly below the chart
7. one full-width bottom card for activity types by team

Do not rearrange this hierarchy.

# 1. GLOBAL HEADER / NAVIGATION

Preserve the accepted CloudVision shell from Phase 15.6, but make the Changes page visually align with the screenshot.

The screenshot shows:
- deep blue header
- CloudVision brand on the far right
- AI as a strong blue pill
- navigation items across the top
- סטטיסטיקות הענן active/open
- white dropdown menu hanging below it
- search control toward the left side
- compact round utility/status icons
- user avatar on the far left

Do not introduce new navigation semantics.

Keep the currently accepted routes and labels.

If the navigation dropdown implementation already exists, style its Changes/activities state to match the screenshot rather than creating a second navigation system.

# 2. PAGE TITLE BLOCK — UPPER RIGHT

Reproduce the page-heading composition shown in the screenshot.

On the upper-right:
- blue link/chain-style page icon
- large bold title: פעילויות
- smaller muted-blue subtitle directly below:
  מעקב וניהול פעילויות הענן של הארגון

The title block must be visually separate from the filter card.

It should sit above the lifecycle card and align to the page's right content edge.

Do not put the page title inside the filter card.

# 3. FILTER CARD — UPPER LEFT

Copy the compact white filter card from the screenshot.

It contains two side-by-side controls in RTL.

Right control:
- label: טווח זמן
- value/example state: השבוע האחרון
- calendar icon
- dropdown chevron
- bordered rounded select shell

Left control:
- label: שם צוות
- value/example state: כל הצוותים
- small team/users icon
- dropdown chevron
- bordered rounded select shell

Requirements:
- one white card around both filters
- subtle border/shadow
- compact height
- labels above the controls
- controls have identical height
- screenshot-like spacing and proportions
- RTL order exactly as shown

Keep the real existing filter logic.
Do not change date-range semantics.

# 4. LIFECYCLE STATUS CARD — FULL WIDTH

Immediately below the title/filter row, reproduce the large white lifecycle card.

No card heading. The five labelled stages say what the card is, and the
section carries `מצב הפעילויות` as its accessible name.

Build the five-stage horizontal lifecycle strip.

The screenshot order from right to left is:
1. נפתח
2. ממתין לאישור
3. ממתין לביצוע
4. בביצוע
5. terminal/finished stage using the accepted project wording

Use the exact accepted product wording currently required by CloudVision. Do not silently change business semantics just to match screenshot grammar.

Geometry:
- rightmost dark charcoal stage with a pointed left edge
- yellow stage
- green stage
- blue stage
- leftmost gray terminal circular/rounded stage
- stages visually connect as one continuous lifecycle

Do not replace this with five unrelated cards.

Each stage shows:
- large count
- status label
- the new/open stage also includes לא הועבר למנכ״ל where applicable according to the accepted data contract

Conceptual colors:
- נפתח — charcoal/dark
- ממתין לאישור — yellow
- ממתין לביצוע — green
- בביצוע — blue
- terminal — light gray

Counts must come from real data.
Text remains readable and status must not be communicated by color alone.

Desktop must match the connected strip from the screenshot.

# 5. ANALYTICS ROW — TWO EQUAL CARDS

Below the lifecycle card, reproduce two large equal-width white cards.

Desktop:
- two columns
- consistent gap
- identical overall height/alignment
- each card contains its chart in the upper area and a Top table below

Right analytics card:
Title:
חריגה ממוצעת מהזמן לפי צוות

Subtitle:
הצוותים שהפעילויות שלהם נמשכו הכי הרבה מהזמן המתוכנן.

Clock icon next to title.

Chart:
- horizontal bar chart
- team names on vertical axis
- percentage scale on horizontal axis
- blue bars
- light gray grid lines
- percentage label at bar end
- screenshot-like height
- minimal chart chrome

Use real overrun data.
Do not hard-code screenshot teams.

# 6. TOP OVERRUN TABLE — INSIDE RIGHT CARD

Immediately below the right chart, inside the same card:

הפעילויות עם אחוז החריגה ביותר

Use real existing top-overrun data.

Columns in the screenshot architecture:
- מספר
- תיאור
- צוות
- משך מתוכנן
- משך בפועל
- חריגה

Requirements:
- Change number rendered as blue underlined ServiceNow link
- description
- team
- planned duration
- actual duration
- overrun percentage
- overrun percentage highlighted red
- compact enterprise table density
- lightly tinted header row
- thin row separators
- no card-per-row conversion
- table width aligns exactly with chart card

Preserve the project's duration/percentage formatting contract.

# 7. LEFT ANALYTICS CARD

Title:
איחור ממוצע לפי צוות

Subtitle:
הצוותים שסיימו את הפעילויות הכי הרבה זמן אחרי השעה המתוכננת.

Clock icon next to title.

Chart:
- horizontal bar chart
- team names
- average delay in hours
- blue bars
- light grid
- numeric duration label at bar end
- axis caption: איחור ממוצע (שעות)

Use real current delay data.

# 8. TOP DELAY TABLE — INSIDE LEFT CARD

Immediately below that chart:

הפעילויות עם האיחור הגדול ביותר

Columns:
- מספר
- תיאור
- צוות
- סיום מתוכנן
- סיום בפועל
- איחור

Requirements:
- Change number is a blue underlined ServiceNow link
- dates/times use existing application formatting
- delay highlighted in red
- compact table density
- same row height and header treatment as Top Overrun
- no raw timezone key
- preserve real values

# 9. BOTTOM FULL-WIDTH CARD

Below the two analytics cards, reproduce the full-width card:

Title:
סוגי הפעילויות לפי צוות

Use a small chart/statistics icon beside the heading.

Use the actual accepted CloudVision explanatory wording from the current product for the subtitle. Its meaning must remain that activity type/category is AI-derived and is not a ServiceNow source field.

Do not invent a new source claim.

Chart architecture:
- horizontal stacked bar chart
- one row/bar per team
- categories stacked across each team
- horizontal numeric axis
- legend aligned on the right side of the card in RTL

Render the real accepted CloudVision Change category set and real returned categories.

Do not remove accepted categories simply because the screenshot shows only a subset.

Use the project's actual category taxonomy from Phase 15.1.

Legend uses colored circular markers and category labels.

# 10. CARD / SURFACE TREATMENT

Match the screenshot:
- very light blue/gray page background
- white dashboard cards
- soft pale-blue shadow
- subtle borders
- medium rounded corners
- dense enterprise spacing
- large cards clearly separated by gutters
- no dark page background
- no glass panels
- no excessive gradients inside cards

The header may retain its approved blue gradient.

# 11. TYPOGRAPHY

Match the screenshot hierarchy closely.

Page title:
- large
- bold
- deep navy

Section titles:
- bold navy
- compact

Subtitles:
- muted medium blue

Chart labels:
- dark/navy
- smaller than section text

Table content:
- compact
- readable
- blue ServiceNow links
- red exceptions/delays

Do not make the dashboard oversized.
The reference is intentionally data-dense.

# 12. SPACING / PROPORTIONS

Critical visual-parity requirement.

Desktop proportions should closely match the screenshot:
- modest page outer margin
- title/filter row is shallow
- lifecycle card is wide and relatively short
- analytics cards dominate the middle of the viewport
- charts occupy roughly the upper half of each analytics card
- tables occupy the lower half
- bottom stacked-chart card is shallower than analytics row
- gutters are consistent

Do not increase whitespace just to make it feel modern.

# 13. CHART BEHAVIOR

Reuse the existing chart library.

Match:
- bar orientation
- bar thickness
- grid appearance
- axis placement
- value labels
- legend geometry
- chart margins

Charts must resize without clipping Hebrew labels.

Use real data.

If no data, render the accepted empty state, not fake bars.

# 14. SERVICENOW LINKS

Change record numbers must remain clickable ServiceNow links.

Style like screenshot:
- blue
- underlined
- clearly actionable

Do not expose credentials/auth data in URLs.

# 15. RTL DETAILS

The desktop page must be intentionally RTL.

Verify:
- page title alignment
- filter order
- table column direction
- chart labels
- lifecycle direction
- icon placement
- card heading alignment
- legend order
- ServiceNow links
- dropdown chevrons

# 16. RESPONSIVE FALLBACK

Primary acceptance target is the desktop screenshot.

At narrower widths:
- analytics cards may stack
- filter controls may wrap
- lifecycle strip may simplify safely
- tables may horizontally scroll

Do not change desktop architecture to optimize mobile.

# 17. MUST NOT BE PRESENT

Do not display:
- (חדשות)
- raw Asia/Jerusalem
- fake statistics
- placeholder demo records
- duplicated dashboard sections
- a separate alternate Changes layout
- create/edit ServiceNow controls
- backend debug information
- developer-only labels

# 18. VISUAL VERIFICATION IS REQUIRED

This task is not accepted from DOM tests alone.

Actually inspect the rendered page in a browser.

Use whatever browser/manual screenshot capability is already available without adding heavyweight dependencies.

At minimum verify rendered desktop at approximately the same aspect ratio as the reference.

Compare directly against:
visual-references/page-changes.png

Inspect:
- header
- title
- filter card
- lifecycle strip
- analytics-card proportions
- chart heights
- table density
- bottom chart
- RTL
- spacing
- clipping/overflow

If automated browser inspection is genuinely unavailable, start the development server and provide exact manual verification steps, but do not claim pixel parity that was not visually inspected.

# 19. TESTS

Run frontend validation:
- Vitest
- TypeScript
- ESLint
- production build
- git diff --check

Add/update focused tests protecting:
- פעילויות title
- filter labels
- lifecycle labels
- לא הועבר למנכ״ל
- no (חדשות)
- no raw Asia/Jerusalem
- Top Overrun title
- Top Delay title
- ServiceNow links
- bottom activity-type title
- real data/no hard-coded screenshot rows

Do not add brittle pixel snapshots as the only proof.

# 20. SCOPE BOUNDARY

This is a focused visual remediation between Phase 15.7 and Phase 15.8.

Do NOT start:
- Phase 15.8
- Phase 16
- Phase 21

Do not modify unrelated pages unless a shared primitive must change to reproduce the screenshot.

If a shared primitive changes, verify AI, Tickets, and Knowledge Management are not visually regressed.

# 21. COMMIT / PUSH

After implementation and validation:
1. inspect final diff
2. confirm Changes-page visual parity scope only
3. confirm no backend/source-of-truth changes
4. run frontend validation
5. perform real rendered-page visual comparison
6. commit
7. push
8. confirm HEAD == origin/main
9. confirm tracked worktree clean

Suggested commit:
fix: match changes dashboard visual reference

# REQUIRED FINAL REPORT

Return:

# CLOUDVISION CHANGES VISUAL PARITY REPORT

## Repository
- previous HEAD
- new HEAD
- origin/main
- worktree

## Reference
- visual reference used
- rendered page inspected: yes/no
- viewport used

## Header / title / filters
Explain exact parity work.

## Lifecycle strip
- geometry
- stage ordering
- labels
- colors
- counts/data source

## Overrun card
- chart
- Top Overrun table
- ServiceNow links
- real-data behavior

## Delay card
- chart
- Top Delay table
- dates/durations
- real-data behavior

## Activity type card
- stacked chart
- taxonomy
- legend
- real-data behavior

## Visual parity
Describe any remaining intentional differences from the reference and why.

## RTL / responsive
Describe desktop parity and fallback behavior.

## Data integrity
Confirm:
- no fake screenshot values
- no query/data semantic changes
- no backend source-of-truth changes
- no raw timezone UI
- no forbidden (חדשות)

## Tests
Exact commands/results.

## Boundaries
PASS/FAIL:
- no Phase 15.8
- no Phase 16
- no ServiceNow write behavior
- no backend semantic changes
- existing accepted architecture preserved

## Final status

End exactly:

CLOUDVISION CHANGES VISUAL PARITY COMPLETE — READY FOR PHASE 15.8
