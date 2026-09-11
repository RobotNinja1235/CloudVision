import { resolveTeamLabel } from "@/features/teams/identity";
/**
 * Shapes the Change Activity dashboard receives.
 *
 * Mirrors `app/schemas/analytics.py`. Two things travel with every response
 * that a chart on its own would lose:
 *
 * **The axis.** Panels on this page filter on different timestamps by design -
 * execution quality on when a change finished, volume and mix on when one was
 * planned to start. A panel states which it used, because otherwise two
 * numbers side by side cannot be reconciled.
 *
 * **The contributing count.** An average of `null` is not zero, and an average
 * resting on two of forty records is not the same claim as one resting on all
 * forty.
 */

/** Which timestamp decided membership in the selected range. */
export type TimeAxis = "execution_end" | "planned_start";

export type MetricUnit = "percent" | "seconds" | "records" | "ratio";

export type BucketSize = "day" | "week" | "month";

/**
 * How an assignment group resolved against the local team table.
 *
 * Four states rather than a boolean, because a reader needs to tell "we have
 * no team for this group" from "two active teams claim it and CloudVision
 * cannot say which is right". The second is a local data conflict someone can
 * go and fix; shown as merely unmapped, it would never be noticed. `none` is
 * not a mapping problem at all - ServiceNow never assigned the work.
 */
export type MappingStatus = "mapped" | "unmapped" | "ambiguous" | "none";

export interface AppliedRange {
  start: string;
  end: string;
  timezone: string;
}

/** One average, with enough context to judge how much it is worth. */
export interface MetricAverage {
  /** `null` when nothing in the group carried the metric. Never coerced to 0. */
  average: number | null;
  unit: MetricUnit;
  qualifying_count: number;
  contributing_count: number;
}

export interface TeamBucket {
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  unused_percent: MetricAverage;
  exceeded_percent: MetricAverage;
  delay: MetricAverage;
  planned_duration: MetricAverage;
  actual_duration: MetricAverage;
  on_time_rate: MetricAverage;
  record_count: number;
}

export interface TypeBucket {
  /**
   * The change type itself - one of the seven Hebrew values.
   *
   * Never null. Under the ChangeForge amendment a change with no
   * classification does not contribute to a type metric at all, rather than
   * forming an "unclassified" category: a row belongs in a type bucket only
   * when it has that type. The count of changes without a classification is a
   * real and useful number, but it answers a different question from "how many
   * of each type", and putting it on this axis made the chart assert something
   * the data does not support.
   */
  type_key: string;
  label: string;
  sort_order: number;
  count: number;
}

export interface VolumeBucket {
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  count: number;
}

export interface TrendPoint {
  bucket_start: string;
  counts: Record<string, number>;
  total: number;
}

export interface DelayedActivity {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
  delay_seconds: number;
}

export interface SummaryResponse {
  applied_range: AppliedRange;
  completed_count: number;
  scheduled_count: number;
  unused_percent: MetricAverage;
  exceeded_percent: MetricAverage;
  delay: MetricAverage;
  on_time_rate: MetricAverage;
}

export interface TeamMetricsResponse {
  applied_range: AppliedRange;
  time_axis: TimeAxis;
  axis_field: string;
  teams: TeamBucket[];
}

export interface TypeCountsResponse {
  applied_range: AppliedRange;
  time_axis: TimeAxis;
  axis_field: string;
  types: TypeBucket[];
  total: number;
}

export interface VolumeResponse {
  applied_range: AppliedRange;
  time_axis: TimeAxis;
  axis_field: string;
  teams: VolumeBucket[];
  total: number;
}

export interface TrendResponse {
  applied_range: AppliedRange;
  time_axis: TimeAxis;
  axis_field: string;
  bucket: BucketSize;
  points: TrendPoint[];
  types: TypeBucket[];
}

export interface LongestDelayedResponse {
  applied_range: AppliedRange;
  time_axis: TimeAxis;
  axis_field: string;
  activities: DelayedActivity[];
}

/** Hebrew wording for each axis, so a panel can say what it filtered on. */
export const AXIS_LABELS: Record<TimeAxis, string> = {
  execution_end: "לפי מועד סיום הביצוע",
  planned_start: "לפי מועד ההתחלה המתוכנן",
};

/**
 * What a team bucket is called.
 *
 * Never invents a name, and never flattens the four mapping states into one
 * apologetic label: an ambiguous mapping is a specific, fixable local problem
 * and saying so is the only way anyone learns of it.
 *
 * Delegates to the one shared rule in `features/teams/identity`. It used to
 * carry its own copy, and the copies drifted - this one dropped the identity
 * that tells two unresolved groups apart, so every group on the page rendered
 * as the same sentence.
 */
export function teamLabel(bucket: {
  team_id: string | null;
  team_name: string | null;
  mapping_status?: MappingStatus;
}): string {
  return resolveTeamLabel(bucket);
}

/** Hebrew wording for each mapping state, for a legend or a caption. */
export const MAPPING_LABELS: Record<MappingStatus, string> = {
  mapped: "צוות ממופה",
  unmapped: "צוות לא ממופה",
  ambiguous: "מיפוי צוות לא חד-משמעי",
  none: "ללא צוות",
};
