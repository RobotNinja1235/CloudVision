# Phase 20 — DCI Topology and Statistics Page: implementation notes

Status: **Implemented, fixture-verified and live-verified against the Phase 19
API. Not accepted.** Phase 19 itself has all nine review findings remediated and
still awaits its final independent check; the owner chose to start Phase 20
before that check. No backend file changed in this phase.

Live use found one thing the page explained badly (§9): editing only one of the
two rows that describe a circuit makes it UNKNOWN, by Phase 19's rule, and the
page said "the source reported unknown". The wording is fixed here. Telling that
case apart from the others needs a Phase 19 change that is recommended, not made.

The configured Grafana source reports line inventory and up/down status only,
so the page draws status: pair health, every circuit's state, lines down over
time and outages. Capacity, throughput, utilisation and latency are shown as
**not reported by the source**, never as a zero and never as a drawn series
(§6).

`PROJECT_SPEC.md` and `PHASES.md` were not edited by this phase.

## 1. Base and scope

| Item | Value |
| --- | --- |
| Branch | `phase-19-dci-grafana` (HEAD `3c1bfe9`). Phase 19's work is uncommitted in the same working tree; Phase 20's files are listed in §8 so the two can be committed separately |
| Phase 19 contract | `GET /api/dci/topology`, `GET /api/dci/pairs/{pair_id}`, `GET /api/dci/history?from&to&timezone[&pair]` (`app/schemas/dci.py`) |
| Route | `/dci`, the existing navigation destination. It was the last placeholder; no navigation destination resolves to the placeholder any more |
| Backend | Unchanged. No migration |

## 2. What the page consumes

| Field | Use |
| --- | --- |
| `sites[]` | One card each. Four sites use the map; any other count uses the list (§4) |
| `pairs[]` | One path and one tile each. A pair the API did not return is drawn nowhere |
| `pair.state`, `pair.reason` | The tile's fill, glyph and word; the drawer's summary. Never derived in the browser |
| `pair.families`, counts | Line counts, DATA/OOB counts and the per-site sums on the cards (addition only) |
| `line.*` | Every circuit in the drawer, grouped by the API's `family`; `unknown_reason` explains an UNKNOWN |
| `source.*` | Banners: not configured, never published, stale by the backend's threshold, failed last attempt, unexpected site count |
| `published_run_id` | Tells a genuine refresh between two responses from a contradiction (§4) |
| `history.series`, `outages` | Status charts and the outage table |
| `available_metrics`, `unavailable_metrics` | Which measurements exist; today none |

Measurements are typed `null` by the API. The page accepts a future
`{value, unit}` shape and renders it when present (a real `0` is shown as `0`);
the validator rejects anything else.

## 3. Architecture

`frontend/src/features/dci/`:

| Module | Responsibility |
| --- | --- |
| `geometry.ts` | Pure layout: slot per site, one path and tile per real pair, collision-free tile placement |
| `DciTopology.tsx` | The topology panel: map (HTML cards, SVG paths, button tiles) and list view |
| `DciPairDrawer.tsx` | The selected pair's circuits, on the physical right |
| `DciHistory.tsx`, `DciHistoryCharts.tsx`, `history.ts` | The history section: status charts, outage table, unavailable metrics |
| `presentation.ts` | Lookups, labels, count sums, snapshot comparison. No state decisions |
| `labels.ts`, `formatting.ts`, `source.ts`, `icons.tsx` | Words, application-timezone formatting, source banners, state glyphs |

Plus `src/types/dci.ts`, `src/api/dci.ts` (queries) and `src/api/dciValidate.ts`
(shape and same-snapshot invariants), and `src/pages/DciPage.tsx`, which owns
selection, history scope and refresh.

## 4. Decisions

| Concern | Decision |
| --- | --- |
| Health | Drawn exactly as sent. A test gives a pair with every line up and state `CRITICAL`; the tile is critical |
| Sparse topology | Paths and tiles exist only for returned pairs. Four slots have six geometric templates; a template is drawn only when a real pair occupies it |
| Slots | Assigned from site **keys** in code-point order, in Hebrew reading order (first key top-right). Response order and display-name changes move nothing. Names never imply geography |
| Tile placement | Perimeter tiles at their midpoint. A lone diagonal's tile at the centre. When both diagonals exist, each tile moves along its own diagonal until the two sit side by side (above the crossing, else below), checked against every card and tile. Pinned for all 64 pair subsets at ten widths |
| Width | The stage follows its container above 780 px and scrolls horizontally below it, so the arrangement is never squeezed into overlap |
| Site count ≠ 4 | Four slots cannot honestly hold another number. The page switches to the list view, disables the map, and a banner states the reported and expected counts. Nothing is invented or hidden |
| Tiles | Whole-tile fill per state, plus a state word and a distinct glyph (tick, half disc, cross, dashed ring). Accessible name: `A ↔ B: state, N קווים, exceptions` |
| Drawer | Non-modal `role="dialog"` on the **physical** right (`right: 0`, `margin-right` on the page). Content shifts at ≥ 1100 px; below that it overlays the page and the navigation, so its title and close button stay reachable. Focus moves to its heading; Escape and the close button close it; focus returns to the originating tile, or to the topology heading if the pair left |
| Absent family | Shown as "no lines of this family - not a failure", never as down |
| Races | Pair detail is keyed by pair id with no placeholder data, so a late answer for the previous pair can never fill the current drawer |
| Two snapshots | If the drawer and the topology describe different `published_run_id`s, the older one is refetched once. Same publication with different counts is shown as a contradiction and not repaired |
| Disappearance | A pair missing from a *successful* topology closes the drawer with a notice. Gone is not down. A failed refresh never counts as disappearance |
| Refresh | Topology and pair detail poll every minute, history every five (one timer per query, owned by TanStack Query). Manual refresh invalidates all three. A failed refresh keeps the last topology, dims it and says when it was received |
| Freshness | Only the backend's `is_stale` and states. Two clocks, named apart (§9): the page refreshes every minute from what CloudVision stored, and the header shows when Grafana was last read (`source.published_at`). Ages are computed between two server instants, never from the browser clock |
| Current vs history | The shared range reaches only the history section. Changing it refetches history and nothing else (tested) |
| History scope | One filter, "היקף ההיסטוריה": all pairs or one, mapped to the API's `pair` parameter. The drawer can set it. Site and status filters were not added: the API has no site scope, and hiding real pairs from a six-pair map answers no question |
| History charts | Lines seen down and outage starts per bucket. A bucket with no observation is a grey "no observations" bar, distinct from a zero. The coverage count is in each chart's table |
| Outages | Start: confirmed, first seen down, or before the range. End: recovered, evidence lost, still down. Duration only as the API's bounds. Truncation is stated; bucket totals are complete regardless |
| Range limit | The API refuses more than 93 local days with 422; the page says so instead of failing |
| Removed blocks | Total capacity, average utilisation, active sites/links, average latency, DCI health, link summary and active alerts are absent (tested). Source banners appear only when something needs saying |
| Words | `נפילה` for a line going down. `תקלה` and `בעיה` name ServiceNow Incidents and Problems elsewhere in the product |

## 5. Evidence

**Automated** (`npm run test:run`, `tsc -b --noEmit`, `eslint .`):

- `tests/DciPage.test.tsx` (54): shell and removed blocks; API-only traffic;
  sparse rendering for 0–6 pairs; site sums; whole-tile states; backend state
  taken as given; measured zero vs missing; drawer grouping, focus, Escape,
  toggle, absent family, UNKNOWN reasons (stale, and a two-directions
  disagreement that must not be called "the source said unknown"); the
  A-then-B race; disappearance;
  404; same-publication contradiction; newer-publication refetch; stale,
  unconfigured, failed-attempt and 3/5-site banners; failed refresh; failed
  first load; history range and scope requests; drawer-to-history; 422; empty
  and partial evidence; the outage table; truncation; unavailable metrics; list
  view; the two clocks in the header; and a scan proving no demo site, line or
  dashboard name exists under `src/`.
- `tests/dciGeometry.test.ts` (30): slots, the six templates, every pair
  subset, no overlap or out-of-stage tile at ten widths, diagonal tiles on their
  own diagonals, determinism, keyboard order.
- `tests/dciValidate.test.ts` (36): each contradiction is refused, each shape
  error rejected.
- `tests/dciContrast.test.ts` (18): the state colours are read out of
  `global.css` and every text pair the page uses must reach WCAG AA 4.5:1 (the
  selection ring 3:1). A pale amber text token fails it - checked by mutation.
- Contract tests elsewhere still pass: chart motion coverage, terminology, the
  shared layout layer. The three placeholder tests that used `/dci` now check
  the placeholder component directly.

**Browser** (`node scripts/capture-dci.mjs`, headless Chrome, synthetic data,
`Date` frozen): 13 states in `captures/` - the two reference states with
stacked comparisons (`DCI-01.compare.png`, `DCI-02.compare.png`), all six
pairs, no pairs, stale, five sites, list view, drawer at 1280 and 1000 px,
mobile with and without the drawer, and the full page. The overview captured
with the browser in Los Angeles is byte-identical to the one in Jerusalem.

**Live** (real frontend, real API on port 8000, the demo Grafana behind it):

- `node scripts/capture-dci.mjs --live=http://localhost:5173 --out=<dir>` -
  captures kept outside the repository. Four sites, five pairs, `HFA-DC1 ↔
  JLM-DC1` absent; the drawer lists every circuit with DATA/OOB matching the
  API; the history shows the long-running outages with unconfirmed starts and
  the days without observations as grey bars.
- `node scripts/check-dci-live.mjs` - 31 checks in real Chrome, read-only: one
  tile and one path per API pair, each tile's class and word following the
  API's state; no tile or card overlapping another in the measured layout;
  keyboard order top-to-bottom, right-to-left; Enter opens the drawer, the
  drawer's right edge is the viewport's right edge in the RTL page (960 to 1344
  at 1344 px), focus lands on its heading, it lists every API line; Escape
  closes it and returns focus to the tile; no sideways page scroll and a
  reachable close button at 1344, 1100, 1000, 800 and 390 px; every request goes
  to the frontend or the CloudVision API and none to a Grafana host; no console
  error.
- A live state that matches the acceptance list: after the owner's edit
  (§9) the pair HFA-DC1 ↔ TLV-DC2 is CRITICAL (`oob_family_down`) - both OOB
  circuits down, DATA up - drawn red, with the family called out in the drawer.

**Bundle**: the production build contains no Grafana URL and no token; the
offline scan passes.

**Backend, unchanged and still green**: the Phase 19 DCI, logging and scheduler
tests - 282 passed.

## 6. Deliberate differences from the references

- No Tbps or ms on tiles, no capacity or utilisation on site cards, and no
  throughput/utilisation/latency charts: the source reports none of them. Tiles
  show state, line count and exceptions; cards show real peers and circuits;
  the chart row shows lines down, outage starts and the unreported metrics.
- No site location line: the source has none.
- A dotted grid instead of a world map: a map would imply geography the data
  does not contain.
- No zoom buttons: the stage has a fixed, collision-checked layout and scrolls
  on narrow screens.
- Filters: the shared range and the history scope. The reference's site,
  link and status selects have no API meaning (§4).
- Each chart has no range dropdown of its own: the page has one shared range.

## 7. Not verified

- **Measurements.** None exists to render; the rendering path is tested with
  fixtures only.
- **Company Grafana.** Only the demo source has been seen live.
- **Screen readers.** Names, roles, focus and Escape are tested in jsdom and
  the layout in Chrome; no manual screen-reader pass was made.
- **Charts to assistive technology** rely on each chart's data table, as on the
  other dashboards.

## 8. Files

New: `frontend/src/types/dci.ts`, `frontend/src/api/dci.ts`,
`frontend/src/api/dciValidate.ts`, `frontend/src/features/dci/*`,
`frontend/src/pages/DciPage.tsx`, `frontend/tests/DciPage.test.tsx`,
`frontend/tests/dciGeometry.test.ts`, `frontend/tests/dciValidate.test.ts`,
`frontend/tests/dciFixtures.ts`, `frontend/tests/dciContrast.test.ts`,
`frontend/scripts/capture-dci.mjs`, `frontend/scripts/check-dci-live.mjs`,
`frontend/scripts/dci-fixtures.mjs`, `docs/phases/20/captures/*`, this note.

Changed: `frontend/src/App.tsx` and `frontend/src/navigation/routes.ts` (the
route), `frontend/src/features/statistics/StatisticsHeader.tsx` (an optional
`filters` slot inside the shared filter card; other pages pass nothing),
`frontend/src/styles/global.css` (a `dci-` section appended), and three tests
that used `/dci` as the example of an unbuilt page.

## 9. Live finding: one edited row of a two-row circuit

**What happened.** The demo dashboard lists every circuit twice, once from each
end (the link's `reported_as` records both orientations). The owner changed
DCI-020 from up to down in Grafana, in one of its two rows. The next publication
showed the circuit as UNKNOWN rather than DOWN, and kept doing so for an hour;
the pair HFA-DC1 ↔ TLV-DC2 was UNKNOWN with it. The Knowledge Sources popup said
"last synced 00:53" and the page said it refreshed every minute, so it looked as
if the system had missed the edit.

**What the data shows** (development database, read-only):

- DCI-020 changed `up → unknown` at 00:53:49 (run 4503), the first publication
  after the edit, so the edit reached CloudVision within one poll. It changed
  `unknown → down` at 01:53:49 (run 4558), once the other row was changed too.
- Every run from 4503 to 4556 recorded `diagnostics.status_conflicts = 1`: one
  circuit whose two rows disagreed at the same instant. No run before or after
  records one.
- The latest run (04:48:49): 16 up, 4 down, 0 unknown. A source dry-run after
  the fix reports only `duplicate_rows: 20`.

Nothing failed to sync. The source was read on schedule and the edit arrived;
Phase 19 did what it is specified to do - when the two ends of one circuit
disagree at the same instant, "neither is chosen" and the state is UNKNOWN.

**What this phase explained badly, and now says better:**

1. The drawer said "המקור דיווח מצב לא ידוע". The source reported nothing of
   the kind. Phase 19 gives one reason, `reported_unknown`, to an unrecognised
   status value, an explicit unknown and a two-directions disagreement, so the
   page cannot tell them apart. It now says "אין מצב חד-משמעי מהמקור: ערך שאינו
   מוכר, או ששני כיווני הקו מדווחים מצבים שונים", and the "last reported:
   unknown" parenthetical, which repeated the state it explained, is gone.
2. The header said "רענון אוטומטי כל דקה, נבדק ב-00:55". Refreshing the page
   re-reads what CloudVision stored. Grafana is read by the server on its own
   schedule (every 5 minutes by default, `GRAFANA_SYNC_INTERVAL_MINUTES`), so a
   change in Grafana shows after the next publication plus up to a minute for the
   page. The card now says "הדף מתרענן כל דקה" and "נתוני Grafana מ-HH:MM" (the
   publication time); the button's title says it does not read Grafana; and the
   other "כפי שנבדק ב-" phrases now say "כפי שהתקבל ב-" or "לפי הפרסום האחרון
   מהמקור".

**Recommended, not done** - a Phase 19 contract change, and Phase 19 awaits its
final review: give a disagreement its own reason, `conflicting_reports`,
recorded on the observation when it is written (at ingest the information
exists: `status_conflicts` and the link's `reported_as`), so the drawer can say
"the two ends of this circuit report different states" instead of listing
possibilities. Optionally expose the polling interval in `source`, so the page
can say how long a change takes to appear. A "read now" button would need a
write-like endpoint and an authorisation decision; it is not proposed here.

**Operating note.** To test a status change on the demo dashboard, edit both
rows of the circuit.

## 10. Revision, 2026-10-01: the owner's review of the shipped page

What changed after the owner used the page, in the order they asked. The state
rules behind it are in Phase 19 notes §10.

1. **Title and header.** The statistics header is gone. The page opens with a
   plain title, "קווי הDCI", and one line under it, "ניטור קווי הDCI בין חוות
   השרתים". The background is unchanged. (The owner's text had no hyphen between
   the prefix and the acronym; the product's own spelling, e.g. "מקור ה-DCI", is
   used.)
2. **Filters** (the shared range selector and the history scope) moved into the
   history section's own header, beside "היסטוריה בטווח שנבחר" - they are that
   section's controls and reach nothing above it. A custom range widens the card on
   its leading edge, as on the other dashboards.
3. **The refresh card is gone**, button and "נתוני Grafana מ-…" included. The age
   of the source's reading is said once, under the topology heading
   ("פרסום אחרון מהמקור: 12:00:00 (לפני פחות מדקה)"). The page still re-reads what
   CloudVision stored every minute; it simply no longer implies it read Grafana.
4. **Redundancy states in the map.** Five states: תקין, חלקי, **בסיכון** (new,
   orange, one line left), **השבתה** (was "קריטי"; a solid strong red tile with
   white text), לא ידוע. Each tile says how many lines of each family are up
   ("DATA 2/3 · OOB 1/1"), toned by the backend's family state. Each state has its
   own glyph shape - the new one is a triangle, the only non-circle - so colour is
   never the only signal.
5. **When a line fell.** A line that is down shows one thing: "ירד ב-dd/mm hh:mm"
   and how long ago. The "last change" text and per-line history are gone; the
   history section is where history lives.
6. **Each data centre opens.** A site card is a button that opens a drawer on the
   same surface as the pair drawer (non-modal, right side, Escape closes, focus
   returns): the worst state among its connections, how many connections and lines
   end there, and each connection - worst first - with its ratios and its down
   lines. A connection opens that pair's drawer; one drawer is open at a time. A
   site with no connection says so and is not called healthy.
7. **The two centre tiles** of the diagonals are each raised 76 px (two
   centimetres at the CSS reference of 96 px per inch) along their own line toward
   its upper end, shortened in steps when that would touch a card or a tile. The
   tiles are 156 px wide, up from 140, so the two ratio chips fit.

**Tests.** `tests/DciPage.test.tsx`, `dciValidate.test.ts`, `dciGeometry.test.ts`,
`dciContrast.test.ts`, `dciFixtures.ts`. The contrast test reads the colour tokens
out of `global.css` and also covers the white-on-red outage fill and the ratio
chips on every tile.

**Scripts.** `frontend/scripts/dci-fixtures.mjs` follows the revised contract (all
five states, `down_lines`). The Phase 20 capture images under `captures/` were not
regenerated; they show the page as it was reviewed.

## 11. Revision, 2026-10-01 (second round): hours, colour, wording, history

What the owner asked for after using the first revision, in the order they asked. The
history granularity behind the hour presets is Phase 19 notes §11.

1. **Hour presets and times in the custom range.** The page's range selector offers
   "שעה אחרונה", "3 שעות אחרונות" and "12 שעות אחרונות" in addition to the usual
   presets, and a custom range's "מתאריך" and "עד תאריך" hold a day **and a time**
   (`datetime-local`, to the minute). The end is exclusive - "until 15:00" is the
   instant 15:00 - and must fall after the start, which is said rather than answered
   with an empty history. The selector is the shared component; what is the DCI page's
   own is the state behind it (`useDciRange`), because the other dashboards share one
   selection through the shell and an hour preset on a page of Changes would filter by
   an hour it cannot name. While an hour preset is selected the clock is read again
   every minute, so "the last hour" keeps being the last hour, and the history is
   asked again with it. The history filter card is the one place the narrow date
   fields of the other dashboards do not apply: two fields with a time need the room.
2. **A connection's line is the colour of its tile.** The line between two data
   centres takes the hue of the tile on it (`--dci-*-line`, a stronger hue of each state
   so a graphic reads on the pale canvas - 3:1, enforced by `dciContrast.test.ts`).
3. **The circuit glyph replaces "↔".** Between two data-centre names the page draws a
   ring at each end and a line with heads at both ends (`PairGlyph`, inline SVG in
   `currentColor`, `aria-hidden` - the names beside it say what it means).
4. **"סוג" instead of "משפחה"** everywhere on the page: the tiles' ratios, the drawers,
   the history, the accessible names.
5. **The sections under "טופולוגיית DCI" were redesigned.** The history is one
   section with a strip of four cards (outages that began, the peak number of lines
   seen down, the duration of outages whose two ends are both confirmed, and observation
   coverage), two charts in the colours the map uses for the same facts, one line for
   the metrics the source cannot supply (a limit, not a result), and an outage table
   whose start cell says "מאומת" when an earlier reading had the line up and says so
   plainly when the start is only the first time anyone saw it down. A period nobody
   observed is a grey "אין תצפיות" bar, not a zero.

**Tests.** `tests/DciPage.test.tsx`, `dciHours.test.ts`, `useDciRange.test.tsx`,
`dciContrast.test.ts`, `dciValidate.test.ts`, `TimeRangeSelector.test.tsx`. **Verified
live** against the running stack: the hour presets and the custom range with times,
the five-minute buckets, the coloured lines and the glyph.
