import type {
  DelayedActivity,
  LongestDelayedResponse,
  MappingStatus,
  MetricAverage,
  SummaryResponse,
  TeamBucket,
  TeamMetricsResponse,
  TrendPoint,
  TrendResponse,
  TypeBucket,
  TypeCountsResponse,
  VolumeBucket,
  VolumeResponse,
} from "@/types/analytics";

/**
 * The runtime shape check for dashboard responses.
 *
 * TypeScript stops existing at build time. The interfaces in `types/analytics`
 * describe what the backend *promises*, and a promise is not a guarantee once
 * a proxy, a version skew or a partial failure sits between the two.
 *
 * Without a check here, a malformed payload does not fail politely. It reaches
 * render, where `types.map` on a string throws inside React, and an exception
 * during render unmounts the tree - taking the shell, the navigation and the
 * five panels that *were* fine down with one panel's bad response.
 *
 * So the contract is: a response that cannot be rendered is rejected at the
 * boundary and becomes that panel's error state. Deliberately **not** repaired.
 * Coercing a missing average to zero or a broken array to `[]` would turn a
 * backend fault into a confident, wrong dashboard - which is the failure this
 * whole phase is written to avoid.
 *
 * This is a shape check, not a schema validator. It asks only what rendering
 * actually requires, which is why it is thirty lines of predicates rather than
 * a validation dependency.
 */

export class MalformedResponseError extends Error {
  constructor(what: string) {
    super(`תגובת שרת לא תקינה: ${what}`);
    this.name = "MalformedResponseError";
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A number, and specifically not `NaN` - which would render as "NaN". */
function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function isNumberOrNull(value: unknown): value is number | null {
  return value === null || isNumber(value);
}

function isStringOrNull(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

const MAPPING_STATES: readonly string[] = ["mapped", "unmapped", "ambiguous", "none"];

function isMappingStatus(value: unknown): value is MappingStatus {
  return typeof value === "string" && MAPPING_STATES.includes(value);
}

function isMetricAverage(value: unknown): value is MetricAverage {
  return (
    isRecord(value) &&
    isNumberOrNull(value.average) &&
    typeof value.unit === "string" &&
    isNumber(value.qualifying_count) &&
    isNumber(value.contributing_count)
  );
}

function isTeamBucket(value: unknown): value is TeamBucket {
  return (
    isRecord(value) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isNumber(value.record_count) &&
    isMetricAverage(value.unused_percent) &&
    isMetricAverage(value.exceeded_percent) &&
    isMetricAverage(value.delay) &&
    isMetricAverage(value.planned_duration) &&
    isMetricAverage(value.actual_duration) &&
    isMetricAverage(value.on_time_rate)
  );
}

function isTypeBucket(value: unknown): value is TypeBucket {
  return (
    isRecord(value) &&
    typeof value.type_key === "string" &&
    typeof value.label === "string" &&
    isNumber(value.sort_order) &&
    isNumber(value.count)
  );
}

function isVolumeBucket(value: unknown): value is VolumeBucket {
  return (
    isRecord(value) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isNumber(value.count)
  );
}

function isTrendPoint(value: unknown): value is TrendPoint {
  return (
    isRecord(value) &&
    typeof value.bucket_start === "string" &&
    isNumber(value.total) &&
    isRecord(value.counts) &&
    Object.values(value.counts).every(isNumber)
  );
}

function isDelayedActivity(value: unknown): value is DelayedActivity {
  return (
    isRecord(value) &&
    typeof value.sys_id === "string" &&
    isStringOrNull(value.number) &&
    isStringOrNull(value.short_description) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isNumber(value.delay_seconds)
  );
}

function hasAppliedRange(value: Record<string, unknown>): boolean {
  const range = value.applied_range;
  return (
    isRecord(range) &&
    typeof range.start === "string" &&
    typeof range.end === "string" &&
    typeof range.timezone === "string"
  );
}

function checkedArray<T>(value: unknown, field: string, isItem: (item: unknown) => item is T): T[] {
  if (!Array.isArray(value)) {
    throw new MalformedResponseError(`השדה ${field} אינו רשימה`);
  }
  if (!value.every(isItem)) {
    throw new MalformedResponseError(`רשומה שגויה ברשימה ${field}`);
  }
  return value as T[];
}

function base(value: unknown, what: string): Record<string, unknown> {
  if (!isRecord(value) || !hasAppliedRange(value)) {
    throw new MalformedResponseError(what);
  }
  return value;
}

export function validateSummary(value: unknown): SummaryResponse {
  const body = base(value, "מדדים ראשיים");
  const metrics = ["unused_percent", "exceeded_percent", "delay", "on_time_rate"];
  if (!isNumber(body.completed_count) || !isNumber(body.scheduled_count)) {
    throw new MalformedResponseError("מונה פעילויות חסר");
  }
  for (const metric of metrics) {
    if (!isMetricAverage(body[metric])) {
      throw new MalformedResponseError(`המדד ${metric} חסר או שגוי`);
    }
  }
  return value as SummaryResponse;
}

export function validateTeamMetrics(value: unknown): TeamMetricsResponse {
  const body = base(value, "מדדים לפי צוות");
  checkedArray(body.teams, "teams", isTeamBucket);
  return value as TeamMetricsResponse;
}

export function validateTypeCounts(value: unknown): TypeCountsResponse {
  const body = base(value, "פעילויות לפי מהות");
  checkedArray(body.types, "types", isTypeBucket);
  if (!isNumber(body.total)) {
    throw new MalformedResponseError("סך הפעילויות חסר");
  }
  return value as TypeCountsResponse;
}

export function validateVolume(value: unknown): VolumeResponse {
  const body = base(value, "נפח פעילות");
  checkedArray(body.teams, "teams", isVolumeBucket);
  if (!isNumber(body.total)) {
    throw new MalformedResponseError("סך הפעילויות חסר");
  }
  return value as VolumeResponse;
}

export function validateTrend(value: unknown): TrendResponse {
  const body = base(value, "מגמת מהות הפעילות");
  checkedArray(body.points, "points", isTrendPoint);
  checkedArray(body.types, "types", isTypeBucket);
  if (typeof body.bucket !== "string") {
    throw new MalformedResponseError("גודל הפריט בציר הזמן חסר");
  }
  return value as TrendResponse;
}

export function validateLongestDelayed(value: unknown): LongestDelayedResponse {
  const body = base(value, "פעילויות עם העיכוב הגדול ביותר");
  checkedArray(body.activities, "activities", isDelayedActivity);
  return value as LongestDelayedResponse;
}
