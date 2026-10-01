/**
 * Synthetic DCI responses for the Phase 20 screenshot review.
 *
 * Every site, line and number here is invented. They are shaped like the Phase
 * 19 API - the same fields, the same invariants the page validates - so the
 * captures exercise the real rendering path, and they deliberately use names
 * unlike the demo Grafana's so nothing can pass by matching a demo literal.
 *
 * `FROZEN_NOW` is the instant the capture script pins `Date` to; every `as_of`
 * and observation below is written relative to it.
 */

export const FROZEN_NOW = Date.parse("2026-10-01T09:00:30Z");
const AS_OF = new Date(FROZEN_NOW).toISOString();
const PUBLISHED_AT = new Date(FROZEN_NOW - 30_000).toISOString();
const minutesAgo = (minutes) => new Date(FROZEN_NOW - minutes * 60_000).toISOString();

export const SITES = [
  { key: "dc-a", display_name: "מרכז נתונים צפון" },
  { key: "dc-b", display_name: "DC East-01" },
  { key: "dc-c", display_name: "מרכז נתונים דרום" },
  { key: "dc-d", display_name: "West Campus DC" },
];

/**
 * The backend's rule for a family, restated for fixtures only - the page never
 * runs it. Lines rarely fail, so what a failure means is how many are left: one
 * line up with others down is `AT_RISK`, two or more up is `PARTIAL`.
 */
function family(up, down = 0, unknown = 0) {
  const count = up + down + unknown;
  const state =
    count === 0
      ? "ABSENT"
      : unknown > 0
        ? "UNKNOWN"
        : down === 0
          ? "UP"
          : up === 0
            ? "DOWN"
            : up === 1
              ? "AT_RISK"
              : "PARTIAL";
  return { state, line_count: count, up, down, unknown };
}

/** The backend's rule for a pair, in its precedence: outage, last line, unknown, partial. */
function pairState(data, oob) {
  const present = [
    ["DATA", data.state],
    ["OOB", oob.state],
  ].filter(([, state]) => state !== "ABSENT");
  const named = (wanted) => present.filter(([, state]) => state === wanted).map(([name]) => name);
  const down = named("DOWN");
  if (down.length === 2) return ["CRITICAL", "all_families_down"];
  if (down[0] === "DATA") return ["CRITICAL", "data_family_down"];
  if (down[0] === "OOB") return ["CRITICAL", "oob_family_down"];
  const atRisk = named("AT_RISK");
  if (atRisk.length === 2) return ["AT_RISK", "all_families_last_line"];
  if (atRisk[0] === "DATA") return ["AT_RISK", "data_family_last_line"];
  if (atRisk[0] === "OOB") return ["AT_RISK", "oob_family_last_line"];
  if (present.some(([, state]) => state === "UNKNOWN")) return ["UNKNOWN", "family_unresolved"];
  if (present.some(([, state]) => state === "PARTIAL")) return ["PARTIAL", "family_partial"];
  return ["HEALTHY", "all_lines_up"];
}

const ids = new Map();
function pairId(a, b) {
  const name = [a, b].sort().join("|");
  if (!ids.has(name)) ids.set(name, (0x1000 + ids.size).toString(16).padStart(16, "a"));
  return ids.get(name);
}

/** The line names `detail()` gives a family; the same names head `down_lines`. */
const LINE_NAMES = { DATA: "LINK-D", OOB: "LINK-M" };

/**
 * The lines that are down, named exactly as `detail()` names the rows: the UP
 * lines come first, so the DOWN ones carry the later indexes. Each fell some
 * minutes ago, and the first of them was only ever seen down.
 */
function downLines(id, data, oob) {
  const lines = [];
  for (const [name, counts] of [
    ["DATA", data],
    ["OOB", oob],
  ]) {
    for (let offset = 0; offset < counts.down; offset += 1) {
      const index = counts.up + offset;
      lines.push({
        key: `${id}/${name}/${index}`,
        display_name: `${LINE_NAMES[name]}${String(index + 1).padStart(2, "0")}`,
        family: name,
        since: minutesAgo(offset === 0 && name === "DATA" ? 8 : 95 + offset * 40),
        since_confirmed: !(offset === 0 && name === "OOB"),
      });
    }
  }
  return lines;
}

export function pair(a, b, data, oob, { stale = false } = {}) {
  const [state, reason] = pairState(data, oob);
  const id = pairId(a, b);
  return {
    id,
    site_a: a,
    site_b: b,
    state,
    reason,
    line_count: data.line_count + oob.line_count,
    data_count: data.line_count,
    oob_count: oob.line_count,
    families: { DATA: data, OOB: oob },
    down_lines: downLines(id, data, oob),
    newest_observed_at: stale ? minutesAgo(24) : PUBLISHED_AT,
    oldest_observed_at: stale ? minutesAgo(24) : PUBLISHED_AT,
    is_stale: stale,
    throughput: null,
    latency: null,
  };
}

function source(overrides = {}) {
  return {
    name: "grafana",
    configured: true,
    published_at: PUBLISHED_AT,
    published_run_id: 700,
    age_seconds: 30,
    freshness_threshold_seconds: 900,
    is_stale: false,
    last_attempt: {
      run_id: 700,
      status: "succeeded",
      started_at: minutesAgo(1),
      finished_at: PUBLISHED_AT,
      error_kind: null,
    },
    expected_site_count: 4,
    site_count: 4,
    ...overrides,
  };
}

export function topology(pairs, { sites = SITES, sourceOverrides = {} } = {}) {
  return {
    as_of: AS_OF,
    source: source({ site_count: sites.length, ...sourceOverrides }),
    sites,
    pairs,
    available_metrics: [],
  };
}

/**
 * Four perimeter pairs and one diagonal, one in each of the five states: healthy,
 * a partial one (a line down, two left), one line left of three, an outage, and
 * a diagonal whose reading is too old to say.
 */
export const OVERVIEW = topology([
  pair("dc-a", "dc-b", family(3), family(3)),
  pair("dc-b", "dc-d", family(3, 1), family(2)),
  pair("dc-a", "dc-c", family(1, 2), family(2)),
  pair("dc-c", "dc-d", family(0, 2), family(1)),
  pair("dc-a", "dc-d", family(1, 0, 1), family(1), { stale: true }),
]);

/** The selected pair: four DATA lines, one down with three left, and two OOB. */
export const SELECTED = pair("dc-a", "dc-b", family(3, 1), family(2));

/** All six pairs, as in the pair-detail reference. */
export const SIX = topology([
  SELECTED,
  pair("dc-b", "dc-d", family(2), family(2)),
  pair("dc-a", "dc-c", family(3), family(2)),
  pair("dc-c", "dc-d", family(1), family(1)),
  pair("dc-a", "dc-d", family(2), family(1)),
  pair("dc-b", "dc-c", family(2), family(1)),
]);

export const EMPTY = topology([]);

export const STALE = topology(
  [
    pair("dc-a", "dc-b", family(0, 0, 3), family(0, 0, 3), { stale: true }),
    pair("dc-b", "dc-d", family(0, 0, 2), family(0, 0, 2), { stale: true }),
    pair("dc-a", "dc-c", family(0, 0, 3), family(0, 0, 2), { stale: true }),
  ],
  {
    sourceOverrides: {
      published_at: minutesAgo(24),
      age_seconds: 24 * 60 + 30,
      is_stale: true,
      last_attempt: {
        run_id: 705,
        status: "failed",
        started_at: minutesAgo(4),
        finished_at: minutesAgo(4),
        error_kind: "connection_error",
      },
    },
  },
);

export const FIVE_SITES = topology(OVERVIEW.pairs, {
  sites: [...SITES, { key: "dc-e", display_name: "Edge Site 5" }],
});

export function detail(summary) {
  const lines = [];
  for (const name of ["DATA", "OOB"]) {
    const counts = summary.families[name];
    const states = [
      ...Array(counts.up).fill("UP"),
      ...Array(counts.down).fill("DOWN"),
      ...Array(counts.unknown).fill("UNKNOWN"),
    ];
    states.forEach((state, index) => {
      const unknown = state === "UNKNOWN";
      lines.push({
        key: `${summary.id}/${name}/${index}`,
        display_name: `${LINE_NAMES[name]}${String(index + 1).padStart(2, "0")}`,
        family: name,
        state,
        reported_state: unknown ? "UP" : state,
        unknown_reason: unknown ? "stale" : null,
        observed_at: unknown ? minutesAgo(24) : PUBLISHED_AT,
        age_seconds: unknown ? 24 * 60 + 30 : 30,
        is_stale: unknown,
        last_change:
          state === "DOWN"
            ? { from_state: "UP", to_state: "DOWN", not_before: minutesAgo(13), at: minutesAgo(8) }
            : index === 0
              ? {
                  from_state: "DOWN",
                  to_state: "UP",
                  not_before: minutesAgo(125),
                  at: minutesAgo(120),
                }
              : null,
        capacity: null,
        throughput: null,
        utilization: null,
        latency: null,
      });
    });
  }
  return { as_of: AS_OF, source: source(), pair: summary, lines };
}

const DOWN_BY_DAY = [0, 1, 1, 3, 2, 2, 1, 1];
const STARTS_BY_DAY = [0, 1, 0, 2, 0, 1, 0, 1];

/** Daily buckets tiling the requested range exactly, with a few outages. */
export function history(from, to, pairId = null) {
  const start = Date.parse(from);
  const end = Date.parse(to);
  const series = [];
  for (let at = start, index = 0; at < end; index += 1) {
    const next = Math.min(at + 86_400_000, end);
    const empty = index === 0;
    const linesDown = empty ? 0 : DOWN_BY_DAY[index % DOWN_BY_DAY.length];
    const down = linesDown * 40;
    series.push({
      start: new Date(at).toISOString(),
      end: new Date(next).toISOString(),
      observations: empty ? 0 : 5760,
      up: empty ? 0 : 5760 - down,
      down,
      unknown: 0,
      lines_observed: empty ? 0 : 20,
      lines_down: linesDown,
      outage_starts: empty ? 0 : Math.min(STARTS_BY_DAY[index % STARTS_BY_DAY.length], down),
    });
    at = next;
  }
  const outageAt = (hours) => new Date(end - hours * 3_600_000).toISOString();
  return {
    range: { start: from, end: to, timezone: "Asia/Jerusalem" },
    bucket: "day",
    pair_id: pairId,
    series,
    outages: [
      {
        link_key: "fixture-1",
        line: "LINK-D02",
        family: "DATA",
        pair_id: SELECTED.id,
        started_at: outageAt(50),
        start_not_before: outageAt(50.08),
        start_confirmed: true,
        started_before_range: false,
        last_down_observed_at: outageAt(49.5),
        recovered_at: outageAt(49.42),
        recovery_not_before: outageAt(49.5),
        recovery_confirmed: true,
        end: "recovered",
        evidence_gaps: 0,
        duration_seconds_at_least: 1800,
        duration_seconds_at_most: 2376,
      },
      {
        link_key: "fixture-2",
        line: "LINK-D01",
        family: "DATA",
        pair_id: OVERVIEW.pairs[3].id,
        started_at: outageAt(20),
        start_not_before: null,
        start_confirmed: false,
        started_before_range: false,
        last_down_observed_at: outageAt(0.1),
        recovered_at: null,
        recovery_not_before: null,
        recovery_confirmed: false,
        end: "down_at_range_end",
        evidence_gaps: 1,
        duration_seconds_at_least: null,
        duration_seconds_at_most: null,
      },
    ],
    outages_truncated: false,
    available_metrics: [],
    unavailable_metrics: ["capacity", "throughput", "utilization", "latency"],
  };
}
