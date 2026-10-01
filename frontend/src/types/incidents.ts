import { resolveTeamLabel } from "@/features/teams/identity";
import type { AppliedRange, BucketSize, MappingStatus } from "@/types/analytics";

/** Re-exported so the incident modules import one place. */
export type { MappingStatus };

/**
 * Shapes the Incident dashboard receives.
 *
 * Mirrors `app/schemas/incident_analytics.py`. Two properties of these types
 * are load-bearing and easy to lose in a refactor.
 *
 * **Axis metadata is per metric where the response is mixed.** `/summary` and
 * `/trend` each combine two different timestamps, so neither carries an
 * envelope axis — a single one would be a false claim about half the numbers.
 * `/by-team` and `/by-priority` filter on one column and do carry it.
 *
 * **Snapshot responses have no applied range.** They are not filtered by one,
 * and echoing the selected range onto them would invite exactly the misreading
 * the two-section split exists to prevent.
 */

/** Which business timestamp decided membership. */
export type IncidentTimeAxis = "opened" | "resolved_current_mirror";

export type IncidentAxisField = "opened_at" | "resolved_at";

export interface AxisMetadata {
  time_axis: IncidentTimeAxis;
  axis_field: IncidentAxisField;
}

export interface OpenedMetric {
  count: number;
  axis: AxisMetadata;
}

export interface ResolvedMetric {
  count: number;
  axis: AxisMetadata;
}

/**
 * The resolution average, with the counts that qualify it.
 *
 * `average_seconds` is `null` when nothing contributed — never `0`. The gap
 * between the two counts is where invalid intervals and rows without an
 * opening timestamp become visible.
 */
export interface ResolutionDurationMetric {
  average_seconds: number | null;
  qualifying_count: number;
  contributing_count: number;
  axis: AxisMetadata;
}

export interface IncidentSummaryResponse {
  applied_range: AppliedRange;
  opened: OpenedMetric;
  resolved: ResolvedMetric;
  resolution_duration: ResolutionDurationMetric;
}

export interface IncidentTeamBucket {
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  count: number;
}

/**
 * One priority value's share.
 *
 * `priority` is the raw mirrored integer. `sort_order` exists to make the
 * output deterministic; it is not a ranking, and no severity is implied.
 */
export interface PriorityBucket {
  priority: number | null;
  label: string;
  sort_order: number;
  count: number;
}

export interface IncidentTeamResponse {
  applied_range: AppliedRange;
  time_axis: IncidentTimeAxis;
  axis_field: IncidentAxisField;
  teams: IncidentTeamBucket[];
  total: number;
}

export interface IncidentPriorityResponse {
  applied_range: AppliedRange;
  time_axis: IncidentTimeAxis;
  axis_field: IncidentAxisField;
  priorities: PriorityBucket[];
  total: number;
}

export interface TrendPoint {
  bucket_start: string;
  opened: number;
  resolved: number;
}

export interface TrendSeries {
  key: "opened" | "resolved";
  label: string;
  axis: AxisMetadata;
  total: number;
}

export interface IncidentTrendResponse {
  applied_range: AppliedRange;
  timezone: string;
  bucket: BucketSize;
  points: TrendPoint[];
  series: TrendSeries[];
}

export interface StateBucket {
  state: number | null;
  label: string;
  display_value: string | null;
  count: number;
}

export interface OpenIncidentsResponse {
  captured_at: string;
  states: StateBucket[];
  total_open: number;
  unknown_active_count: number;
}

export interface OldestOpenIncident {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  opened_at: string;
  age_seconds: number;
}

export interface OldestOpenResponse {
  captured_at: string;
  incidents: OldestOpenIncident[];
  missing_opened_at_count: number;
  invalid_future_opened_at_count: number;
}

/**
 * The period's arrivals, by the state each carries now.
 *
 * Single-axis, on the arrival timestamp, so the envelope axis is honest. Every
 * state is present - closed ones too - because the question is where the
 * period's arrivals ended up, not what is open. `total` is the opened count for
 * the same range and team.
 */
export interface IncidentLifecycleResponse {
  applied_range: AppliedRange;
  time_axis: IncidentTimeAxis;
  axis_field: IncidentAxisField;
  states: StateBucket[];
  total: number;
}

/** One resolved incident, with how long its handling took. */
export interface ResolvedIncident {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  opened_at: string;
  resolved_at: string;
  /** `resolved_at - opened_at`, computed in PostgreSQL. Strictly positive. */
  resolution_seconds: number;
}

/**
 * The incidents resolved in the range whose handling took longest.
 *
 * On the resolution axis - a different population from the arrival panels - and
 * the envelope says so. `excluded_count` keeps source data quality visible:
 * rows in that population with no usable duration are counted, not measured
 * against a substitute timestamp.
 */
export interface LongestResolvedResponse {
  applied_range: AppliedRange;
  time_axis: IncidentTimeAxis;
  axis_field: IncidentAxisField;
  incidents: ResolvedIncident[];
  excluded_count: number;
}

/** Hebrew wording for each axis, so a panel can say what it filtered on. */
export const INCIDENT_AXIS_LABELS: Record<IncidentTimeAxis, string> = {
  opened: "לפי מועד פתיחת הפנייה",
  resolved_current_mirror: "לפי מועד הטיפול הרשום כעת",
};

/**
 * What a team bucket is called.
 *
 * Never invents a name, and never flattens the four mapping states: an
 * ambiguous mapping is a specific, fixable local problem, and saying so is the
 * only way anyone learns of it.
 *
 * Delegates to the one shared rule in `features/teams/identity`. It used to
 * carry its own copy, and the copies drifted - this one dropped the identity
 * that tells two unresolved groups apart, so every group on the page rendered
 * as the same sentence.
 */
export function incidentTeamLabel(bucket: {
  team_id: string | null;
  team_name: string | null;
  mapping_status?: MappingStatus;
}): string {
  return resolveTeamLabel(bucket);
}
