import { resolveTeamLabel, shortIdentity } from "@/features/teams/identity";
import type { AppliedRange, BucketSize, MappingStatus } from "@/types/analytics";

/** Re-exported so the problem modules import one place. */
export type { MappingStatus };

/**
 * Shapes the Problem dashboard receives.
 *
 * Mirrors `app/schemas/problem_analytics.py`. A Problem is an internal fault or
 * outage; a customer's ticket is an Incident and lives on its own page. The two
 * vocabularies never appear together here.
 *
 * Three properties of these types are load-bearing and easy to lose.
 *
 * **One axis for the whole page.** Every range response counts problems by
 * `opened_at`, so the axis sits on the envelope and reads the same everywhere.
 * A future panel filtering on `resolved_at` would have to carry its own.
 *
 * **The snapshot has no applied range.** It is not filtered by one, and
 * echoing the selection onto it would suggest "still open" describes the
 * chosen period. It does not.
 *
 * **Identity survives a failed lookup.** A team with no local mapping and a
 * service the catalogue does not hold still arrive with their `sys_id`. Only
 * the name is ever absent, and it is `null` rather than a placeholder string.
 */

/** Which business timestamp decided membership. One, for this page. */
export type ProblemTimeAxis = "opened";

export type ProblemAxisField = "opened_at";

export interface AxisMetadata {
  time_axis: ProblemTimeAxis;
  axis_field: ProblemAxisField;
}

/**
 * How a `business_service` reference resolved against the catalogue.
 *
 * The team vocabulary minus `ambiguous`: `cmdb_ci_service.sys_id` is a primary
 * key, so two rows cannot claim one reference.
 */
export type ServiceMappingStatus = "mapped" | "unmapped" | "none";

/**
 * The resolution average, with the counts that qualify it.
 *
 * `average_seconds` is `null` when nothing measurable contributed — never `0`.
 * The gap between the two counts is where impossible intervals become visible.
 */
export interface ResolutionDurationMetric {
  average_seconds: number | null;
  qualifying_count: number;
  contributing_count: number;
}

export interface ProblemSummaryResponse {
  applied_range: AppliedRange;
  axis: AxisMetadata;
  opened_count: number;
  still_open_count: number;
  closed_count: number;
  unknown_active_count: number;
  /** How many rows carry an `active` flag and a `state` that disagree. */
  state_disagreement_count: number;
  resolution_duration: ResolutionDurationMetric;
}

export interface TrendPoint {
  bucket_start: string;
  opened: number;
}

export interface ProblemTrendResponse {
  applied_range: AppliedRange;
  axis: AxisMetadata;
  timezone: string;
  bucket: BucketSize;
  points: TrendPoint[];
  opened_total: number;
}

/**
 * One lifecycle state bucket.
 *
 * `display_value` is the instance's own English choice label, present only for
 * a state discovery verified. A state added since arrives with a raw-number
 * `label` and no display value — which is what says CloudVision is showing a
 * number it cannot name rather than one it can.
 */
export interface StateBucket {
  state: number | null;
  label: string;
  display_value: string | null;
  sort_order: number;
  count: number;
}

export interface ProblemStateResponse {
  applied_range: AppliedRange;
  axis: AxisMetadata;
  states: StateBucket[];
  total: number;
}

export interface ProblemTeamBucket {
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  count: number;
}

export interface ProblemTeamResponse {
  applied_range: AppliedRange;
  axis: AxisMetadata;
  teams: ProblemTeamBucket[];
  total: number;
}

export interface ProblemServiceBucket {
  service_id: string | null;
  service_name: string | null;
  mapping_status: ServiceMappingStatus;
  count: number;
}

export interface ProblemServiceResponse {
  applied_range: AppliedRange;
  axis: AxisMetadata;
  services: ProblemServiceBucket[];
  total: number;
}

/**
 * One problem, as every ranked list and drill-down returns it.
 *
 * `age_seconds` appears only on the snapshot ranking and `resolution_seconds`
 * only where a valid interval exists, so one measurement cannot be mistaken
 * for the other.
 */
export interface ProblemRecord {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  state: number | null;
  state_label: string;
  state_display_value: string | null;
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  service_id: string | null;
  service_name: string | null;
  opened_at: string | null;
  resolved_at: string | null;
  age_seconds: number | null;
  resolution_seconds: number | null;
}

export interface LongestOpenResponse {
  captured_at: string;
  problems: ProblemRecord[];
  missing_opened_at_count: number;
  invalid_future_opened_at_count: number;
}

export interface LongestResolutionResponse {
  applied_range: AppliedRange;
  axis: AxisMetadata;
  problems: ProblemRecord[];
  /** Problems in the population with no measurable resolution at all. */
  excluded_count: number;
}

export interface ProblemRecordsResponse {
  applied_range: AppliedRange;
  axis: AxisMetadata;
  problems: ProblemRecord[];
  /** The filtered population, which can exceed the number of records returned. */
  total: number;
}

/** One WhatsApp message linked to a problem. Enrichment, and only that. */
export interface CorrelatedMessage {
  message_id: number;
  message_timestamp: string | null;
  sender: string | null;
  text: string;
  correlation_status: string;
  confidence: number | null;
}

export interface ProblemDetailResponse {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  description: string | null;
  cause_notes: string | null;
  state: number | null;
  state_label: string;
  state_display_value: string | null;
  active: boolean | null;
  opened_at: string | null;
  resolved_at: string | null;
  resolution_seconds: number | null;
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  assigned_to_id: string | null;
  service_id: string | null;
  service_name: string | null;
  messages: CorrelatedMessage[];
}

/**
 * How one chart dimension narrows the drill-down.
 *
 * Three states, because a chart has three kinds of bar to open: a named value,
 * the bucket of rows whose value is unset, and - when nothing is chosen - no
 * filtering at all. A single optional value can only carry two of those, and
 * the one it loses is the NULL bucket, which then silently asks for
 * everything.
 */
export type Narrowing = { kind: "any" } | { kind: "value"; value: string } | { kind: "null" };

/** No filtering on this dimension. */
export const ANY_VALUE: Narrowing = { kind: "any" };

/** The rows whose value for this dimension is unset. */
export const NULL_BUCKET: Narrowing = { kind: "null" };

/** The rows whose value for this dimension equals `value`. */
export function only(value: string | number): Narrowing {
  return { kind: "value", value: String(value) };
}

/**
 * A dimension's filter as one token, for a cache key.
 *
 * `none`, `value:abc` and `null` are three distinct strings, which is what
 * stops two different questions from sharing a cached answer.
 */
export function narrowingKey(chosen: Narrowing): string {
  return chosen.kind === "value" ? `value:${chosen.value}` : chosen.kind;
}

/** Said on every range panel: one axis, stated once. */
export const PROBLEM_AXIS_LABEL = "לפי מועד פתיחת הבעיה";

/**
 * What a team bucket is called.
 *
 * Never invents a name, and never flattens the four mapping states: an
 * ambiguous mapping is a specific, fixable local problem, and saying so is the
 * only way anyone learns of it.
 *
 * A group with no trusted name carries its identity instead. Without it every
 * unmapped group renders as the same sentence — which is what the live data
 * does today, and it made a chart of eight different teams look like one team
 * drawn eight times.
 */
export function problemTeamLabel(bucket: {
  team_id: string | null;
  team_name: string | null;
  mapping_status?: MappingStatus;
}): string {
  return resolveTeamLabel(bucket);
}

/**
 * What a service bucket is called.
 *
 * "Not in the catalogue" and "no service recorded" are different facts about
 * the source and get different words. Neither is a name.
 */
export function problemServiceLabel(bucket: {
  service_id: string | null;
  service_name: string | null;
}): string {
  if (bucket.service_name) {
    return bucket.service_name;
  }
  // Same reasoning as the team label above: the identity is what distinguishes
  // two services the catalogue cannot name.
  return bucket.service_id ? `שירות לא מזוהה · ${shortIdentity(bucket.service_id)}` : "ללא שירות";
}
