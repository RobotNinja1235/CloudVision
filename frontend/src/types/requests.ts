/**
 * Request dashboard response types.
 *
 * Mirrors `backend/app/schemas/request_analytics.py`. These describe what the
 * backend *promises*; `api/requestValidate.ts` checks what actually arrived,
 * because TypeScript stops existing at build time.
 */

import type { AppliedRange, BucketSize, MappingStatus } from "./analytics";

/**
 * The one business timestamp this dashboard filters on.
 *
 * Singular on purpose, and different from the incident dashboard for a reason
 * in the data rather than in taste: `sc_req_item` carries no `closed_at`,
 * `resolved_at` or `completed_at`, so there is no second population to name.
 */
export type RequestTimeAxis = "opened";
export type RequestAxisField = "opened_at";

export interface AxisMetadata {
  time_axis: RequestTimeAxis;
  axis_field: RequestAxisField;
}

/** Every range response states the axis it filtered on. */
interface RangeEnvelope {
  applied_range: AppliedRange;
  time_axis: RequestTimeAxis;
  axis_field: RequestAxisField;
}

/** R1 — how many requested items opened in the range. */
export interface RequestSummaryResponse extends RangeEnvelope {
  opened_count: number;
}

/**
 * One assignment group's bucket.
 *
 * `team_id` is the raw ServiceNow identity and is always the grouping key.
 * `team_name` is a local label that exists only when the mapping is
 * unambiguous, and `mapping_status` says why it is or is not there.
 */
export interface RequestTeamBucket {
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  count: number;
}

/** R2. `total` equals the sum of the bucket counts, exactly. */
export interface RequestTeamResponse extends RangeEnvelope {
  teams: RequestTeamBucket[];
  total: number;
}

/**
 * One urgency level.
 *
 * `urgency` is the raw nullable source integer — the identity. `label` is its
 * neutral display text and names the field and value only; it is never a
 * severity name. `sort_order` is an ordinal display position and carries no
 * meaning of its own.
 */
export interface UrgencyBucket {
  urgency: number | null;
  label: string;
  sort_order: number;
  count: number;
}

/** R3. NULL urgency is an explicit bucket, so the counts sum to `total`. */
export interface RequestUrgencyResponse extends RangeEnvelope {
  urgencies: UrgencyBucket[];
  total: number;
}

/** One priority level. Same contract as `UrgencyBucket`, different field. */
export interface PriorityBucket {
  priority: number | null;
  label: string;
  sort_order: number;
  count: number;
}

/** R4. NULL priority is an explicit bucket, so the counts sum to `total`. */
export interface RequestPriorityResponse extends RangeEnvelope {
  priorities: PriorityBucket[];
  total: number;
}

/** One bucket of the volume trend. Zero-count buckets are present. */
export interface TrendPoint {
  bucket_start: string;
  opened: number;
}

/** The one series. `total` equals the sum of the point counts. */
export interface TrendSeries {
  key: "opened";
  label: string;
  axis: AxisMetadata;
  total: number;
}

/** R5. Exactly one series — there is no second axis to plot. */
export interface RequestTrendResponse extends RangeEnvelope {
  timezone: string;
  bucket: BucketSize;
  points: TrendPoint[];
  series: TrendSeries[];
}

/**
 * One state among the currently open requests.
 *
 * There is deliberately no verified display value here, unlike the incident
 * equivalent: discovery captured this table's state choices from sample
 * records rather than from the instance's choice dictionary, so no name is
 * authoritative. `label` shows the raw number.
 */
export interface StateBucket {
  state: number | null;
  label: string;
  count: number;
}

/** S1 — a snapshot. Deliberately carries no applied range. */
export interface OpenRequestsResponse {
  captured_at: string;
  states: StateBucket[];
  total_open: number;
  unknown_active_count: number;
}

/** One currently open request, with its age at capture time. */
export interface OldestOpenRequest {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  opened_at: string;
  age_seconds: number;
}

/** S2 — a bounded snapshot list, with its exclusion counts. */
export interface OldestOpenRequestsResponse {
  captured_at: string;
  requests: OldestOpenRequest[];
  missing_opened_at_count: number;
  invalid_future_opened_at_count: number;
}

/**
 * R6 — the period's arrivals, by the raw state each carries now.
 *
 * Single-axis, on the arrival timestamp, so the envelope axis is honest. Every
 * state is present - closed ones too - because the question is where the
 * period's arrivals ended up, not what is open. Each state is its raw number,
 * for the reason `StateBucket` gives. `total` is the opened count for the same
 * range and team.
 */
export interface RequestLifecycleResponse extends RangeEnvelope {
  states: StateBucket[];
  total: number;
}
