# Phase 20 --- DCI Topology and Statistics Page

## Claude Execution Prompt --- Production / Deep UI Implementation Run

You are implementing **Phase 20 --- DCI Topology and Statistics Page**
for CloudVision.

Repository root:

``` text
C:\VSCode Projects\CloudVision
```

This is a production implementation task.

Do not treat it as a visual mockup.

Do not build the page from hard-coded demo data.

Read the complete Phase 20 specification before changing code:

``` text
PHASE_20_DCI_TOPOLOGY.implementation.md
```

Also read the current repository versions of:

``` text
PROJECT_SPEC.md
PHASES.md
DATA_DICTIONARY.md
DATABASE_MODEL.md
PHASE_19_DCI_GRAFANA.implementation.md
```

Read the accepted Phase 19 implementation/API code itself.

The owner will attach two images:

``` text
C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_OVERVIEW.png
C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_PAIR_DETAIL.png
```

Study both before editing the DCI frontend.

They are the primary visual/interaction references.

Their visible site names, line names, counts, metrics, and statuses are
demo content only.

------------------------------------------------------------------------

# 1. Operating mode

Work in this order:

``` text
inspect repository
→ inspect accepted Phase 19 contract
→ inspect both reference images
→ inspect existing CloudVision UI patterns
→ report implementation map
→ implement
→ run targeted tests
→ run full applicable quality gates
→ perform browser/live acceptance
→ compare against references
→ report exact evidence
```

Do not start with a speculative rewrite.

Do not commit.

Do not push.

Do not reset, clean, or discard unrelated owner work.

------------------------------------------------------------------------

# 2. Phase-order gate

Phase 20 may begin only when:

-   Phase 18 is accepted;
-   Phase 19 is accepted;
-   the Phase 19 DCI APIs exist;
-   the Phase 19 DCI APIs are tested;
-   current topology/pair/history data can be consumed without direct
    browser Grafana access.

Before editing, report:

``` text
current branch
current HEAD
git status --short
Phase 19 acceptance/base evidence
actual DCI API routes
actual DCI API schemas
existing /dci route/placeholder
existing shared shell
existing time filter
existing query/fetch library
existing chart library/components
existing drawer/dialog primitive
existing RTL/design-token patterns
```

If Phase 19 is absent or incomplete, **STOP**.

Do not mock the missing backend and claim Phase 20 complete.

------------------------------------------------------------------------

# 3. Source authority

Phase 20 consumes Phase 19.

The browser must not query Grafana directly.

The browser must not receive a Grafana token.

The frontend must not understand:

-   Grafana panel IDs;
-   datasource query syntax;
-   raw Grafana frame structure;
-   source-specific status labels;
-   source-specific line-family labels.

If current code attempts direct Grafana access, do not preserve that as
the final architecture.

Use the accepted CloudVision DCI backend.

------------------------------------------------------------------------

# 4. Product invariant

The frontend may know:

``` text
expected current site count = 4
```

It may not know in advance:

``` text
site names
site IDs/keys
site geography
pair relationships
pair count
line names
line keys
line count
DATA/OOB composition
pair health
line health
capacity
throughput
utilization
latency
outage count
```

All of those come from Phase 19.

Changing all four site names and every line name must not require a
production code change.

------------------------------------------------------------------------

# 5. Critical sparse-topology rule

Four sites do not mean six connections.

A pair is rendered only when Phase 19 returns a real pair backed by one
or more DCI lines.

For a zero-line relationship:

``` text
NO path
NO aggregate tile
NO red placeholder
NO gray placeholder
NO "0 lines" connection
```

Absence is not DOWN.

Absence is not UNKNOWN.

Add tests proving this.

This is release-blocking.

------------------------------------------------------------------------

# 6. Multiple lines per pair

A connected pair may contain several real circuits.

The topology shows:

``` text
one aggregate relationship path
one aggregate pair tile
```

The selected-pair drawer shows:

``` text
every individual real line
```

Do not collapse physical circuits by display name.

Use stable Phase 19 identities.

------------------------------------------------------------------------

# 7. Study the reference images

Before frontend changes, inspect both attached images.

## Reference A --- overview

Reproduce its product hierarchy:

-   existing CloudVision dark-blue global header/nav;
-   bright/light page;
-   Hebrew RTL;
-   compact controls;
-   very large topology;
-   four site cards;
-   only real pair connections;
-   one aggregate tile per real pair;
-   full-tile status color;
-   compact pair facts;
-   historical charts below;
-   no old KPI strip;
-   no DCI health/summary/alerts side rail.

## Reference B --- selected pair

Reproduce its interaction:

-   selected pair remains in topology context;
-   selected tile/path is emphasized;
-   professional drawer opens on the **physical right**;
-   topology remains visible;
-   dynamic pair heading;
-   DATA section;
-   OOB section;
-   every line shown individually;
-   UP/DOWN/UNKNOWN visually distinct;
-   source-backed measurements where available.

Do not copy demo values.

------------------------------------------------------------------------

# 8. Removed UI --- do not restore

The owner explicitly removed:

``` text
קיבולת כוללת
ניצול ממוצע
אתרים פעילים
קישורים פעילים
זמן השהייה ממוצע (DCI)
בריאות DCI
סיכום קישורים
התראות פעילות
```

Do not:

-   render them;
-   rename them;
-   recreate them as another KPI row;
-   recreate them as permanent right-rail cards.

Use the reclaimed space for the topology.

Historical charts below the topology remain required/valid.

------------------------------------------------------------------------

# 9. Preserve CloudVision design language

This page is not a Grafana clone.

Reuse the actual application:

-   shared shell;
-   dark-blue top navigation;
-   bright content surface;
-   Hebrew RTL;
-   existing typography;
-   existing spacing;
-   existing card radii;
-   existing borders/shadows;
-   existing buttons;
-   existing semantic colors;
-   existing loading/error patterns.

Do not introduce a second design system.

Do not return to an old dark-mode DCI concept.

------------------------------------------------------------------------

# 10. Inspect before adding dependencies

Before adding any frontend package, inspect current dependencies.

For four site cards, do not automatically add a large graph-layout
library.

Prefer existing capabilities.

A deterministic combination of:

``` text
HTML site cards
SVG connection paths
HTML pair-tile buttons
normalized geometry
```

is likely sufficient unless the repository/reference proves otherwise.

Likewise, reuse the existing chart library and drawer primitive.

Any new dependency requires a concrete justification in the final
report.

------------------------------------------------------------------------

# 11. Topology slot model

Use four stable visual slots.

Do not assign slots by guessed geography.

Determine a stable assignment policy:

1.  backend order only if contractually stable;
2.  otherwise stable site key order.

Document it.

A display-name change with the same stable site identity should not
randomly move the site.

------------------------------------------------------------------------

# 12. Geometry model

Do not scatter magic coordinates through JSX.

Create a dedicated geometry module/selector.

Use a normalized or otherwise deterministic coordinate model.

It should define:

``` text
four site anchors
six possible slot-pair path templates
six possible tile anchors
diagonal collision offsets
```

Important:

Six geometry templates are allowed.

Six **data connections** are not assumed.

Render a template only when a real API pair occupies those slots.

------------------------------------------------------------------------

# 13. All-six-pair robustness

Even though the topology may be sparse, test the densest valid case:

``` text
all 6 unordered pairs exist
```

Requirements:

-   all six tiles remain visible;
-   tiles do not overlap;
-   site cards remain readable;
-   diagonal pair tiles do not occupy the same point;
-   every tile remains clickable;
-   selection is unambiguous.

Do not "solve" density by dropping real pairs.

------------------------------------------------------------------------

# 14. Aggregate pair tile

Use a semantic interactive control.

At minimum show:

``` text
pair status text
dynamic line count
throughput if source-backed/available
latency if source-backed/available
```

Do not display unavailable as zero.

Do not overcrowd the tile.

The tile must remain a quick operational summary.

------------------------------------------------------------------------

# 15. Whole-tile health

The entire aggregate tile communicates Phase 19 state:

``` text
HEALTHY  -> green
PARTIAL  -> yellow
CRITICAL -> red
UNKNOWN  -> gray/neutral
```

Do not use a tiny dot as the primary status cue.

Use existing semantic design tokens.

Do not hard-code arbitrary color hex values until you inspect the
current design system.

Status must also be communicated by text/ARIA.

------------------------------------------------------------------------

# 16. Never recompute pair health in React

Use the backend state exactly.

Do not implement a second algorithm such as:

``` ts
if (downCount > 0) ...
```

for pair health.

Phase 19 already owns the business rule.

Frontend may map:

``` text
HEALTHY -> label/style
PARTIAL -> label/style
CRITICAL -> label/style
UNKNOWN -> label/style
```

but must not decide which state applies.

------------------------------------------------------------------------

# 17. Pair-health meaning for verification

Use this only to understand expected backend values:

``` text
HEALTHY
  every existing current line is UP

PARTIAL
  mixed UP/DOWN while every present family retains surviving UP capacity

CRITICAL
  all lines down
  OR all existing DATA down
  OR all existing OOB down

UNKNOWN
  current status evidence is stale/missing/ambiguous
```

A family with zero lines is ABSENT, not DOWN.

A pair with zero lines is absent, not UNKNOWN.

------------------------------------------------------------------------

# 18. Site cards

Render dynamic site names.

Do not parse site names for:

-   city;
-   geography;
-   region;
-   slot.

Support:

-   Hebrew;
-   English;
-   mixed-direction text;
-   long names;
-   punctuation.

Use `dir="auto"` or the project's accepted bidi-safe pattern for
technical names.

Do not reverse technical identifiers manually.

------------------------------------------------------------------------

# 19. Decorative map/background

If the reference contains a map/world background, treat it as decorative
unless the accepted API provides real coordinates and the product
explicitly uses them.

Do not infer coordinates from names.

Do not imply geographic precision that the data does not contain.

------------------------------------------------------------------------

# 20. Connection paths

Render one aggregate path per real pair.

Paths are visual context.

The aggregate tile is the primary interaction target.

Do not require users to click a thin SVG stroke.

If both diagonal pairs exist, route them deterministically so they
remain distinguishable and their tiles do not overlap.

------------------------------------------------------------------------

# 21. Pair selection state

Selection must use stable pair ID.

On tile activation:

``` text
select pair
highlight tile/path
open drawer
load pair detail
preserve filters
preserve historical range
```

Selected state must not erase health color.

Use an additional outline/focus/elevation treatment.

------------------------------------------------------------------------

# 22. Right-side drawer

On desktop, the drawer must open on the **physical right side**,
matching the reference.

Because the app is RTL, verify this in the browser.

Do not assume CSS logical `inline-end` means physical right.

Use the existing drawer/sheet primitive if possible.

The topology must remain visible enough to preserve context.

------------------------------------------------------------------------

# 23. Drawer header

Use dynamic names.

A suitable Hebrew heading is conceptually:

``` text
קווי DCI בין {siteA} ל-{siteB}
```

Show compact source-backed pair facts where available:

``` text
pair state
total lines
DATA count
OOB count
throughput
latency
freshness
```

Do not turn the drawer into the removed KPI dashboard.

------------------------------------------------------------------------

# 24. DATA/OOB grouping

Render separate sections:

``` text
קווי DATA
קווי OOB
```

Use the API family field.

Do not classify by parsing the line name.

If one family is absent:

-   omit it; or
-   show a truthful concise empty state.

Do not treat absent as DOWN.

------------------------------------------------------------------------

# 25. Line rows

Every real line must appear.

At minimum:

``` text
display name
family
UP/DOWN/UNKNOWN
```

When Phase 19 provides them, also show:

``` text
capacity
throughput/traffic
utilization
latency
last state change
last observation
freshness
```

Do not fabricate unsupported values.

------------------------------------------------------------------------

# 26. Line state

Use:

``` text
UP      -> green treatment
DOWN    -> red treatment
UNKNOWN -> gray/neutral treatment
```

Do not use color alone.

Do not display stale old UP as green current state.

Follow the effective Phase 19 state/freshness contract.

------------------------------------------------------------------------

# 27. Missing metric vs zero

This is mandatory.

``` text
value = 0
```

is a real source value.

``` text
value = null / unavailable
```

means no trustworthy value exists.

Do not render null as:

``` text
0 Mbps
0 ms
0%
```

Use a consistent unavailable presentation.

------------------------------------------------------------------------

# 28. Centralize measurement formatting

Create/reuse one measurement formatter.

Do not repeat unit logic in:

-   pair tile;
-   drawer;
-   chart tooltip.

Respect API units.

Do not guess whether a number is:

``` text
bps
Mbps
Gbps
ms
seconds
%
```

If Phase 19 returns a typed measurement object, preserve it.

------------------------------------------------------------------------

# 29. Current vs historical semantics

Current topology and pair detail represent:

``` text
latest trustworthy operational state
```

Historical charts represent:

``` text
selected shared time range
```

Do not make the historical range redefine "current."

Changing "Last week" must not make topology display the last state from
last week unless a separate historical-topology feature is explicitly
added.

------------------------------------------------------------------------

# 30. Shared time filter

Reuse Phase 12.

Do not create another date-range component.

Use the accepted contract:

``` json
{
  "from": "ISO-8601",
  "to": "ISO-8601",
  "timezone": "IANA timezone"
}
```

with:

``` text
from <= timestamp < to
```

Use application timezone, not browser timezone.

------------------------------------------------------------------------

# 31. Filters

Inspect current design and Phase 19 metadata.

Possible compact filters include:

``` text
site
pair/peer
DATA/OOB
status
```

Only implement controls that have clear source-backed semantics.

Options must be dynamic.

Do not hard-code site or line values.

Document exactly which page surfaces each filter affects.

------------------------------------------------------------------------

# 32. Query/state architecture

Use the repository's accepted server-state solution.

If TanStack React Query is current, reuse it.

A clean separation is conceptually:

``` text
topology query
selected pair-detail query
historical query
```

Do not create one giant request hook with unrelated invalidation
behavior unless the existing API requires it.

------------------------------------------------------------------------

# 33. Frontend cache vs monitoring freshness

Do not confuse:

``` text
query cache freshness
```

with:

``` text
DCI monitoring freshness
```

The backend may return data that is network-fresh but operationally
stale.

Render the backend freshness truth.

------------------------------------------------------------------------

# 34. Refresh

Manual refresh should:

-   refresh current topology;
-   preserve filters;
-   preserve time range;
-   preserve selected pair if still present;
-   refresh selected detail when appropriate;
-   not flash fake green;
-   not reset the entire page.

If auto-refresh already exists as an accepted app pattern, integrate
carefully.

Do not create many independent polling timers.

------------------------------------------------------------------------

# 35. Selected pair disappears

Explicitly implement this.

If the selected pair is absent after a successful current-topology
refresh:

-   stop presenting it as current;
-   close/transition the drawer;
-   restore focus safely;
-   optionally explain that the pair is no longer in current topology;
-   keep historical range intact.

Do not convert disappearance to DOWN.

------------------------------------------------------------------------

# 36. Request race handling

Test:

``` text
select A
select B
A response returns after B
```

Drawer must show B.

Use stable query keys and selected identity.

Do not let stale responses overwrite current selection.

Test rapid time-range changes similarly.

------------------------------------------------------------------------

# 37. Loading states

Loading must be neutral.

Do not show fake green/red status while waiting.

Use existing skeletons/placeholders.

Keep layout stable.

Drawer loading should be local.

Chart loading should be local.

------------------------------------------------------------------------

# 38. Source failure

If the backend reports source failure/stale projection:

-   preserve returned last-known topology only if explicitly marked
    stale;
-   show stale/UNKNOWN;
-   show safe source-state messaging;
-   allow retry;
-   keep the rest of CloudVision usable.

Do not render source failure as "there are no DCI links."

------------------------------------------------------------------------

# 39. Four-site mismatch

If Phase 19 reports fewer/more than four active sites:

-   do not invent a fourth;
-   do not silently hide extras;
-   do not claim normal topology.

Show the accepted configuration/source error state.

If API supplies stale previous topology, present it honestly.

------------------------------------------------------------------------

# 40. Zero-pair state

Four sites with zero real pairs is a valid UI state to handle.

Render site cards if supplied.

Render no paths.

Render no pair tiles.

Show a clear empty topology explanation.

Do not make the page red unless the backend explicitly provides a
critical source condition.

------------------------------------------------------------------------

# 41. Historical charts

Below the topology, render validated source-backed historical views.

Core project families:

``` text
throughput/traffic
utilization
latency
```

Historical outage/failure view is also valid when Phase 19 exposes
source-backed transition/outage data.

The real production Grafana may expose more metrics.

Do not automatically mirror every Grafana panel.

------------------------------------------------------------------------

# 42. Reuse chart components

Inspect existing CloudVision dashboards.

Reuse the existing chart library and chart-card patterns.

Do not add another chart library without evidence.

Charts must match the rest of CloudVision.

------------------------------------------------------------------------

# 43. Chart data must come from Phase 19

No browser Grafana request.

No browser-side raw-history aggregation over an unbounded dataset.

Use bounded/downsampled Phase 19 history APIs.

If Phase 19 exposes presentation-ready series, consume them directly.

------------------------------------------------------------------------

# 44. Throughput semantics

Do not decide in React whether to:

-   sum directions;
-   average links;
-   take max;
-   convert pair values.

Use Phase 19's normalized semantics.

Only format and render.

------------------------------------------------------------------------

# 45. Utilization semantics

Do not derive utilization from traffic/capacity unless the accepted
Phase 19 API explicitly delegates that formula, which is not preferred.

Render source-backed normalized utilization.

If unavailable, show unavailable or omit according to final design.

------------------------------------------------------------------------

# 46. Latency semantics

Do not rename:

``` text
max
p95
p99
source aggregate
```

to "average latency."

Use the API's real label/semantics.

------------------------------------------------------------------------

# 47. Additional production Grafana metrics

Keep chart architecture extensible.

A new validated metric should be addable through a small typed
presentation definition rather than a rewrite.

Do not create a generic Grafana-panel renderer.

Phase 20 should remain independent of panel IDs.

------------------------------------------------------------------------

# 48. Chart states

For each chart distinguish:

``` text
loading
populated
no points in selected range
metric unavailable
request failed
```

Do not show an unexplained blank chart.

------------------------------------------------------------------------

# 49. Chart timezone

Tooltip and axis time must follow the configured application
timezone/shared time contract.

Do not silently use browser locale timezone.

Reuse existing time-format helpers.

------------------------------------------------------------------------

# 50. Conceptual frontend contract

Adapt to the actual Phase 19 schema.

A conceptual model may include:

``` ts
DciTopologySnapshot
DciSite
DciPairSummary
DciPairDetail
DciLineDetail
Measurement
DciHistoricalSeries
```

Do not duplicate enums loosely across many files.

Reuse generated/shared types if present.

------------------------------------------------------------------------

# 51. Frontend adapter limits

A small presentation adapter may:

-   create lookup maps;
-   assign site slots;
-   group already-classified lines;
-   format optional values;
-   sort display rows.

It must not:

-   invent pairs;
-   invent health;
-   infer DATA/OOB;
-   infer freshness;
-   convert null to zero.

------------------------------------------------------------------------

# 52. API consistency checks

Make impossible API states visible in tests.

Examples:

``` text
pair lineCount = 0
pair references missing site
duplicate unordered pair
duplicate pair ID
dataCount + oobCount != total
pair detail count != pair summary count
unsupported line family
```

Do not silently repair contradictory operational data in the UI.

------------------------------------------------------------------------

# 53. Suggested component architecture

Follow repository conventions, but a good decomposition is:

``` text
DciPage
DciToolbar
DciSourceStateBanner
DciTopologyPanel
DciSiteCard
DciConnectionLayer
DciPairTile
DciPairDrawer
DciPairHeader
DciLineFamilySection
DciLineRow
DciHistorySection
DciMetricChart
```

Supporting modules:

``` text
dciApi
dciQueries
dciTypes
dciTopologyGeometry
dciPresentationSelectors
dciFormatters
dciStatusLabels
```

Do not force these exact names if current feature structure differs.

------------------------------------------------------------------------

# 54. Component boundaries

Keep geometry out of page orchestration.

Keep API code out of visual components.

Keep pair-health logic out of frontend entirely.

Keep chart metric definitions out of the topology renderer.

Keep drawer local state from resetting shared time state.

------------------------------------------------------------------------

# 55. RTL and bidi

Test:

-   Hebrew page labels;
-   English site names;
-   mixed Hebrew/English names;
-   English circuit IDs;
-   numeric units;
-   chart legends;
-   tooltips;
-   drawer.

Use bidi isolation/`dir="auto"` for technical identifiers where
appropriate.

Do not manually reverse strings.

------------------------------------------------------------------------

# 56. Physical-right drawer in RTL

This deserves a dedicated browser check.

The requirement is:

``` text
physical right side
```

not merely logical "end."

Verify actual rendered side at runtime.

If the existing drawer component mirrors automatically under RTL,
configure it intentionally.

------------------------------------------------------------------------

# 57. Accessibility

Pair tiles:

-   keyboard reachable;
-   real button preferred;
-   Enter/Space;
-   visible focus;
-   accessible state text;
-   `aria-expanded` when appropriate.

Drawer:

-   accessible name;
-   Escape;
-   focus management;
-   focus restoration;
-   close button.

Status:

-   never color-only.

Charts:

-   title/unit/range;
-   existing accessible chart pattern.

------------------------------------------------------------------------

# 58. Responsive behavior

Desktop is primary.

Test:

``` text
wide desktop
normal desktop
narrow desktop + drawer
tablet
mobile
```

Desktop:

-   topology dominant;
-   right drawer;
-   charts below.

Tablet:

-   topology still readable;
-   drawer may overlay.

Mobile:

-   do not break;
-   bounded scroll/pan is acceptable;
-   pair detail may become full-width sheet.

Do not replace topology with KPI cards.

------------------------------------------------------------------------

# 59. Visual collision testing

Explicitly test:

-   long site names;
-   all six pairs;
-   both diagonals;
-   selected tile;
-   drawer open;
-   smaller topology width;
-   long pair labels if any;
-   focus outlines.

No real pair may be hidden because geometry is inconvenient.

------------------------------------------------------------------------

# 60. Z-index discipline

Use existing layer tokens if present.

Avoid arbitrary giant z-index values.

Maintain clear ordering:

``` text
background
paths
pair tiles
site cards
selection/focus
drawer
global overlays
```

------------------------------------------------------------------------

# 61. Performance

Avoid:

-   one request per tile;
-   one request per line;
-   direct Grafana fan-out;
-   unbounded history;
-   geometry recomputation from unrelated state;
-   duplicate timers.

Prefer:

``` text
one topology snapshot
pair detail on demand
bounded history query
stable query keys
memoized geometry where useful
```

------------------------------------------------------------------------

# 62. Render stability

During refresh:

-   site cards should not randomly move;
-   selected pair should not disappear unless data says it disappeared;
-   charts should not reorder;
-   topology should not collapse to zero height;
-   filters should not reset.

Use previous query data only in a way that preserves explicit
stale/source semantics.

------------------------------------------------------------------------

# 63. Tests --- topology identity

Add tests for:

-   four arbitrary site names;
-   arbitrary stable keys;
-   long names;
-   Hebrew;
-   English;
-   mixed direction;
-   display-name change with stable identity;
-   deterministic slot assignment.

------------------------------------------------------------------------

# 64. Tests --- sparse topology

For four sites test:

``` text
0 real pairs
1 real pair
2 real pairs
3 real pairs
4 real pairs
5 real pairs
6 real pairs
```

Assert:

-   rendered tile count equals API pair count;
-   missing pair produces no path/tile;
-   no synthetic full mesh.

------------------------------------------------------------------------

# 65. Tests --- geometry

Test all six slot-pair templates.

Test both diagonals together.

Test all six pairs.

Test container resize.

If drawer shifts content, test geometry after drawer open.

Assert no invalid coordinates.

If the repo already supports screenshot/visual regression testing, add
focused visual coverage.

Do not add a heavy visual-testing stack solely for this phase without
justification.

------------------------------------------------------------------------

# 66. Tests --- pair states

Test tiles for:

``` text
HEALTHY
PARTIAL
CRITICAL
UNKNOWN
```

Assert:

-   full-tile semantic class/token;
-   visible status text;
-   accessible state;
-   selection does not erase state.

------------------------------------------------------------------------

# 67. Tests --- missing metrics

Test:

``` text
throughput = null
throughput = 0
latency = null
latency = 0 if valid
```

Assert null and zero render differently.

------------------------------------------------------------------------

# 68. Tests --- drawer

Test:

-   open;
-   close button;
-   Escape;
-   focus return;
-   loading;
-   error;
-   retry;
-   dynamic heading;
-   DATA only;
-   OOB only;
-   both families;
-   many lines;
-   unknown line;
-   stale line;
-   unavailable metrics.

------------------------------------------------------------------------

# 69. Tests --- race conditions

Test:

``` text
A selected
B selected
A resolves last
```

B must remain visible.

Test selected pair disappearing after topology refresh.

Test invalid/deep-linked pair ID if URL-backed.

------------------------------------------------------------------------

# 70. Tests --- history

For every implemented chart family:

-   correct range request;
-   correct timezone;
-   populated;
-   empty;
-   unavailable;
-   error;
-   units;
-   multiple series;
-   long legend labels.

Current topology query must not change meaning when range changes.

------------------------------------------------------------------------

# 71. Tests --- source/error states

Test:

-   source unavailable;
-   stale source;
-   site-count mismatch;
-   zero real pairs;
-   pair detail inconsistency;
-   history unavailable while topology works.

Do not collapse them into one generic empty state.

------------------------------------------------------------------------

# 72. Tests --- accessibility

Use current tooling.

Cover:

-   pair button role;
-   keyboard activation;
-   state text;
-   drawer accessible name;
-   Escape;
-   focus restore;
-   color-independent labels.

------------------------------------------------------------------------

# 73. No-demo-constant search

Before completion, search production code for demo/reference literals.

Any demo-specific occurrence must be limited to:

-   test fixtures;
-   docs;
-   explicit demo data.

Production code must not depend on:

``` text
TLV-DC1
HFA-DC1
DC1
DC2
DATA-01
OOB-01
```

or any other reference-specific identity.

------------------------------------------------------------------------

# 74. Live/browser acceptance

If the environment supports running the app, perform real browser
acceptance against the accepted Phase 19 backend.

Do not call Grafana directly.

Verify:

-   default page;
-   sparse topology;
-   selected pair;
-   drawer;
-   DATA/OOB;
-   refresh;
-   time range;
-   charts;
-   stale/error state where reproducible;
-   keyboard;
-   narrower viewport.

------------------------------------------------------------------------

# 75. Acceptance scenario --- missing pair

Find or fixture two sites with no real relationship.

Expected:

``` text
site cards exist
no path
no tile
no red
no gray
```

This is release-blocking.

------------------------------------------------------------------------

# 76. Acceptance scenario --- multiple lines

For a pair with multiple circuits:

-   one aggregate tile;
-   dynamic line count;
-   drawer shows every circuit;
-   family grouping correct.

------------------------------------------------------------------------

# 77. Acceptance scenario --- healthy

Backend returns `HEALTHY`.

Expected:

-   whole tile healthy treatment;
-   text says healthy;
-   drawer line states agree with API.

Do not independently prove/recompute health in UI.

------------------------------------------------------------------------

# 78. Acceptance scenario --- partial

Backend returns `PARTIAL`.

Expected:

-   whole tile yellow/degraded treatment;
-   text;
-   exact down/up lines visible in drawer.

------------------------------------------------------------------------

# 79. Acceptance scenario --- critical family outage

Backend returns `CRITICAL` because all DATA or all OOB lines are down.

Expected:

-   whole tile red;
-   affected family obvious in drawer;
-   surviving other family still shown accurately.

------------------------------------------------------------------------

# 80. Acceptance scenario --- unknown/stale

Backend returns `UNKNOWN`/stale.

Expected:

-   gray/neutral;
-   stale/unknown wording;
-   no green;
-   no automatic red.

------------------------------------------------------------------------

# 81. Acceptance scenario --- drawer

Click a pair.

Expected:

-   selected state;
-   topology stays visible;
-   drawer opens on physical right;
-   dynamic site names;
-   all lines;
-   DATA/OOB split;
-   close/Escape;
-   focus restoration.

------------------------------------------------------------------------

# 82. Acceptance scenario --- historical range

Change shared range.

Expected:

-   history request changes;
-   charts update;
-   current topology remains current;
-   selected pair remains selected if still valid.

------------------------------------------------------------------------

# 83. Visual acceptance against Reference A

Compare:

-   bright theme;
-   CloudVision shell;
-   topology size;
-   site-card placement;
-   sparse connections;
-   aggregate tile placement;
-   whole-tile health;
-   chart placement;
-   absence of removed KPI/right rail.

Do not compare demo text values as requirements.

------------------------------------------------------------------------

# 84. Visual acceptance against Reference B

Compare:

-   selected topology context;
-   right drawer;
-   pair heading;
-   pair summary density;
-   DATA/OOB grouping;
-   line-row density;
-   line status treatment;
-   topology remains visible.

Document deliberate differences caused by existing real application
primitives.

------------------------------------------------------------------------

# 85. Quality gates

Use repository-native commands.

Run and record exact output for:

``` text
targeted DCI frontend tests
full applicable frontend test suite
TypeScript typecheck
ESLint
Prettier/format check
production Vite build
git diff --check
```

Also run relevant Phase 19/API regressions if that is normal project
practice.

Do not report "all green" without exact evidence.

------------------------------------------------------------------------

# 86. Build verification

A passing unit suite is not enough.

The production frontend build must succeed.

Check for:

-   TypeScript errors;
-   unresolved imports;
-   bundle-time environment mistakes;
-   accidental browser Grafana credential;
-   new dependency issues.

------------------------------------------------------------------------

# 87. Security verification

Confirm:

-   browser calls only CloudVision backend for DCI;
-   no Grafana token in source;
-   no Grafana token in bundle;
-   no Grafana token in API fixture/snapshot;
-   no direct credentialed Grafana URL;
-   errors do not expose secret-bearing details.

Do not print a real secret while checking.

------------------------------------------------------------------------

# 88. Git safety

Do not:

``` text
git clean
git reset --hard
git checkout -- unrelated-file
git commit
git push
git rebase
```

unless the owner separately and explicitly authorizes publication.

Do not discard unrelated working-tree changes.

At the end report:

``` text
git status --short
git diff --stat
git diff --check
```

------------------------------------------------------------------------

# 89. Out of scope

Do not implement:

-   Grafana ingestion;
-   Grafana authentication;
-   new DCI persistence;
-   pair-health backend logic;
-   direct browser Grafana queries;
-   WhatsApp-derived DCI state;
-   ServiceNow-derived DCI state;
-   AI interpretation of DCI health;
-   Phase 21 Cloud Teams;
-   unrelated dashboard redesigns;
-   removed KPI cards;
-   generic network-monitoring features not required by the
    references/API.

------------------------------------------------------------------------

# 90. Required final report format

Your final report must use these sections.

## 1. Base verification

Report:

``` text
branch
HEAD
Phase 19 acceptance evidence
initial git status
```

## 2. Existing UI infrastructure reused

Report:

-   shell;
-   route;
-   time filter;
-   query library;
-   chart library;
-   drawer/dialog primitive;
-   design tokens;
-   RTL helpers.

## 3. Phase 19 contract consumed

Report actual:

-   topology endpoint;
-   pair-detail endpoint;
-   history endpoint;
-   response types;
-   state enums;
-   freshness fields;
-   measurement shape.

## 4. Implemented component architecture

List files/components and responsibilities.

## 5. Topology geometry

Explain:

-   site slot assignment;
-   geometry model;
-   pair-path rendering;
-   diagonal handling;
-   all-six-pair handling;
-   responsive behavior.

## 6. Sparse-topology proof

Prove:

-   zero-line pair absent;
-   no full-mesh generator;
-   rendered pair count equals API pair count;
-   multiple lines per pair preserved in detail.

## 7. Pair tile behavior

Report:

-   whole-tile health mapping;
-   text/ARIA;
-   dynamic line count;
-   optional measurements;
-   selection treatment.

## 8. Pair drawer

Report:

-   physical right-side behavior;
-   dynamic heading;
-   DATA/OOB sections;
-   line fields;
-   missing metrics;
-   loading/error;
-   close/Escape/focus.

## 9. Historical charts

Report only metrics actually implemented.

For each:

``` text
metric
API source
unit
range behavior
empty/unavailable behavior
```

## 10. Current vs history semantics

Explicitly prove that historical range does not redefine current
topology.

## 11. Resilience

Report behavior for:

-   loading;
-   source failure;
-   stale source;
-   four-site mismatch;
-   zero pairs;
-   selected pair disappears;
-   pair detail failure;
-   history failure.

## 12. Accessibility/RTL

Report:

-   keyboard;
-   focus;
-   status text;
-   physical-right drawer;
-   bidi technical names;
-   responsive viewports.

## 13. Tests and quality gates

Report exact commands and counts/results for:

-   targeted tests;
-   full frontend tests;
-   typecheck;
-   lint;
-   format;
-   build;
-   relevant backend/API regression;
-   `git diff --check`.

## 14. Visual acceptance

Compare implementation with both attached references.

List deliberate differences.

## 15. Security

Confirm:

``` text
no Grafana token in frontend
no direct browser Grafana access
no secret in bundle
```

## 16. Files changed

List Phase 20 files only and identify any pre-existing unrelated
modified files separately.

## 17. Remaining risks

List only real unresolved items.

Do not hide blockers.

## 18. Final Git state

Show:

``` text
git status --short
git diff --stat
```

End with:

``` text
NO COMMIT.
NO PUSH.
```

unless the owner explicitly authorized otherwise.

------------------------------------------------------------------------

# 91. Definition of success

Do not declare Phase 20 complete because a page renders.

Declare it complete only when all of these are proven:

``` text
bright CloudVision design
Hebrew RTL
topology is dominant
four dynamic sites
no hard-coded identities
sparse real connectivity
no full mesh
zero-line pair absent
multiple circuits supported
whole-tile backend health state
selected pair interaction
physical-right detail drawer
all lines visible
DATA/OOB separated
UP/DOWN/UNKNOWN truthful
stale distinct from DOWN
missing metrics distinct from zero
shared historical time range
source-backed charts
no direct Grafana browser access
responsive critical layouts
keyboard/accessibility behavior
removed KPI/health/summary/alerts blocks stay removed
tests/typecheck/lint/format/build green
visual acceptance against both owner references
```

The desired final architecture is:

``` text
Grafana / monitoring source
        ↓
Phase 19 backend truth
        ↓
typed CloudVision DCI API
        ↓
Phase 20 React presentation
        ↓
NOC operator
```

If a Phase 20 component needs to understand Grafana internals or
recalculate DCI health, stop and repair the boundary rather than hiding
the problem in UI code.
