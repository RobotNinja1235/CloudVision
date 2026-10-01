# Phase 20 --- DCI Topology and Statistics Page

## Production Implementation Specification

**Status:** PLANNED --- execute only after Phase 19 is complete,
verified, and accepted.

**Dependency:** Phase 19 is the sole backend authority for DCI identity,
topology membership, current state, freshness, pair-health aggregation,
source-backed measurements, and historical series.

**Primary deliverable:** a production-grade Hebrew RTL DCI operations
page inside the existing bright CloudVision application shell, closely
following the two owner-approved reference images while remaining fully
dynamic and source-backed.

**Primary users:** NOC / cloud-operations users who need to understand
DCI health quickly, inspect individual circuits, and correlate current
state with recent historical behavior.

**Explicit non-goal:** Phase 20 does not reimplement Grafana ingestion,
source normalization, pair-health rules, DCI persistence, or source
authentication. Those are Phase 19 responsibilities.

------------------------------------------------------------------------

# 0. Purpose of this specification

Phase 20 is not "make a pretty network diagram."

It is the operational presentation layer for the DCI truth established
by Phase 19.

The page must remain correct when:

-   all four site names change;
-   line names change;
-   line counts change;
-   only some of the possible site pairs are connected;
-   all six possible pairs are connected;
-   one pair has many parallel circuits;
-   a pair contains DATA only;
-   a pair contains OOB only;
-   a pair contains both DATA and OOB;
-   a current state becomes stale;
-   one historical metric is unavailable;
-   Grafana/Phase 19 temporarily fails;
-   the selected pair disappears after refresh;
-   the real company Grafana exposes more historical metrics than the
    demo;
-   labels are long, Hebrew, English, mixed-direction, or contain
    punctuation.

The implementation must therefore separate:

1.  **server truth** --- Phase 19 API responses;
2.  **frontend server-state management** --- fetch/cache/refetch/error
    behavior;
3.  **topology geometry** --- where four dynamic sites and existing
    pairs are rendered;
4.  **operational interaction** --- selecting a pair and inspecting
    every real circuit;
5.  **historical visualization** --- bounded, source-backed series;
6.  **presentation semantics** --- status, freshness, missing data,
    accessibility;
7.  **responsive behavior** --- desktop-first without becoming unusable
    elsewhere.

------------------------------------------------------------------------

# 1. Binding project inputs

Read this specification together with the current repository versions
of:

``` text
PROJECT_SPEC.md
PHASES.md
DATA_DICTIONARY.md
DATABASE_MODEL.md
PHASE_19_DCI_GRAFANA.implementation.md
PHASE_19_DCI_GRAFANA.prompt.md
```

Also inspect the actual accepted Phase 19 code and API schemas.

Do not implement Phase 20 from planning documents alone if the accepted
Phase 19 contract differs.

The owner will attach two visual references when Phase 20 is executed:

``` text
C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_OVERVIEW.png
C:\VSCode Projects\CloudVision\docs\phases\20\PHASE_20_REFERENCE_PAIR_DETAIL.png
```

Those images are the primary visual and interaction references.

Their names, counts, metrics, line names, site names, and statuses are
demo content only.

------------------------------------------------------------------------

# 2. Phase sequencing

The binding project sequence is:

``` text
Phase 18 accepted
        ↓
Phase 19 accepted
        ↓
Phase 20 implementation
        ↓
Phase 20 verification
        ↓
Phase 20 owner acceptance
```

Before changing frontend code:

1.  inspect branch and HEAD;
2.  inspect `git status --short`;
3.  verify Phase 19 accepted work is present;
4.  identify the actual DCI API routes;
5.  identify the actual Phase 19 response schemas;
6.  identify the existing `/dci` route or placeholder;
7.  inspect the shared CloudVision application shell;
8.  inspect existing RTL conventions;
9.  inspect the shared Phase 12 time-range component and contract;
10. inspect current query/fetch conventions;
11. inspect existing chart components/library;
12. inspect existing drawer/dialog primitives;
13. inspect existing design tokens;
14. inspect existing frontend tests and quality gates.

If Phase 19 is missing, incomplete, mocked, or not accepted, Phase 20
must not hide that problem with frontend fixture data.

------------------------------------------------------------------------

# 3. Product goal

The DCI page must allow an operator to answer quickly:

-   Which four active sites are currently known?
-   Which site pairs actually have DCI connectivity?
-   Which possible pairs have no relationship and therefore should not
    appear?
-   How many real circuits exist for each connected pair?
-   What is the current aggregate health of each pair?
-   Is the aggregate information fresh?
-   Which DATA lines exist for a selected pair?
-   Which OOB lines exist for a selected pair?
-   Which individual lines are UP, DOWN, or UNKNOWN?
-   Which measurements are actually available for each line?
-   What happened over the selected historical time range?
-   Are throughput, utilization, or latency changing?
-   Was there a source failure or stale monitoring condition?
-   Can the operator distinguish "no connection", "down", and "unknown"?

The topology is the dominant page surface.

The page must not regress into a grid of KPI cards.

------------------------------------------------------------------------

# 4. Visual authority

## 4.1 Reference A --- default overview

The default reference establishes:

-   existing CloudVision dark-blue global navigation/header;
-   bright/light CloudVision content area;
-   Hebrew RTL composition;
-   compact page/filter controls;
-   a large topology surface occupying most visual attention;
-   four site cards;
-   only real source-backed pair connections;
-   one aggregate connection tile per connected pair;
-   whole-tile health treatment;
-   compact source-backed pair facts;
-   historical charts below the topology;
-   no old KPI strip;
-   no old DCI health/summary/alerts side rail.

Phase 20 should reproduce the reference's hierarchy and visual intent
using the current application's real components and tokens.

Do not create a standalone Grafana clone.

## 4.2 Reference B --- selected pair

The selected-pair reference establishes:

-   the topology remains visible;
-   the selected pair is visually focused;
-   a professional detail drawer opens on the **physical right side**;
-   the drawer identifies the two dynamic sites;
-   pair-level status/facts remain visible;
-   lines are separated into DATA and OOB sections;
-   every real line is shown individually;
-   UP, DOWN, and UNKNOWN are visually distinct;
-   source-backed operational details appear per line when available.

Because the application is RTL, take care that CSS logical properties do
not accidentally place the drawer on the physical left when the product
reference requires the right.

------------------------------------------------------------------------

# 5. Explicitly removed UI --- binding product decision

The following older DCI dashboard blocks were explicitly removed:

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

Equivalent English concepts:

-   total capacity KPI;
-   average utilization KPI;
-   active sites KPI;
-   active links KPI;
-   average DCI latency KPI;
-   DCI Health card;
-   Link Summary card;
-   Active Alerts card.

Do not restore them.

Do not rename them and reintroduce the same information architecture.

Do not create a new "overview KPI row" that recreates the removed
design.

Their space belongs primarily to the enlarged topology.

Historical throughput/utilization/latency charts below the topology
remain valid because they answer a different operational question:
behavior over time.

------------------------------------------------------------------------

# 6. Data-source boundary

Phase 20 consumes CloudVision Phase 19 APIs.

The browser must not:

-   authenticate directly to Grafana;
-   receive a Grafana token;
-   know Grafana panel IDs;
-   know datasource query syntax;
-   parse Grafana frames;
-   infer site identity from Grafana labels;
-   infer line identity;
-   infer DATA/OOB from arbitrary line names;
-   calculate source freshness independently;
-   calculate pair health independently.

The frontend owns presentation.

The backend owns operational truth.

------------------------------------------------------------------------

# 7. Dynamic-data invariant

The frontend may assume only:

> The intended current product deployment expects four active DCI sites.

It must not hard-code:

-   site names;
-   site keys;
-   site geography;
-   pair relationships;
-   exactly six pair connections;
-   line names;
-   line keys;
-   number of lines;
-   DATA/OOB composition;
-   pair state;
-   line state;
-   capacity;
-   throughput;
-   utilization;
-   latency;
-   outage counts.

Changing source names must not require a frontend code change.

Demo literals may appear only in tests/fixtures specifically labeled as
test data.

------------------------------------------------------------------------

# 8. Sparse topology --- no full mesh

With four sites, six unordered pairs are mathematically possible.

They are **not** all guaranteed to exist.

Render a pair only when Phase 19 returns that pair as a real
relationship backed by at least one DCI line.

If Phase 19 returns no pair between two sites:

-   draw no connection path;
-   draw no aggregate tile;
-   do not reserve a visible "down" placeholder;
-   do not label the missing relationship UNKNOWN;
-   do not create a zero-line card;
-   do not visually imply a circuit exists.

Absence is not failure.

This rule must be directly tested.

------------------------------------------------------------------------

# 9. Four-site topology geometry

The product expects four site cards.

The visual layout may therefore use four stable geometry slots without
knowing site identities.

A recommended desktop arrangement is conceptually:

``` text
┌──────────────────────────────────────────────┐
│  [slot 0]                         [slot 1]   │
│                                              │
│            topology / pair area              │
│                                              │
│  [slot 3]                         [slot 2]   │
└──────────────────────────────────────────────┘
```

The exact visual positions must be reconciled with the owner reference
and current CloudVision container dimensions.

## 9.1 Slot assignment

Do not infer geography from a site name.

Choose a deterministic site-to-slot policy.

Preferred order:

1.  use a backend-provided stable display/order field only if Phase 19
    explicitly guarantees it;
2.  otherwise use a deterministic stable key ordering;
3.  document the chosen rule.

The same four sites should not randomly swap positions on every refetch.

A display-name change should not unnecessarily move a site if stable
identity remains unchanged.

## 9.2 Geometry is not topology

It is acceptable to define six **slot-pair geometry templates** because
four visual slots have six possible geometric relationships.

That does not mean six data relationships exist.

A geometry template is rendered only when a real Phase 19 pair maps to
those two occupied slots.

------------------------------------------------------------------------

# 10. Topology rendering architecture

Prefer a lightweight deterministic implementation that fits the existing
frontend stack.

Before adding a graph/network library, inspect current dependencies.

For exactly four site slots, a full graph-layout dependency is usually
unnecessary unless the repository already uses one or the reference
requires behavior that cannot be implemented cleanly.

A robust architecture may use:

-   one responsive topology container;
-   four absolutely/grid-positioned HTML site cards;
-   SVG paths underneath for connection lines;
-   HTML `<button>` aggregate pair tiles positioned over/near paths;
-   a deterministic geometry map based on slot pairs;
-   existing CloudVision card/button primitives where practical.

Advantages:

-   semantic interactive tiles remain real HTML buttons;
-   SVG handles paths cleanly;
-   accessibility is simpler than interactive SVG-only controls;
-   no heavy force-layout behavior;
-   no random movement;
-   geometry remains predictable for NOC use.

This is an implementation direction, not permission to ignore existing
project primitives.

------------------------------------------------------------------------

# 11. Coordinate model

Avoid scattering arbitrary pixel coordinates throughout components.

Use a normalized topology coordinate system.

Conceptually:

``` text
x: 0.0 → 1.0
y: 0.0 → 1.0
```

Each site slot has:

``` text
anchor point
card bounds/offset
connection attachment point(s)
```

Each slot-pair geometry has:

``` text
path definition
tile anchor
optional bend/control points
collision offset
```

Convert normalized geometry to the actual container size.

This makes responsive behavior testable and reduces magic numbers.

If current CSS/container conventions make percentage-based positioning
simpler, use them consistently.

------------------------------------------------------------------------

# 12. Connection-path routing

Every real pair gets one visual path.

The path represents the aggregate relationship, not every physical line.

Do not draw one separate topology path per circuit unless the owner
later changes the product design.

The aggregate tile represents the multiple child circuits.

## 12.1 Perimeter pairs

Pairs whose slots are adjacent around the perimeter can use direct or
gently routed paths consistent with the reference.

## 12.2 Diagonal pairs

If diagonal slot pairs exist:

-   ensure their paths remain distinguishable;
-   prevent aggregate tiles from occupying the exact same center point;
-   if both diagonals exist, use deterministic opposing offsets/bends;
-   do not allow the two interactive tiles to overlap.

## 12.3 All-six-pairs case

Even though the real topology may be sparse, the renderer must not break
if all six pairs are source-backed.

Test the densest valid case.

The design may become visually busier, but:

-   every tile remains clickable;
-   no tile hides another tile;
-   no tile covers a site card;
-   paths remain understandable;
-   selection remains unambiguous.

------------------------------------------------------------------------

# 13. Aggregate connection tile

For each real pair, render one aggregate tile.

The tile is both:

-   an operational status summary;
-   the primary control for opening pair detail.

Use a semantic button or equivalent accessible interactive element.

At minimum display:

-   pair status in human-readable form;
-   dynamic real line count;
-   current throughput/traffic when Phase 19 exposes a suitable
    aggregate;
-   current latency when Phase 19 exposes a suitable aggregate;
-   freshness/stale indication when operationally useful.

Do not overload the tile.

The topology should remain readable at a glance.

------------------------------------------------------------------------

# 14. Whole-tile health treatment

The owner explicitly requires the **entire aggregate tile** to
communicate state.

Backend state mapping:

``` text
HEALTHY  → green treatment
PARTIAL  → yellow treatment
CRITICAL → red treatment
UNKNOWN  → gray/neutral treatment
```

Do not reduce health to a tiny status dot.

Do not communicate health by color alone.

Include:

-   textual state;
-   accessible name/description;
-   iconography only if consistent with current design system;
-   sufficient foreground/background contrast.

Use existing semantic design tokens where available.

Do not invent arbitrary hex colors before inspecting the existing
palette.

------------------------------------------------------------------------

# 15. Pair-health ownership

Phase 20 consumes the Phase 19 pair state.

Do not recompute a second algorithm in TypeScript.

For UI understanding only:

``` text
HEALTHY
  all existing current lines are UP

PARTIAL
  at least one existing line is DOWN,
  but no present DATA/OOB family is completely down

CRITICAL
  all lines are down
  OR all existing DATA lines are down
  OR all existing OOB lines are down

UNKNOWN
  current evidence is stale/missing/ambiguous
```

A family with zero lines is ABSENT, not DOWN.

A pair with zero total lines does not exist.

The frontend may format the returned state but must not derive a
conflicting one.

------------------------------------------------------------------------

# 16. Pair selection

Selecting an aggregate tile should:

1.  set `selectedPairId`;
2.  visibly highlight the selected tile;
3.  visibly emphasize the selected connection path where appropriate;
4.  keep topology context visible;
5.  open the right-side detail drawer;
6.  fetch pair detail if it is not already available/current;
7.  preserve page filters;
8.  preserve historical time range;
9.  move focus appropriately for accessibility.

Selection must be based on stable pair identity, not tile array index.

------------------------------------------------------------------------

# 17. Selected-state visual behavior

Selected state is separate from health state.

Do not replace the green/yellow/red/gray health meaning with a generic
"selected blue."

Instead add a selection treatment such as:

-   focus ring;
-   outline;
-   elevation;
-   path emphasis;
-   selected marker;
-   subtle scale if current design allows.

Health color must remain legible.

Keyboard focus and selected state must also remain distinguishable.

------------------------------------------------------------------------

# 18. Pair-detail drawer

The detail drawer is a core Phase 20 feature.

It opens on the physical right side on desktop and preserves as much
topology context as the reference demonstrates.

Use the existing application drawer/dialog/sheet primitive if one exists
and meets the required behavior.

Do not build a second generic overlay system unnecessarily.

## 18.1 Drawer header

Use dynamic values.

The header should support a label equivalent to:

``` text
קווי DCI בין {siteA} ל-{siteB}
```

Do not hard-code site names.

Display, when available:

-   pair state;
-   total line count;
-   DATA count;
-   OOB count;
-   aggregate throughput;
-   aggregate latency;
-   freshness/last observation.

Keep it compact.

Do not recreate the removed KPI dashboard inside the drawer.

## 18.2 Drawer loading

Opening the drawer should not replace the entire page with a loading
screen.

Show local pair-detail loading state.

Keep the topology visible.

## 18.3 Drawer failure

If pair detail fails:

-   keep the selected pair context;
-   show a local error;
-   provide retry if consistent with app patterns;
-   do not claim the pair is healthy/down from missing detail;
-   do not destroy historical chart state.

## 18.4 Drawer close

Support:

-   explicit close button;
-   Escape;
-   existing overlay-close convention where appropriate;
-   focus restoration to the originating pair tile.

------------------------------------------------------------------------

# 19. DATA and OOB sections

Pair detail must separate real lines into:

``` text
DATA
OOB
```

Use source-backed classification returned by Phase 19.

Do not infer family from display-name text.

## 19.1 Family absent

If a pair contains no lines of one family:

-   omit the section; or
-   render a concise truthful empty state.

Do not render fake rows.

Do not style the absent family as an outage.

## 19.2 Family summary

A compact family summary may show counts such as:

``` text
3 למעלה / 1 למטה
```

Counts are presentation derivations over the actual returned line
collection.

They must not create a second pair-health algorithm.

If UNKNOWN lines exist, represent them truthfully.

------------------------------------------------------------------------

# 20. Individual line presentation

Every real line returned for the selected pair must be individually
inspectable.

At minimum show:

-   line display name;
-   line family;
-   UP/DOWN/UNKNOWN state;
-   stale/fresh indication when relevant.

Show source-backed optional measurements only when available:

-   capacity;
-   throughput/traffic;
-   utilization;
-   latency;
-   last state change;
-   last observation;
-   recovery/outage context if Phase 19 exposes it.

Do not show placeholders that look like measured zero.

------------------------------------------------------------------------

# 21. Individual line status treatment

Required semantic treatment:

``` text
UP      → green
DOWN    → red
UNKNOWN → gray/neutral
```

Stale state must not look like confirmed UP.

If Phase 19 returns a raw status plus `isStale`, the UI must follow the
accepted effective-state semantics from the API rather than visually
overriding stale data as green.

Status text is mandatory.

------------------------------------------------------------------------

# 22. Measurement formatting

Centralize measurement formatting.

Do not format each tile/row/chart independently.

A measurement formatter should understand, based on API metadata:

-   numeric value;
-   unit;
-   precision;
-   unavailable/null;
-   potentially direction;
-   potentially source display unit.

Examples of unit families may include:

``` text
bps / Mbps / Gbps
%
ms
capacity units
```

Do not assume a unit if the API does not provide/document one.

## 22.1 Missing vs zero

These are different:

``` text
0
```

means the source reported a real zero.

``` text
null / unavailable
```

means no trustworthy measurement is available.

Never display unavailable as `0`.

------------------------------------------------------------------------

# 23. Bidirectional text and names

The page is Hebrew RTL, but DCI identifiers may be English or
mixed-direction.

Protect technical identifiers from bidi corruption.

Use appropriate `dir="auto"` or isolated inline treatment for:

-   site names;
-   line names;
-   IDs;
-   interface names;
-   units.

Do not reverse technical strings to make them "look RTL."

------------------------------------------------------------------------

# 24. Site cards

Each site card should show the source-provided display name prominently.

Optional source-backed metadata may be shown only if Phase 19 exposes it
and it improves the reference design.

Do not infer:

-   city;
-   country;
-   datacenter type;
-   geographic coordinates;
-   status.

from the display name.

Long names must:

-   wrap safely where appropriate;
-   avoid breaking topology geometry;
-   preserve full accessible text;
-   use tooltip/title only as a supplement, not the only accessible
    representation.

------------------------------------------------------------------------

# 25. Decorative map/background

If the owner reference contains a world/map-like background, treat it as
decorative unless Phase 19 provides trustworthy coordinates and the
product explicitly chooses geographic placement.

Do not position sites geographically by parsing names.

If decorative:

-   it must not imply precise location;
-   it should not compete with topology paths;
-   it should have no accessibility burden;
-   it should not reduce contrast.

------------------------------------------------------------------------

# 26. Page header and toolbar

Use the existing CloudVision page frame.

Keep controls compact.

Potential controls, when supported by current product conventions:

-   shared historical time range;
-   source-backed site filter;
-   source-backed pair/peer filter;
-   line-family filter;
-   status filter;
-   manual refresh;
-   auto-refresh if the application already has an accepted pattern.

Do not add controls merely to fill space.

Every control must have a defined effect.

------------------------------------------------------------------------

# 27. Shared time-range contract

Reuse the accepted Phase 12 shared time filter.

Do not create a DCI-specific competing time model.

Expected normalized contract:

``` json
{
  "from": "ISO-8601 timestamp",
  "to": "ISO-8601 timestamp",
  "timezone": "IANA application timezone"
}
```

Historical queries use:

``` text
from <= timestamp < to
```

Use the configured application timezone.

Do not substitute browser timezone.

------------------------------------------------------------------------

# 28. Current-state vs historical-state semantics

This distinction is critical.

## Current topology

Represents the latest trustworthy Phase 19 operational projection.

## Historical charts

Represent the selected shared time range.

Changing the historical range must not silently change the topology into
"state at the end of that range."

If the product later wants historical topology replay, that is a
separate explicit feature.

The UI should make the distinction understandable without clutter.

------------------------------------------------------------------------

# 29. Source-backed filters

Any site/pair/line filter options must come from Phase 19/current
topology data.

Do not keep a hidden frontend list of:

``` text
TLV-DC1
HFA-DC1
...
```

If a selected filter value disappears after refresh:

-   reconcile it predictably;
-   clear/adjust invalid selection;
-   do not leave the page in a permanently empty impossible state
    without explanation.

------------------------------------------------------------------------

# 30. Filter semantics

Define whether each filter affects:

-   topology;
-   pair detail;
-   historical charts;
-   all of the above.

Do not let one control ambiguously filter only half the page.

A recommended model:

-   time range → historical charts;
-   selected pair → drawer and optionally pair-focused history;
-   site/pair filters → topology visibility and historical scope when
    supported;
-   family/status filters → line/detail/history only where API semantics
    support them.

The exact behavior must follow accepted current product/API contracts.

Document the final behavior in tests.

------------------------------------------------------------------------

# 31. Manual refresh

Provide manual refresh if consistent with current application patterns.

Manual refresh should:

-   refetch current topology;
-   preserve filters;
-   preserve time range;
-   preserve selected pair if it still exists;
-   update pair detail if selected;
-   not automatically reset scroll position;
-   not flash fake healthy data.

Expose a clear loading/refreshing state without blocking all interaction
unnecessarily.

------------------------------------------------------------------------

# 32. Auto-refresh

Auto-refresh is optional unless already required by the current
application.

If implemented:

-   reuse current query/polling conventions;
-   do not create an independent timer per component;
-   avoid simultaneous duplicate requests;
-   pause/adjust according to existing visibility behavior if supported;
-   preserve selection;
-   do not refetch historical series at an unnecessarily high
    operational cadence;
-   do not convert transient fetch failure into fake DOWN.

Current topology and historical charts may justifiably use different
refetch strategies.

------------------------------------------------------------------------

# 33. Server-state management

Use the repository's accepted data-fetch/state library.

If React Query/TanStack Query is the current standard, reuse it.

Do not add another server-state library.

Recommended query separation:

``` text
dciTopologyQuery
dciPairDetailQuery(pairId)
dciHistoryQuery(range, filters)
```

Keep query keys deterministic and typed.

Pair-detail query should be disabled when no pair is selected.

Historical query should depend on normalized range/filter inputs.

------------------------------------------------------------------------

# 34. Cache semantics

Frontend cache is not operational truth.

Respect backend freshness metadata.

A cached response marked stale by Phase 19 must still render as
stale/UNKNOWN even if the frontend query cache considers it "fresh" in a
networking sense.

Do not conflate:

``` text
React Query staleTime
```

with:

``` text
DCI monitoring freshness
```

They are different concepts.

------------------------------------------------------------------------

# 35. Race-condition handling

Test rapid user behavior:

-   select pair A;
-   immediately select pair B;
-   pair A request returns after pair B;
-   drawer must still show B.

Use query keys/request identity so stale responses do not overwrite the
selected pair.

Likewise, changing time range rapidly must not display a mismatched
historical response as current selection.

------------------------------------------------------------------------

# 36. Selected pair disappearing after refresh

This is an explicit required state.

If current topology refresh removes the selected pair:

1.  do not keep showing it as if current;
2.  close or transition the drawer;
3.  explain that the connection is no longer present in the current
    topology when appropriate;
4.  restore focus safely;
5.  keep historical time range unchanged.

Do not reinterpret disappearance as DOWN.

------------------------------------------------------------------------

# 37. Four-site invariant violation

Phase 19 may report a source/configuration problem if active site count
is not four.

Phase 20 must not:

-   fabricate a missing site;
-   hide an extra site;
-   map five sites into four arbitrary cards and claim normal operation.

Show a clear operational/configuration state based on the actual Phase
19 contract.

If prior accepted topology is returned with stale metadata, render it
honestly as stale.

------------------------------------------------------------------------

# 38. Zero-connected-pair state

Four valid sites may theoretically exist while the source exposes zero
real DCI pairs.

Handle this explicitly.

Show:

-   the four site cards if provided by the accepted API;
-   no fake paths;
-   no fake pair tiles;
-   a clear explanatory empty topology state.

Do not color the page red simply because there are no relationships
unless the backend explicitly defines that as a separate operational
fault.

------------------------------------------------------------------------

# 39. Loading state

Loading placeholders must not imply operational status.

Do not use green/red skeletons.

Prefer:

-   neutral site-card skeletons;
-   neutral topology placeholder;
-   chart skeletons;
-   local drawer skeleton.

Avoid large layout shifts when data arrives.

------------------------------------------------------------------------

# 40. Source failure state

If Phase 19 indicates source failure:

-   preserve last accepted data only when the API returns it with
    explicit stale/freshness semantics;
-   visually communicate stale/unknown;
-   show safe operational messaging;
-   allow retry;
-   keep unrelated CloudVision navigation usable.

Do not clear the page to an empty "no DCI lines" state if the real
problem is source failure.

"No data because no topology exists" and "no data because source failed"
are different states.

------------------------------------------------------------------------

# 41. UNKNOWN vs DOWN

This distinction must remain visible everywhere.

`DOWN`:

-   confirmed operational state from trustworthy source evidence.

`UNKNOWN`:

-   current truth cannot be established.

Never style UNKNOWN as red by default.

Never style stale old UP as green.

Never call UNKNOWN "offline."

------------------------------------------------------------------------

# 42. Historical chart area

Historical charts remain below the dominant topology.

Core source-backed families from the project specification are:

-   DCI traffic/throughput;
-   utilization;
-   DCI latency.

Historical failure/outage views remain valid when Phase 19 exposes the
required source-backed status-transition data.

The production Grafana may expose additional useful metrics.

Phase 20 must be extensible without automatically rendering every source
series as a chart.

------------------------------------------------------------------------

# 43. Chart registry / presentation model

Prefer a small typed presentation registry rather than one giant
component full of metric-specific conditionals.

Conceptually:

``` ts
type DciChartDefinition = {
  metricKey: string
  title: string
  unitFamily: string
  renderer: "line" | "area" | "bar" | "timeline"
  operationalQuestion: string
}
```

Only register metrics that:

-   Phase 19 actually exposes;
-   have understood units;
-   have meaningful operational interpretation;
-   belong in the accepted DCI page.

Do not create a generic "render every Grafana panel" system.

------------------------------------------------------------------------

# 44. Existing chart library first

Inspect the repository.

Reuse the current chart library/components.

Do not add a second charting library unless:

-   existing library cannot meet a real requirement;
-   the limitation is demonstrated;
-   dependency cost is justified.

Charts should visually match existing CloudVision dashboards.

------------------------------------------------------------------------

# 45. Historical query boundedness

The browser must not fetch every raw historical observation and
aggregate locally.

Use Phase 19's bounded/downsampled API.

The frontend should request:

-   selected range;
-   relevant filters;
-   a sensible resolution/max-points parameter only if the API supports
    it.

Do not create an unbounded "all history" request.

------------------------------------------------------------------------

# 46. Chart semantics

Every chart must have:

-   clear Hebrew title;
-   unit-aware axis;
-   time axis in application timezone;
-   source-backed legend;
-   useful tooltip;
-   empty/unavailable state;
-   loading state;
-   error state.

Do not mix incompatible units on one axis merely to reduce card count.

Do not fabricate a series for visual symmetry.

------------------------------------------------------------------------

# 47. Throughput chart

Render only if Phase 19 exposes validated throughput/traffic history.

Respect source semantics:

-   directional vs aggregate;
-   line vs pair vs site scope;
-   units.

Do not sum directions in the frontend unless the API contract explicitly
defines that behavior.

Prefer receiving presentation-ready normalized series from Phase 19.

------------------------------------------------------------------------

# 48. Utilization chart

Render only if source-backed utilization is available.

Do not derive utilization from capacity/traffic in the frontend unless
the accepted API explicitly delegates that formula to the client, which
is not preferred.

If utilization is absent, show a truthful unavailable state or omit the
chart according to final product behavior.

------------------------------------------------------------------------

# 49. Latency chart

Render only validated latency history.

Use the API-provided unit and aggregation semantics.

Do not label a series "average latency" unless the API says it is an
average.

Do not transform p95/max into "average."

------------------------------------------------------------------------

# 50. Failure/outage historical view

If Phase 19 exposes outage/transition history, Phase 20 may present it
as:

-   timeline;
-   count chart;
-   duration view;
-   another source-backed operational visualization.

Do not infer outage duration from gaps in samples in the frontend.

UNKNOWN/stale intervals are not confirmed downtime.

------------------------------------------------------------------------

# 51. Extensible historical metrics

The real production Grafana reportedly contains more graphs than the
demo.

The architecture should allow validated additional chart definitions
later.

It must not:

-   hard-code demo panel IDs;
-   scrape Grafana visual configuration;
-   blindly mirror every Grafana panel;
-   invent unsupported metrics.

The extension point is the normalized Phase 19 API, not Grafana
internals.

------------------------------------------------------------------------

# 52. Conceptual frontend types

Adapt to the actual accepted Phase 19 API.

Do not force the backend to match these exact names if accepted schemas
differ.

Conceptually:

``` ts
type DciSite = {
  id: string
  key: string
  displayName: string
}

type Measurement = {
  value: number
  unit: string
  observedAt?: string | null
}

type DciPairSummary = {
  id: string
  siteAId: string
  siteBId: string
  state: "HEALTHY" | "PARTIAL" | "CRITICAL" | "UNKNOWN"
  lineCount: number
  dataCount: number
  oobCount: number
  throughput?: Measurement | null
  latency?: Measurement | null
  observedAt?: string | null
  isStale: boolean
}

type DciLineDetail = {
  id: string
  displayName: string
  family: "DATA" | "OOB"
  state: "UP" | "DOWN" | "UNKNOWN"
  capacity?: Measurement | null
  throughput?: Measurement | null
  utilization?: Measurement | null
  latency?: Measurement | null
  lastStateChange?: string | null
  observedAt?: string | null
  isStale: boolean
}

type DciTopologySnapshot = {
  sites: DciSite[]
  pairs: DciPairSummary[]
  sourceHealth: unknown
}

type DciPairDetail = {
  pair: DciPairSummary
  lines: DciLineDetail[]
}
```

Use generated/shared API types if the repository already has that
pattern.

Avoid duplicating backend enums as loosely typed strings in multiple
files.

------------------------------------------------------------------------

# 53. Frontend adapter layer

If the API response shape is not ideal for direct components, create one
narrow frontend adapter/selector layer.

It may:

-   map API field names to UI model names;
-   create stable lookup maps;
-   assign deterministic site slots;
-   group already-classified lines for display;
-   format safe optional values.

It must not:

-   invent pair health;
-   invent topology;
-   classify DATA/OOB from line name;
-   calculate source freshness;
-   convert missing metrics to zero.

------------------------------------------------------------------------

# 54. Derived presentation data

Safe client-side presentation derivations include:

-   line count display from returned line collection as a consistency
    check;
-   family row counts;
-   lookup maps;
-   selected-state flags;
-   geometry slot mapping;
-   sorted display order;
-   formatted units.

Operational truth derivations belong in Phase 19.

------------------------------------------------------------------------

# 55. Data consistency guards

Development/test code should detect impossible API combinations.

Examples:

``` text
pair lineCount < 1
pair references missing site
duplicate pair ID
duplicate unordered site pair
dataCount + oobCount != lineCount
pair detail count != pair summary count
line family outside accepted enum
line references unexpected pair
```

Do not silently "fix" contradictory API data in the UI.

Show a safe error/diagnostic state and make the inconsistency
test-visible.

------------------------------------------------------------------------

# 56. Routing

Use the existing DCI route.

Do not create a separate microsite.

If the current router supports URL-backed selection and doing so
improves reload/deep-link behavior, evaluate it against existing
conventions.

Do not introduce route complexity solely for the drawer.

At minimum, browser navigation must not become confusing when
opening/closing detail.

------------------------------------------------------------------------

# 57. URL state

Time-range behavior should follow the existing shared implementation.

For pair selection/filter state:

-   follow existing CloudVision URL-state conventions if present;
-   do not invent a new global state system.

If selection is URL-backed:

-   pair ID must be stable;
-   invalid pair ID must fail safely;
-   reload should restore selection only if the pair still exists.

If selection is local state:

-   document that deep linking is intentionally out of scope.

------------------------------------------------------------------------

# 58. RTL layout

Use the existing RTL shell.

Use logical spacing properties where they preserve intent.

Exception: the reference explicitly requires a **physical right-side
drawer**, so verify actual rendered side rather than assuming
`inline-end`.

Test:

-   Hebrew labels;
-   English site names;
-   mixed Hebrew/English site names;
-   English line IDs;
-   numbers and units;
-   drawer alignment;
-   chart legends;
-   tooltips.

------------------------------------------------------------------------

# 59. Responsive desktop-first behavior

NOC desktop usage is primary.

## Desktop

-   topology dominates the main width;
-   four-site geometry remains stable;
-   aggregate tiles are comfortably clickable;
-   selected-pair drawer opens on the right;
-   topology remains visible;
-   historical charts remain below.

## Tablet

-   topology remains understandable;
-   drawer may overlay more of the topology if required by existing app
    behavior;
-   controls remain reachable;
-   no clipped close button.

## Mobile

Mobile is secondary but must not break.

Acceptable strategies include:

-   bounded horizontally scrollable topology canvas;
-   scaled four-slot topology with minimum readable dimensions;
-   full-width pair-detail sheet.

Do not collapse topology into misleading KPI cards.

------------------------------------------------------------------------

# 60. Minimum interactive target size

Pair tiles and close controls must remain usable.

Follow existing accessibility/design-system target sizing.

Do not make the aggregate tile visually compact at the cost of being
difficult to click.

------------------------------------------------------------------------

# 61. Accessibility --- pair tiles

Each pair tile must be keyboard reachable.

Prefer a real `<button>`.

Accessible name should communicate enough context, conceptually:

``` text
{siteA} ↔ {siteB}, {state}, {lineCount} קווים
```

Do not rely on hover.

Use:

-   visible focus;
-   Enter/Space activation;
-   `aria-expanded` when it controls the drawer;
-   `aria-controls` where practical.

------------------------------------------------------------------------

# 62. Accessibility --- drawer

Use appropriate dialog/sheet semantics.

Requirements:

-   meaningful accessible name;
-   focus moves into drawer on open according to existing component
    behavior;
-   Escape closes;
-   focus returns to selected tile;
-   background interaction follows current drawer/dialog convention;
-   close control has accessible label.

If the existing drawer primitive already implements focus management,
reuse it rather than rebuilding.

------------------------------------------------------------------------

# 63. Accessibility --- color

Health and line state must not be color-only.

Provide:

-   text;
-   semantic labels;
-   optional icon/pattern consistent with design system.

Verify contrast for:

-   green tile;
-   yellow tile;
-   red tile;
-   gray tile;
-   selected state on every health color.

------------------------------------------------------------------------

# 64. Accessibility --- charts

Charts should expose:

-   descriptive title;
-   unit;
-   time range;
-   accessible summary or equivalent supported by the existing chart
    system.

Do not assume an SVG chart is automatically understandable to assistive
technology.

If the current dashboard chart component has an established accessible
pattern, reuse it.

------------------------------------------------------------------------

# 65. Performance goals

The page is small in site count but can still perform poorly through bad
request/render design.

Avoid:

-   one request per pair tile on initial load;
-   one request per line;
-   direct Grafana fan-out;
-   refetching all historical charts when only drawer selection changes
    unless intended;
-   recalculating geometry on every unrelated render;
-   mounting expensive hidden charts.

Prefer:

-   one topology snapshot query;
-   pair detail on demand;
-   one bounded historical query or a small documented set;
-   memoized lookup/geometry derivation where useful;
-   stable query keys.

------------------------------------------------------------------------

# 66. Render stability

Operational pages should not jump around during refresh.

Preserve:

-   site slot assignment;
-   topology height;
-   selected pair;
-   chart card order;
-   filter control positions.

Use previous data during refetch only if current query conventions
support it and stale/source semantics remain visible.

Do not show a blank topology between every poll.

------------------------------------------------------------------------

# 67. Error boundaries

Follow current frontend error-handling conventions.

A failure in one historical chart should not necessarily destroy:

-   current topology;
-   pair drawer;
-   other charts.

Where API design allows independent errors, localize them.

A topology-contract failure is more severe and should have a clear
page-level operational state.

------------------------------------------------------------------------

# 68. Empty chart state

Distinguish:

``` text
metric unsupported/unavailable
metric supported but no points in selected range
request failed
loading
```

These are different user states.

Do not render an empty axis with no explanation.

------------------------------------------------------------------------

# 69. Localization

Use existing localization/text conventions.

Do not scatter repeated Hebrew status strings across components.

Centralize user-facing mappings for:

``` text
HEALTHY
PARTIAL
CRITICAL
UNKNOWN
UP
DOWN
DATA
OOB
stale
unavailable
loading
retry
```

Preserve technical terms such as DATA/OOB when that is the accepted
operational language.

------------------------------------------------------------------------

# 70. Suggested component decomposition

Adapt names to repository conventions.

A reasonable decomposition is:

``` text
DciPage
├── DciToolbar
├── DciSourceStateBanner
├── DciTopologyPanel
│   ├── DciSiteCard
│   ├── DciConnectionLayer
│   └── DciPairTile
├── DciPairDrawer
│   ├── DciPairHeader
│   ├── DciLineFamilySection
│   └── DciLineRow
└── DciHistorySection
    └── DciMetricChart
```

Supporting modules may include:

``` text
dciApi
dciQueries
dciTypes
dciFormatters
dciTopologyGeometry
dciPresentationSelectors
dciStatusLabels
```

Do not force this exact file tree if the repository has a better
established feature structure.

------------------------------------------------------------------------

# 71. Component responsibility rules

`DciPage`:

-   coordinates page-level filters/selection;
-   does not contain geometry math.

`DciTopologyPanel`:

-   maps sites to slots;
-   renders real pairs only;
-   owns topology resize/geometry presentation.

`DciPairTile`:

-   displays backend pair state;
-   triggers selection;
-   does not calculate health.

`DciPairDrawer`:

-   fetches/displays selected pair detail;
-   does not infer missing circuits.

`DciMetricChart`:

-   renders one validated historical metric definition;
-   does not query Grafana.

------------------------------------------------------------------------

# 72. Design tokens

Inspect existing CloudVision tokens first.

Reuse:

-   card backgrounds;
-   border colors;
-   radii;
-   shadows;
-   spacing;
-   typography;
-   semantic success/warning/danger/neutral colors.

Only introduce new DCI-specific tokens when the existing system cannot
express a required reference state cleanly.

If new tokens are added, name them semantically, not by demo color.

------------------------------------------------------------------------

# 73. Visual density

The page is operational, not marketing.

Avoid:

-   oversized decorative headings;
-   excessive whitespace that shrinks topology;
-   giant icons;
-   redundant cards;
-   repeated status labels that obscure data.

Prioritize:

1.  topology;
2.  pair status;
3.  line detail;
4.  historical trends;
5.  supporting controls.

------------------------------------------------------------------------

# 74. Topology height

The topology must be substantially larger than the older mockup because
the owner removed the KPI/right-rail blocks specifically to reclaim
space.

Do not implement a small topology card surrounded by empty dashboard
chrome.

Derive final minimum/ideal height from:

-   reference image;
-   current shell;
-   desktop viewport tests.

Avoid one fixed height that clips on smaller screens.

------------------------------------------------------------------------

# 75. Historical section placement

Charts appear below the topology.

Do not move them into the removed right-side summary area.

When the pair drawer opens, preserve the page's historical section
state.

The drawer should not permanently resize charts into unusable slivers
unless the reference/current layout requires a global content shift.

------------------------------------------------------------------------

# 76. Drawer and topology layout strategy

On desktop, evaluate the current application's established drawer
behavior.

Two acceptable patterns:

### Overlay drawer

-   drawer overlays part of the right side;
-   topology stays at its normal dimensions;
-   selected pair remains visible if possible.

### Content-shift drawer

-   main topology width contracts while drawer occupies a fixed region;
-   geometry recalculates predictably.

Choose based on:

-   owner reference;
-   existing drawer primitive;
-   readability;
-   minimal implementation risk.

Document the choice.

------------------------------------------------------------------------

# 77. Topology collision handling

Test collision classes:

-   site card vs path;
-   site card vs pair tile;
-   pair tile vs pair tile;
-   diagonal tile vs diagonal tile;
-   long site name vs path;
-   selected outline vs neighboring tile;
-   drawer opening vs topology resize.

Use deterministic offsets.

Do not solve collisions by hiding real pairs.

------------------------------------------------------------------------

# 78. Z-index discipline

Define a small layering model.

Conceptually:

``` text
background
connection paths
pair tiles
site cards
focus/selection overlays
drawer
global shell overlays
```

Do not accumulate arbitrary `z-index: 9999` values.

Use existing overlay tokens/layers if available.

------------------------------------------------------------------------

# 79. Pointer behavior

Connection paths are primarily visual.

The aggregate tile is the interaction target.

Do not make thin SVG lines the only clickable control.

If paths are clickable too, they must trigger the same pair selection
and remain accessible without interfering with site cards.

------------------------------------------------------------------------

# 80. Tooltip behavior

Tooltips may supplement, not replace, visible operational facts.

Do not hide:

-   pair state;
-   line count;
-   line state

only in hover tooltips.

Tooltips are appropriate for:

-   full truncated names;
-   exact timestamp;
-   exact measurement precision;
-   chart point detail.

------------------------------------------------------------------------

# 81. Freshness presentation

Freshness must be visible when it matters.

Examples:

-   source stale banner;
-   UNKNOWN tile label;
-   line stale badge;
-   "last updated" context.

Do not flood every healthy line with redundant timestamps if the
reference becomes unreadable.

Use hierarchy:

1.  source/pair stale warning;
2.  line-level detail on inspection;
3.  exact timestamp in tooltip/detail.

------------------------------------------------------------------------

# 82. Source-health banner

If Phase 19 exposes source-health metadata, a compact banner/state may
be used for:

-   source unavailable;
-   current projection stale;
-   four-site contract invalid.

This is not the removed "DCI Health" KPI card.

It is an error/freshness communication surface shown only when needed.

Do not create a permanent health summary card.

------------------------------------------------------------------------

# 83. Consistency with other CloudVision pages

Reuse:

-   shared page frame;
-   shared toolbar;
-   shared time filter;
-   existing loading components;
-   existing empty/error patterns;
-   chart cards;
-   buttons;
-   drawer/dialog primitives;
-   typography.

Do not create a second design system under `features/dci`.

------------------------------------------------------------------------

# 84. No direct ServiceNow/WhatsApp coupling

The DCI page must not call:

-   ServiceNow APIs for DCI state;
-   WhatsApp APIs/data for DCI state.

If future correlation features are desired, they belong to a separate
explicitly designed phase.

------------------------------------------------------------------------

# 85. Testing philosophy

Tests must prove product semantics and interaction, not only component
existence.

The most important regressions are:

-   accidental full mesh;
-   hard-coded demo identities;
-   false green from stale data;
-   false red from absent family;
-   missing pair rendered as failure;
-   drawer showing wrong pair after race;
-   historical range changing current topology semantics;
-   unavailable metric displayed as zero;
-   selected pair remaining current after disappearance.

------------------------------------------------------------------------

# 86. Unit tests --- topology mapping

Test:

-   exactly four arbitrary sites;
-   arbitrary stable keys;
-   deterministic slot assignment;
-   display-name change with stable key;
-   Hebrew names;
-   English names;
-   mixed-direction names;
-   long names.

------------------------------------------------------------------------

# 87. Unit tests --- sparse pair rendering

For four sites, test representative pair sets:

``` text
0 pairs
1 pair
2 pairs
3 pairs
4 pairs
5 pairs
6 pairs
```

For each:

-   only returned pairs render;
-   missing pairs do not render;
-   no synthetic zero-line pair exists;
-   no reversed duplicate pair exists.

------------------------------------------------------------------------

# 88. Unit tests --- geometry

Test all six possible slot-pair geometry templates.

Test:

-   both diagonals simultaneously;
-   all six pairs;
-   container resize;
-   drawer-open reduced width if content-shift mode is used;
-   no invalid/NaN coordinates;
-   deterministic tile anchors.

Visual regression/screenshot tests may be added only if the repository
already has a reliable pattern or the dependency is justified.

------------------------------------------------------------------------

# 89. Unit tests --- pair tile

Test:

-   HEALTHY;
-   PARTIAL;
-   CRITICAL;
-   UNKNOWN;
-   stale metadata;
-   line count;
-   missing throughput;
-   real zero throughput;
-   missing latency;
-   long site names in accessible label;
-   keyboard activation.

------------------------------------------------------------------------

# 90. Unit tests --- drawer

Test:

-   open selected pair;
-   close button;
-   Escape;
-   focus return;
-   selected highlight;
-   loading;
-   error;
-   retry;
-   DATA only;
-   OOB only;
-   DATA + OOB;
-   many lines;
-   UNKNOWN line;
-   missing metrics;
-   stale line;
-   long line names.

------------------------------------------------------------------------

# 91. Unit tests --- selection races

Test:

1.  select pair A;
2.  select pair B before A resolves;
3.  A resolves last;
4.  drawer still shows B.

Also test:

-   selected pair survives topology refetch if still present;
-   selected pair disappears and drawer closes/transitions;
-   invalid selected pair ID does not crash.

------------------------------------------------------------------------

# 92. Unit tests --- filters

Test:

-   time range affects history request;
-   current topology query semantics remain current;
-   site/pair options are source-backed;
-   invalid filter is reconciled after refresh;
-   filter change does not create hard-coded pairs;
-   selected pair behavior is deterministic when filtered out.

------------------------------------------------------------------------

# 93. Unit tests --- charts

For each implemented metric:

-   loading;
-   populated;
-   empty selected range;
-   unsupported/unavailable;
-   API failure;
-   correct unit;
-   correct timestamps;
-   multiple series;
-   long legend labels;
-   null points according to API contract.

Do not test invented metrics.

------------------------------------------------------------------------

# 94. Contract/integration tests

Using mocked Phase 19 API responses, prove:

``` text
topology pair count == rendered pair tile count
pair detail request uses stable selected pair ID
pair detail line count matches returned detail
DATA/OOB grouping follows API family field
pair state follows API state exactly
UNKNOWN remains UNKNOWN
null metric remains unavailable
```

------------------------------------------------------------------------

# 95. Accessibility tests

Where current test tooling supports it, cover:

-   pair tile role/button;
-   keyboard activation;
-   visible/semantic status text;
-   drawer accessible name;
-   focus movement;
-   Escape;
-   focus restoration;
-   no color-only state;
-   technical names not hidden from accessible name.

------------------------------------------------------------------------

# 96. Responsive tests

At minimum validate representative widths for:

-   desktop;
-   narrower desktop with drawer;
-   tablet;
-   mobile.

Check:

-   no inaccessible offscreen close button;
-   no pair tile hidden behind site card;
-   no horizontal page overflow unless intentionally contained in
    topology scroller;
-   filters remain usable.

------------------------------------------------------------------------

# 97. Error-state tests

Cover:

-   topology endpoint fails;
-   source-health stale;
-   site-count mismatch;
-   topology contains zero pairs;
-   pair detail fails;
-   history fails while topology succeeds;
-   topology succeeds while history is unavailable;
-   selected pair disappears.

------------------------------------------------------------------------

# 98. No-demo-constant verification

Before completion, search production frontend code for demo-specific
values from the references and demo Grafana.

Any occurrence must be:

-   a test fixture;
-   documentation;
-   explicitly non-production demo data.

Production rendering must not depend on them.

------------------------------------------------------------------------

# 99. Live acceptance --- prerequisites

Use the accepted Phase 19 backend.

Do not call Grafana directly from the browser.

If Phase 19 live source is unavailable, do not fabricate a "live"
acceptance result.

Separate:

-   automated fixture acceptance;
-   live Phase 19-backed acceptance.

------------------------------------------------------------------------

# 100. Live acceptance scenario --- default overview

Verify:

-   page is inside the existing CloudVision shell;
-   Hebrew RTL is correct;
-   topology dominates the page;
-   exactly the API-returned sites are displayed;
-   only API-returned pairs are drawn;
-   pair tiles show dynamic counts;
-   whole-tile health treatment matches backend state;
-   removed KPI/right-rail blocks are absent;
-   historical charts are below.

------------------------------------------------------------------------

# 101. Live acceptance scenario --- zero-line pair

Find or fixture a pair of sites with no source-backed relationship.

Expected:

-   both sites may appear;
-   no path;
-   no pair tile;
-   no DOWN;
-   no UNKNOWN placeholder.

This is a release-blocking semantic check.

------------------------------------------------------------------------

# 102. Live acceptance scenario --- multiple circuits

Choose a pair with multiple real circuits.

Expected:

-   one aggregate topology path/tile;
-   tile count matches source;
-   drawer lists every circuit;
-   no circuits collapsed by display name;
-   DATA/OOB grouping matches Phase 19.

------------------------------------------------------------------------

# 103. Live acceptance scenario --- HEALTHY

Expected:

-   entire aggregate tile has healthy treatment;
-   textual healthy state exists;
-   drawer line states match API;
-   no stale line is shown as healthy.

------------------------------------------------------------------------

# 104. Live acceptance scenario --- PARTIAL

Expected:

-   entire aggregate tile uses yellow/degraded treatment;
-   drawer clearly identifies down line(s);
-   surviving lines remain visible;
-   no frontend recomputation contradicts backend.

------------------------------------------------------------------------

# 105. Live acceptance scenario --- CRITICAL family outage

Choose/fixture a case where:

``` text
all DATA down, OOB up
```

or:

``` text
all OOB down, DATA up
```

Expected:

-   entire pair tile is red/critical;
-   drawer makes the affected family obvious;
-   other family remains accurately represented.

------------------------------------------------------------------------

# 106. Live acceptance scenario --- UNKNOWN/stale

Expected:

-   gray/neutral pair treatment;
-   stale/unknown text;
-   no optimistic green;
-   no automatic red;
-   source/freshness context visible.

------------------------------------------------------------------------

# 107. Live acceptance scenario --- selected pair

Verify:

-   click tile;
-   tile/path selection is visible;
-   drawer opens on physical right;
-   topology remains visible;
-   dynamic site names appear;
-   all lines appear;
-   DATA/OOB split correct;
-   close restores focus/context.

------------------------------------------------------------------------

# 108. Live acceptance scenario --- historical charts

For each rendered chart:

-   selected range matches request;
-   timestamps align with application timezone;
-   units match Phase 19;
-   series values match API;
-   missing metric is not zero;
-   chart does not directly call Grafana.

------------------------------------------------------------------------

# 109. Visual comparison acceptance

Compare implementation against both owner references.

Evaluate:

-   page hierarchy;
-   topology dominance;
-   site-card placement;
-   aggregate tile prominence;
-   full-tile health treatment;
-   spacing;
-   drawer placement;
-   DATA/OOB visual grouping;
-   chart placement;
-   bright CloudVision design;
-   absence of removed blocks.

Do not chase pixel-perfect demo text/data.

Do preserve the reference interaction and visual hierarchy.

------------------------------------------------------------------------

# 110. Frontend quality gates

Use the repository's actual commands.

Record exact results for the applicable equivalents of:

``` text
frontend unit/component tests
TypeScript typecheck
ESLint
Prettier/format check
production Vite build
git diff --check
```

Do not claim a command passed without output evidence.

If a full suite contains a pre-existing unrelated failure, separate it
clearly from Phase 20 results.

------------------------------------------------------------------------

# 111. Backend regression gates

Phase 20 is primarily frontend, but its API dependency is Phase 19.

Run the relevant Phase 19/DCI API tests if the repository's normal phase
workflow expects cross-boundary verification.

Do not modify backend health logic merely to make a frontend test
easier.

------------------------------------------------------------------------

# 112. Browser/manual acceptance

Where the execution environment supports browser testing, verify the
real page interactively.

At minimum:

-   default DCI route;
-   pair selection;
-   drawer close;
-   refresh;
-   time range;
-   chart hover/tooltips;
-   keyboard pair selection;
-   narrower viewport;
-   source/error state if reproducible.

Screenshots may be used as acceptance evidence but are not a substitute
for semantic tests.

------------------------------------------------------------------------

# 113. Security checks

Verify:

-   no Grafana token in frontend source;
-   no Grafana token in network requests from browser;
-   no secret in built bundle;
-   no direct credentialed Grafana URL;
-   API errors do not expose secret-bearing source details.

Phase 20 should only call CloudVision backend endpoints.

------------------------------------------------------------------------

# 114. Git safety

During implementation:

-   do not `git clean`;
-   do not reset owner changes;
-   do not discard unrelated work;
-   do not stage unrelated files;
-   do not commit;
-   do not push;
-   do not rewrite history.

Unless the owner separately authorizes publication, leave Phase 20 as
reviewed working-tree changes.

Record before/after:

``` text
git status --short
git diff --stat
git diff --check
```

------------------------------------------------------------------------

# 115. Out of scope

Phase 20 must not:

-   implement Grafana authentication;
-   implement Grafana ingestion;
-   duplicate Phase 19 normalization;
-   duplicate pair-health logic;
-   add a second DCI database schema;
-   implement a generic network-monitoring platform;
-   query Grafana directly from React;
-   use WhatsApp for DCI status;
-   use ServiceNow for DCI status;
-   infer topology from screenshots;
-   infer geography from site names;
-   restore removed KPI cards;
-   implement Phase 21 Cloud Teams;
-   redesign unrelated CloudVision pages;
-   commit/push without explicit authorization.

------------------------------------------------------------------------

# 116. Required deliverables

The Phase 20 implementation should leave the repository with:

1.  production DCI route/page;
2.  dynamic four-site topology presentation;
3.  sparse pair rendering;
4.  deterministic topology geometry;
5.  aggregate pair tiles;
6.  whole-tile health treatment;
7.  selected-pair interaction;
8.  right-side pair-detail drawer;
9.  DATA/OOB line sections;
10. individual line status/measurement rows;
11. source/freshness/error states;
12. shared time-range integration;
13. source-backed historical charts;
14. responsive behavior;
15. keyboard/accessibility behavior;
16. automated tests;
17. live/manual acceptance evidence where available;
18. no hard-coded production/demo identities.

------------------------------------------------------------------------

# 117. Required final implementation report

The final implementation report must contain the following sections.

## A. Repository/base

Report:

-   branch;
-   HEAD;
-   Phase 19 acceptance evidence;
-   initial `git status --short`;
-   existing DCI route discovered;
-   existing shared components reused.

## B. Phase 19 API contract consumed

Report:

-   topology route/model;
-   pair-detail route/model;
-   history route/model;
-   source/freshness fields;
-   pair-state enum;
-   line-state enum;
-   measurement representation.

Do not report Grafana secrets.

## C. UI architecture

Report:

-   page component;
-   topology components;
-   geometry approach;
-   pair tile;
-   drawer;
-   line sections;
-   chart architecture;
-   query/state management.

## D. Dynamic topology proof

Report proof that:

-   site names are dynamic;
-   pair relationships are dynamic;
-   zero-line pair is absent;
-   multiple circuits per pair work;
-   all-six-pair geometry does not break;
-   no full-mesh generation exists.

## E. Status/freshness proof

Report:

-   HEALTHY mapping;
-   PARTIAL mapping;
-   CRITICAL mapping;
-   UNKNOWN mapping;
-   stale behavior;
-   missing metric behavior.

## F. Pair-detail proof

Report:

-   physical right-side drawer;
-   dynamic heading;
-   DATA/OOB sections;
-   all returned lines;
-   line status;
-   optional measurements;
-   loading/error/close behavior.

## G. Historical charts

Report:

-   chart families actually rendered;
-   Phase 19 metrics used;
-   units;
-   time-range behavior;
-   unavailable metrics;
-   additional source-backed graphs, if any.

## H. Accessibility/responsive

Report:

-   keyboard interaction;
-   focus behavior;
-   color-independent state;
-   RTL/bidi handling;
-   tested viewport classes.

## I. Verification

Report exact commands/results for:

-   targeted tests;
-   full applicable frontend tests;
-   typecheck;
-   lint;
-   format;
-   build;
-   relevant Phase 19 regressions;
-   `git diff --check`.

## J. Visual acceptance

Describe comparison with:

``` text
PHASE_20_REFERENCE_OVERVIEW.png
PHASE_20_REFERENCE_PAIR_DETAIL.png
```

List any deliberate differences and why they are required by real
application constraints.

## K. Remaining risks

List only real unresolved issues.

Do not hide blockers as "future improvements."

## L. Final Git state

Report:

``` text
git status --short
git diff --stat
```

and explicitly state:

``` text
NO COMMIT.
NO PUSH.
```

unless separately authorized.

------------------------------------------------------------------------

# 118. Definition of done

Phase 20 is complete only when all of the following are true:

-   the DCI page is inside the existing CloudVision bright-mode shell;
-   Hebrew RTL is correct;
-   topology is the dominant page surface;
-   exactly the Phase 19-returned sites are represented;
-   only real Phase 19-returned pairs are drawn;
-   zero-line pairs are absent;
-   no full mesh is generated;
-   arbitrary site names work;
-   arbitrary line names work;
-   multiple circuits per pair work;
-   aggregate pair tiles show dynamic counts;
-   the whole tile communicates Phase 19 pair state;
-   status is not color-only;
-   selected pair remains visually identifiable;
-   right-side detail drawer opens while topology context remains;
-   drawer lists all real lines;
-   DATA/OOB are separated;
-   UP/DOWN/UNKNOWN are distinct;
-   stale is not shown as healthy;
-   absent family is not shown as down;
-   unavailable metrics are not shown as zero;
-   historical charts use Phase 19 data;
-   shared time range uses the accepted contract;
-   historical range does not redefine current topology;
-   source failure is distinct from empty topology;
-   selected-pair disappearance is handled;
-   desktop/tablet/mobile critical layouts do not break;
-   accessibility interactions work;
-   removed KPI/health/summary/alerts blocks remain removed;
-   no production demo constants remain;
-   no browser Grafana credential exists;
-   tests/typecheck/lint/format/build pass;
-   visual/manual acceptance is completed where environment permits.

------------------------------------------------------------------------

# 119. Owner acceptance checklist

## Visual structure

-   [ ] Bright CloudVision shell preserved.
-   [ ] Hebrew RTL preserved.
-   [ ] Topology occupies the majority of the main DCI surface.
-   [ ] Historical charts remain below topology.
-   [ ] Old KPI strip is absent.
-   [ ] Old DCI Health card is absent.
-   [ ] Old Link Summary card is absent.
-   [ ] Old Active Alerts card is absent.

## Dynamic topology

-   [ ] Four site identities come from Phase 19.
-   [ ] Site names are not hard-coded.
-   [ ] Pair relationships are not hard-coded.
-   [ ] Zero-line pairs are absent.
-   [ ] Full mesh is not assumed.
-   [ ] Multiple circuits per pair are supported.
-   [ ] All-six-pair geometry remains usable.

## Pair status

-   [ ] HEALTHY whole-tile treatment.
-   [ ] PARTIAL whole-tile treatment.
-   [ ] CRITICAL whole-tile treatment.
-   [ ] UNKNOWN whole-tile treatment.
-   [ ] Text/ARIA communicates state in addition to color.
-   [ ] Frontend does not recalculate pair health.

## Pair drawer

-   [ ] Opens from aggregate tile.
-   [ ] Opens on physical right on desktop.
-   [ ] Topology remains visible.
-   [ ] Dynamic pair heading.
-   [ ] DATA section correct.
-   [ ] OOB section correct.
-   [ ] DATA-only pair correct.
-   [ ] OOB-only pair correct.
-   [ ] All real lines visible.
-   [ ] UP/DOWN/UNKNOWN line states correct.
-   [ ] Missing measurements remain unavailable.
-   [ ] Escape/close/focus behavior correct.

## Historical data

-   [ ] Shared time range reused.
-   [ ] Throughput chart source-backed when available.
-   [ ] Utilization chart source-backed when available.
-   [ ] Latency chart source-backed when available.
-   [ ] Failure/outage view source-backed when implemented.
-   [ ] No invented chart.
-   [ ] No direct Grafana browser query.
-   [ ] Application timezone respected.

## Resilience

-   [ ] Loading does not imply status.
-   [ ] Source failure is not rendered as empty topology.
-   [ ] Stale is distinct from DOWN.
-   [ ] Four-site mismatch is explicit.
-   [ ] Selected pair disappearance is handled.
-   [ ] Pair-detail failure is localized.
-   [ ] History failure does not destroy topology.

## Engineering

-   [ ] Existing design system reused.
-   [ ] Existing query library reused.
-   [ ] Existing chart library reused where possible.
-   [ ] Existing drawer/dialog primitive reused where possible.
-   [ ] No unnecessary graph-layout dependency.
-   [ ] Tests pass.
-   [ ] Typecheck passes.
-   [ ] Lint passes.
-   [ ] Format check passes.
-   [ ] Production build passes.
-   [ ] `git diff --check` passes.
-   [ ] No commit/push without explicit owner authorization.

------------------------------------------------------------------------

# 120. Architectural handoff

The desired final boundary is:

``` text
Grafana / monitoring complexity
            ↓
Phase 19
source access + normalization + persistence + current truth
            ↓
stable typed CloudVision DCI API
            ↓
Phase 20
topology + interaction + charts + accessibility
```

Phase 20 is successful when the frontend can be visually rich without
knowing how Grafana works.

If a React component needs:

-   a Grafana panel ID;
-   a Grafana token;
-   a datasource query;
-   a source-specific status encoding;
-   a source-specific DATA/OOB encoding;
-   a pair-health formula;

the Phase 19/20 boundary has been violated.

The Phase 20 page should know **what** the DCI state is and **how to
present it**, not **how Grafana proved it**.
