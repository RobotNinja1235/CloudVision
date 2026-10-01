/**
 * Shapes the DCI page receives.
 *
 * Mirrors `app/schemas/dci.py` (Phase 19). The backend owns every operational
 * judgement in these types - which sites and pairs exist, each line's effective
 * state, freshness, the pair's health and the reason for it - and the page
 * formats them. Nothing on the frontend derives a state from other fields.
 *
 * **Measurements are `null` today.** The configured Grafana source reports no
 * capacity, throughput, utilisation or latency, and the API says so in its type
 * rather than with a zero. `DciMeasurement` is the shape the page renders when
 * a validated metric is added later; until then every measurement field is
 * `null` and the page shows it as unavailable, never as `0`.
 */

/**
 * The pair's health, worst first: `CRITICAL` (shown as "השבתה" - a family has no
 * line left), `AT_RISK` (a family is down to its last line), `UNKNOWN`,
 * `PARTIAL` (lines are down and redundancy remains) and `HEALTHY`.
 */
export type DciPairState = "HEALTHY" | "PARTIAL" | "AT_RISK" | "CRITICAL" | "UNKNOWN";
export type DciLineState = "UP" | "DOWN" | "UNKNOWN";
export type DciFamily = "DATA" | "OOB";
export type DciFamilyState = "UP" | "DOWN" | "PARTIAL" | "AT_RISK" | "UNKNOWN" | "ABSENT";

export type DciPairReason =
  | "data_family_down"
  | "oob_family_down"
  | "all_families_down"
  | "data_family_last_line"
  | "oob_family_last_line"
  | "all_families_last_line"
  | "family_unresolved"
  | "family_partial"
  | "all_lines_up";

export type DciUnknownReason =
  "no_observation" | "stale" | "reported_unknown" | "missing_from_inventory";

export type DciOutageEnd = "recovered" | "evidence_lost" | "down_at_range_end";

export type DciRunStatus = "running" | "succeeded" | "failed" | "partial";

export const DCI_PAIR_STATES: readonly DciPairState[] = [
  "HEALTHY",
  "PARTIAL",
  "AT_RISK",
  "CRITICAL",
  "UNKNOWN",
];
export const DCI_LINE_STATES: readonly DciLineState[] = ["UP", "DOWN", "UNKNOWN"];
/** The API orders families DATA first; so does every list on the page. */
export const DCI_FAMILIES: readonly DciFamily[] = ["DATA", "OOB"];
export const DCI_FAMILY_STATES: readonly DciFamilyState[] = [
  "UP",
  "DOWN",
  "PARTIAL",
  "AT_RISK",
  "UNKNOWN",
  "ABSENT",
];
export const DCI_PAIR_REASONS: readonly DciPairReason[] = [
  "data_family_down",
  "oob_family_down",
  "all_families_down",
  "data_family_last_line",
  "oob_family_last_line",
  "all_families_last_line",
  "family_unresolved",
  "family_partial",
  "all_lines_up",
];
export const DCI_UNKNOWN_REASONS: readonly DciUnknownReason[] = [
  "no_observation",
  "stale",
  "reported_unknown",
  "missing_from_inventory",
];
export const DCI_OUTAGE_ENDS: readonly DciOutageEnd[] = [
  "recovered",
  "evidence_lost",
  "down_at_range_end",
];
export const DCI_RUN_STATUSES: readonly DciRunStatus[] = [
  "running",
  "succeeded",
  "failed",
  "partial",
];

/** A source-backed value with its unit. Never synthesised by the page. */
export interface DciMeasurement {
  value: number;
  unit: string;
}

export interface DciLastAttempt {
  run_id: number;
  status: DciRunStatus;
  started_at: string;
  finished_at: string | null;
  error_kind: string | null;
}

/**
 * Where the current answer came from and how old it is.
 *
 * `is_stale` is the backend's monitoring freshness, evaluated against its own
 * clock and threshold. It is unrelated to how recently the browser fetched.
 */
export interface DciSourceStatus {
  name: string;
  configured: boolean;
  published_at: string | null;
  published_run_id: number | null;
  age_seconds: number | null;
  freshness_threshold_seconds: number;
  is_stale: boolean;
  last_attempt: DciLastAttempt | null;
  expected_site_count: number;
  site_count: number;
}

export interface DciSite {
  key: string;
  display_name: string;
}

export interface DciFamilySummary {
  state: DciFamilyState;
  line_count: number;
  up: number;
  down: number;
  unknown: number;
}

/**
 * A line that is down now, and since when.
 *
 * `since` is the first report of the line's *current* run of DOWN reports. How
 * often it flapped before that is deliberately not here: a line that fell ten
 * times today is shown by when it last fell, and the history section is where
 * the ten live. `since_confirmed` says an earlier report had it up - so the fall
 * happened after that report - and `false` means `since` is only the first time
 * anyone saw the line.
 */
export interface DciDownLine {
  key: string;
  display_name: string;
  family: DciFamily;
  since: string;
  since_confirmed: boolean;
}

/** One real site pair: it exists only because at least one circuit does. */
export interface DciPairSummary {
  id: string;
  site_a: string;
  site_b: string;
  state: DciPairState;
  reason: DciPairReason;
  line_count: number;
  data_count: number;
  oob_count: number;
  families: Record<DciFamily, DciFamilySummary>;
  /** The lines that are down now, DATA first. */
  down_lines: DciDownLine[];
  newest_observed_at: string | null;
  oldest_observed_at: string | null;
  is_stale: boolean;
  throughput: DciMeasurement | null;
  latency: DciMeasurement | null;
}

export interface DciTopologyResponse {
  as_of: string;
  source: DciSourceStatus;
  sites: DciSite[];
  pairs: DciPairSummary[];
  available_metrics: string[];
}

/** A line's most recent observed change: after `not_before`, by `at`. */
export interface DciLastChange {
  from_state: DciLineState;
  to_state: DciLineState;
  not_before: string;
  at: string;
}

export interface DciLineDetail {
  key: string;
  display_name: string;
  family: DciFamily;
  state: DciLineState;
  reported_state: DciLineState | null;
  unknown_reason: DciUnknownReason | null;
  observed_at: string | null;
  age_seconds: number | null;
  is_stale: boolean;
  last_change: DciLastChange | null;
  capacity: DciMeasurement | null;
  throughput: DciMeasurement | null;
  utilization: DciMeasurement | null;
  latency: DciMeasurement | null;
}

export interface DciPairDetailResponse {
  as_of: string;
  source: DciSourceStatus;
  pair: DciPairSummary;
  lines: DciLineDetail[];
}

export interface DciHistoryRange {
  start: string;
  end: string;
  timezone: string;
}

/**
 * One history bucket. `observations` of zero means *no evidence* for the
 * bucket, which is not the same statement as "nothing was down".
 */
export interface DciBucket {
  start: string;
  end: string;
  observations: number;
  up: number;
  down: number;
  unknown: number;
  lines_observed: number;
  lines_down: number;
  outage_starts: number;
}

export interface DciOutage {
  link_key: string;
  line: string;
  family: DciFamily;
  pair_id: string;
  /** Null when the line was already down before the range began. */
  started_at: string | null;
  start_not_before: string | null;
  start_confirmed: boolean;
  started_before_range: boolean;
  last_down_observed_at: string;
  recovered_at: string | null;
  recovery_not_before: string | null;
  recovery_confirmed: boolean;
  end: DciOutageEnd;
  evidence_gaps: number;
  duration_seconds_at_least: number | null;
  duration_seconds_at_most: number | null;
}

export type DciBucketSize = "five_minutes" | "fifteen_minutes" | "hour" | "day";

export const DCI_BUCKET_SIZES: readonly DciBucketSize[] = [
  "five_minutes",
  "fifteen_minutes",
  "hour",
  "day",
];

export interface DciHistoryResponse {
  range: DciHistoryRange;
  /**
   * The size of each point in `series`: five minutes up to three hours, a
   * quarter of an hour up to twelve, an hour up to three days, then a day.
   */
  bucket: DciBucketSize;
  pair_id: string | null;
  series: DciBucket[];
  outages: DciOutage[];
  outages_truncated: boolean;
  available_metrics: string[];
  unavailable_metrics: string[];
}
