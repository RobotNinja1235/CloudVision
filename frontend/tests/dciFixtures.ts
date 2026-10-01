/**
 * Test data for the DCI page. Every name here is invented for the tests - the
 * production code names no site, line or pair - and deliberately mixes Hebrew,
 * English and punctuation so nothing can pass by assuming a shape.
 */

import type {
  DciBucket,
  DciDownLine,
  DciFamily,
  DciFamilySummary,
  DciHistoryResponse,
  DciLineDetail,
  DciLineState,
  DciOutage,
  DciPairDetailResponse,
  DciPairReason,
  DciPairState,
  DciPairSummary,
  DciSite,
  DciSourceStatus,
  DciTopologyResponse,
} from "@/types/dci";

export const AS_OF = "2026-10-01T09:00:30Z";
export const PUBLISHED_AT = "2026-10-01T09:00:00Z";

export const SITES: DciSite[] = [
  { key: "site-east", display_name: "DC East-01" },
  { key: "site-north", display_name: "מרכז צפון" },
  { key: "site-south", display_name: "מרכז דרום (גיבוי)" },
  { key: "site-west", display_name: "West DC" },
];

export function source(overrides: Partial<DciSourceStatus> = {}): DciSourceStatus {
  return {
    name: "grafana",
    configured: true,
    published_at: PUBLISHED_AT,
    published_run_id: 100,
    age_seconds: 30,
    freshness_threshold_seconds: 900,
    is_stale: false,
    last_attempt: {
      run_id: 100,
      status: "succeeded",
      started_at: "2026-10-01T08:59:58Z",
      finished_at: PUBLISHED_AT,
      error_kind: null,
    },
    expected_site_count: 4,
    site_count: 4,
    ...overrides,
  };
}

/**
 * A family summary whose state follows from its counts, as the backend's does:
 * nothing known is `UNKNOWN`, nothing down is `UP`, nothing up is `DOWN`, exactly
 * one line up with others down is `AT_RISK` - the next failure is an outage - and
 * two or more up with some down is `PARTIAL`.
 */
export function family(up: number, down = 0, unknown = 0): DciFamilySummary {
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

/** When the fixture lines that are down fell: after the 08:50 report, by 08:55. */
export const FELL_AT = "2026-10-01T08:55:00Z";

/**
 * The lines of one family that the fixtures count as down, named as `linesFor`
 * names them: the UP lines come first, so the DOWN ones carry the later indexes.
 * The summary and the detail rows are made from the same readings, as the
 * backend's are, so each pair's `down_lines` is derived rather than typed twice.
 */
function downLinesOf(
  id: string,
  name: DciFamily,
  counts: DciFamilySummary,
  fell: Partial<DciDownLine>,
): DciDownLine[] {
  return Array.from({ length: counts.down }, (_, offset) => {
    const index = counts.up + offset;
    return {
      key: `${id}/${name}/${index}`,
      display_name: `${name}-${String(index + 1).padStart(2, "0")}`,
      family: name,
      since: FELL_AT,
      since_confirmed: true,
      ...fell,
    };
  });
}

export function pair(
  id: string,
  siteA: string,
  siteB: string,
  data: DciFamilySummary,
  oob: DciFamilySummary,
  state: DciPairState,
  reason: DciPairReason,
  overrides: Partial<DciPairSummary> = {},
): DciPairSummary {
  return {
    id,
    site_a: siteA,
    site_b: siteB,
    state,
    reason,
    line_count: data.line_count + oob.line_count,
    data_count: data.line_count,
    oob_count: oob.line_count,
    families: { DATA: data, OOB: oob },
    down_lines: [...downLinesOf(id, "DATA", data, {}), ...downLinesOf(id, "OOB", oob, {})],
    newest_observed_at: PUBLISHED_AT,
    oldest_observed_at: PUBLISHED_AT,
    is_stale: false,
    throughput: null,
    latency: null,
    ...overrides,
  };
}

/** Five of the six possible pairs: north and west have no line between them. */
export const HEALTHY_PAIR = pair(
  "a1a1a1a1a1a1a1a1",
  "site-east",
  "site-north",
  family(2),
  family(2),
  "HEALTHY",
  "all_lines_up",
);
/** One DATA line down with two left to carry the traffic: redundancy remains. */
export const PARTIAL_PAIR = pair(
  "b2b2b2b2b2b2b2b2",
  "site-east",
  "site-south",
  family(2, 1),
  family(1),
  "PARTIAL",
  "family_partial",
);
export const CRITICAL_PAIR = pair(
  "c3c3c3c3c3c3c3c3",
  "site-east",
  "site-west",
  family(0, 2),
  family(1),
  "CRITICAL",
  "data_family_down",
);
export const UNKNOWN_PAIR = pair(
  "d4d4d4d4d4d4d4d4",
  "site-north",
  "site-south",
  family(1, 0, 1),
  family(1),
  "UNKNOWN",
  "family_unresolved",
  { is_stale: true },
);
/**
 * One DATA line left of three: the next failure is an outage. It sits where
 * `DATA_ONLY_PAIR` does and is not in `PAIRS` - the fixture topology has exactly
 * one pair per pair of sites it connects - so a test that needs all five states
 * uses `ALL_FIVE_STATES`.
 */
export const AT_RISK_PAIR = pair(
  "a7a7a7a7a7a7a7a7",
  "site-south",
  "site-west",
  family(1, 2),
  family(2),
  "AT_RISK",
  "data_family_last_line",
);
/** DATA only: its OOB family is absent, which is not an outage. */
export const DATA_ONLY_PAIR = pair(
  "e5e5e5e5e5e5e5e5",
  "site-south",
  "site-west",
  family(3),
  family(0),
  "HEALTHY",
  "all_lines_up",
);

export const PAIRS = [HEALTHY_PAIR, PARTIAL_PAIR, CRITICAL_PAIR, UNKNOWN_PAIR, DATA_ONLY_PAIR];

/** One pair in each of the five states: the data-only pair gives way to the at-risk one. */
export const ALL_FIVE_STATES = PAIRS.map((item) => (item === DATA_ONLY_PAIR ? AT_RISK_PAIR : item));

export function topology(overrides: Partial<DciTopologyResponse> = {}): DciTopologyResponse {
  const sites = overrides.sites ?? SITES;
  return {
    as_of: AS_OF,
    source: source({ site_count: sites.length }),
    sites,
    pairs: PAIRS,
    available_metrics: [],
    ...overrides,
  };
}

/** One line row per counted line, consistent with the pair's own summary. */
export function linesFor(summary: DciPairSummary): DciLineDetail[] {
  const lines: DciLineDetail[] = [];
  for (const name of ["DATA", "OOB"] as DciFamily[]) {
    const counts = summary.families[name];
    const states: DciLineState[] = [
      ...Array<DciLineState>(counts.up).fill("UP"),
      ...Array<DciLineState>(counts.down).fill("DOWN"),
      ...Array<DciLineState>(counts.unknown).fill("UNKNOWN"),
    ];
    states.forEach((state, index) => {
      lines.push({
        key: `${summary.id}/${name}/${index}`,
        display_name: `${name}-${String(index + 1).padStart(2, "0")}`,
        family: name,
        state,
        reported_state: state === "UNKNOWN" ? "UP" : state,
        unknown_reason: state === "UNKNOWN" ? "stale" : null,
        observed_at: state === "UNKNOWN" ? "2026-10-01T08:30:00Z" : PUBLISHED_AT,
        age_seconds: state === "UNKNOWN" ? 1830 : 30,
        is_stale: state === "UNKNOWN",
        last_change:
          state === "DOWN"
            ? {
                from_state: "UP",
                to_state: "DOWN",
                not_before: "2026-10-01T08:50:00Z",
                at: "2026-10-01T08:55:00Z",
              }
            : null,
        capacity: null,
        throughput: null,
        utilization: null,
        latency: null,
      });
    });
  }
  return lines;
}

export function detailFor(
  summary: DciPairSummary,
  overrides: Partial<DciPairDetailResponse> = {},
): DciPairDetailResponse {
  return {
    as_of: AS_OF,
    source: source(),
    pair: summary,
    lines: linesFor(summary),
    ...overrides,
  };
}

export function bucket(start: string, end: string, values: Partial<DciBucket> = {}): DciBucket {
  const up = values.up ?? 0;
  const down = values.down ?? 0;
  const unknown = values.unknown ?? 0;
  return {
    start,
    end,
    observations: up + down + unknown,
    up,
    down,
    unknown,
    lines_observed: values.lines_observed ?? 0,
    lines_down: values.lines_down ?? 0,
    outage_starts: values.outage_starts ?? 0,
  };
}

/** Watched throughout: both ends confirmed, no gap, so it has bounds. */
export const RECOVERED_OUTAGE: DciOutage = {
  link_key: "k-partial-data-1",
  line: "DATA-02",
  family: "DATA",
  pair_id: PARTIAL_PAIR.id,
  started_at: "2026-09-30T05:05:00Z",
  start_not_before: "2026-09-30T05:00:00Z",
  start_confirmed: true,
  started_before_range: false,
  last_down_observed_at: "2026-09-30T05:10:00Z",
  recovered_at: "2026-09-30T05:15:00Z",
  recovery_not_before: "2026-09-30T05:10:00Z",
  recovery_confirmed: true,
  end: "recovered",
  evidence_gaps: 0,
  duration_seconds_at_least: 300,
  duration_seconds_at_most: 900,
};

/** First seen down, still down: no confirmed start, no duration. */
export const OPEN_OUTAGE: DciOutage = {
  link_key: "k-critical-data-1",
  line: "DATA-01",
  family: "DATA",
  pair_id: CRITICAL_PAIR.id,
  started_at: "2026-09-30T12:00:00Z",
  start_not_before: null,
  start_confirmed: false,
  started_before_range: false,
  last_down_observed_at: "2026-09-30T20:55:00Z",
  recovered_at: null,
  recovery_not_before: null,
  recovery_confirmed: false,
  end: "down_at_range_end",
  evidence_gaps: 1,
  duration_seconds_at_least: null,
  duration_seconds_at_most: null,
};

/** Down before the range; the evidence ends mid-range. */
export const CARRIED_OUTAGE: DciOutage = {
  link_key: "k-gone-1",
  line: "OOB-09",
  family: "OOB",
  pair_id: "f6f6f6f6f6f6f6f6",
  started_at: null,
  start_not_before: null,
  start_confirmed: false,
  started_before_range: true,
  last_down_observed_at: "2026-09-29T22:00:00Z",
  recovered_at: null,
  recovery_not_before: null,
  recovery_confirmed: false,
  end: "evidence_lost",
  evidence_gaps: 0,
  duration_seconds_at_least: null,
  duration_seconds_at_most: null,
};

export function history(overrides: Partial<DciHistoryResponse> = {}): DciHistoryResponse {
  return {
    range: {
      start: "2026-09-29T00:00:00+03:00",
      end: "2026-10-01T00:00:00+03:00",
      timezone: "Asia/Jerusalem",
    },
    bucket: "day",
    pair_id: null,
    series: [
      // No evidence at all for the first day: not a day of zeroes.
      bucket("2026-09-28T21:00:00Z", "2026-09-29T21:00:00Z"),
      bucket("2026-09-29T21:00:00Z", "2026-09-30T21:00:00Z", {
        up: 5700,
        down: 60,
        lines_observed: 20,
        lines_down: 3,
        outage_starts: 2,
      }),
    ],
    outages: [CARRIED_OUTAGE, RECOVERED_OUTAGE, OPEN_OUTAGE],
    outages_truncated: false,
    available_metrics: [],
    unavailable_metrics: ["capacity", "throughput", "utilization", "latency"],
    ...overrides,
  };
}
