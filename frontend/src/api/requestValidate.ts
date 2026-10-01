import type {
  AxisMetadata,
  OldestOpenRequest,
  OldestOpenRequestsResponse,
  OpenRequestsResponse,
  PriorityBucket,
  RequestLifecycleResponse,
  RequestPriorityResponse,
  RequestSummaryResponse,
  RequestTeamBucket,
  RequestTeamResponse,
  RequestTrendResponse,
  RequestUrgencyResponse,
  StateBucket,
  TrendPoint,
  TrendSeries,
  UrgencyBucket,
} from "@/types/requests";
import type { MappingStatus } from "@/types/analytics";

/**
 * The runtime shape and semantic check for Request responses.
 *
 * TypeScript stops existing at build time. The interfaces in `types/requests`
 * describe what the backend *promises*, and a promise is not a guarantee once a
 * proxy, a version skew or a partial failure sits between the two.
 *
 * **Shape alone is not enough.** `age_seconds: -1` is a number, `count: 1.5` is
 * a number, and four buckets summing to five beside a `total` of nine is five
 * numbers — every one of them type-checks, renders without throwing, and is a
 * lie. So this validates the invariants the contract actually asserts, not only
 * the field types.
 *
 * A response failing any of them **fails that query** and becomes that panel's
 * error state. Deliberately not repaired: coercing a negative age to a positive
 * one, synthesising a bucket to make a total add up, or recomputing the total
 * from the buckets turns a backend fault into a confident, wrong dashboard —
 * which is the failure this whole phase is written to avoid.
 */

export class MalformedRequestResponseError extends Error {
  constructor(what: string) {
    super(`תגובת שרת לא תקינה: ${what}`);
    this.name = "MalformedRequestResponseError";
  }
}

function fail(what: string): never {
  throw new MalformedRequestResponseError(what);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A number, and specifically not `NaN` or `Infinity`. */
function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/**
 * A count: a non-negative integer.
 *
 * `1.5` and `-1` are both numbers and neither is a count of anything.
 */
function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/**
 * A raw source value: an integer, or null.
 *
 * Deliberately not bounded. `state`, `urgency` and `priority` are PostgreSQL
 * `integer` columns and every value in the signed 32-bit domain is legal, so
 * `2147483647` is a real value rather than a sentinel to reject.
 */
function isRawValue(value: unknown): value is number | null {
  return value === null || (typeof value === "number" && Number.isInteger(value));
}

function isStringOrNull(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

/**
 * A timezone-aware ISO-8601 instant.
 *
 * The UI formats these into a reader's local time, so an instant with no offset
 * is not merely untidy — it is ambiguous by exactly the offset it omits, and
 * would silently render as a different moment. `Date.parse` alone accepts naive
 * strings, so the offset is required explicitly.
 */
const AWARE_ISO = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})$/;

function isAwareTimestamp(value: unknown): value is string {
  return typeof value === "string" && AWARE_ISO.test(value) && !Number.isNaN(Date.parse(value));
}

const MAPPING_STATES: readonly string[] = ["mapped", "unmapped", "ambiguous", "none"];

function isMappingStatus(value: unknown): value is MappingStatus {
  return typeof value === "string" && MAPPING_STATES.includes(value);
}

/**
 * The one axis pair, as an exact pair.
 *
 * Both halves must agree. `{time_axis: "opened", axis_field: "resolved_at"}`
 * would satisfy both field types and describe a column this table does not
 * have — and a panel would happily print the wrong subtitle over the right
 * numbers.
 */
function isOpenedAxis(value: unknown): value is AxisMetadata {
  return isRecord(value) && value.time_axis === "opened" && value.axis_field === "opened_at";
}

const BUCKETS: readonly string[] = ["day", "week", "month"];

/**
 * The binding label contract, mirrored from `request_activity.py`.
 *
 * The label is a **deterministic function of the raw value**, not free text,
 * and this checks that the response actually computed it. Accepting any string
 * would let `{state: 1, label: "Open"}` through - which is the sampled
 * ServiceNow display value Phase 15 exists to keep out, because discovery
 * captured it from sample records rather than from the instance's choice
 * dictionary. A translation of that string is the same violation: the
 * objection is to the authority of the mapping, not to its language, so
 * `{state: 1, label: "פתוח"}` must fail too.
 *
 * Checking equality rather than a pattern is what makes both impossible. There
 * is exactly one correct string per value, and anything else - a sampled name,
 * an invented Hebrew severity, a mislabelled NULL - is a different string.
 */
const LABEL_PREFIX = { state: "מצב", urgency: "דחיפות", priority: "עדיפות" } as const;
const NULL_LABEL = {
  state: "ללא מצב",
  urgency: "ללא דחיפות",
  priority: "ללא עדיפות",
} as const;

type LabelledField = keyof typeof LABEL_PREFIX;

/** What the label for this raw value must be, exactly. */
function expectedLabel(field: LabelledField, value: number | null): string {
  // `String(value)` renders the integer as stored, negative sign included, so
  // -5 is "מצב -5" and never "מצב 5".
  return value === null ? NULL_LABEL[field] : `${LABEL_PREFIX[field]} ${String(value)}`;
}

/**
 * A bucket carrying a raw nullable integer and its neutral label.
 *
 * Deliberately not repaired when the label is wrong. Substituting the expected
 * label would hide a backend that had started naming values it has no
 * authority to name - which is precisely the fault worth seeing.
 */
function isLabelledBucket(value: unknown, field: LabelledField): boolean {
  if (!isRecord(value) || !isRawValue(value[field]) || !isCount(value.count)) {
    return false;
  }
  return value.label === expectedLabel(field, value[field] as number | null);
}

function checkedArray<T>(value: unknown, field: string, isItem: (item: unknown) => item is T): T[] {
  if (!Array.isArray(value)) {
    fail(`השדה ${field} אינו רשימה`);
  }
  if (!value.every(isItem)) {
    fail(`רשומה שגויה ברשימה ${field}`);
  }
  return value as T[];
}

function withRange(value: unknown, what: string): Record<string, unknown> {
  if (!isRecord(value)) {
    fail(what);
  }
  const range = value.applied_range;
  if (
    !isRecord(range) ||
    !isAwareTimestamp(range.start) ||
    !isAwareTimestamp(range.end) ||
    typeof range.timezone !== "string"
  ) {
    fail(what);
  }
  return value;
}

/** A snapshot response: no applied range, but a capture instant. */
function withCapture(value: unknown, what: string): Record<string, unknown> {
  if (!isRecord(value) || !isAwareTimestamp(value.captured_at)) {
    fail(what);
  }
  return value;
}

/** Every range response must carry the one truthful envelope axis. */
function requireOpenedEnvelope(body: Record<string, unknown>, what: string): void {
  if (body.time_axis !== "opened" || body.axis_field !== "opened_at") {
    fail(`${what}: ציר הזמן של התגובה אינו מועד הפתיחה`);
  }
}

/**
 * A grouped response's buckets must account for exactly its declared total.
 *
 * R2, R3 and R4 are exhaustive partitions of the opened population: NULL is an
 * explicit bucket in each, and team mapping is resolved after aggregation, so
 * nothing can fall outside a bucket. Both directions are therefore wrong.
 *
 * An **understated** sum means buckets were dropped, and the chart would
 * under-report a real population while the total beside it stayed right. An
 * **overstated** sum means rows were counted twice. Neither is repaired: adding
 * a synthetic remainder bucket would invent data, and recomputing the total
 * from the buckets would hide the disagreement rather than report it.
 */
function requireExactTotal(counts: number[], total: unknown, what: string): void {
  if (!isCount(total)) {
    fail(`${what}: סך הרשומות חסר`);
  }
  const sum = counts.reduce((running, count) => running + count, 0);
  if (sum !== total) {
    fail(`${what}: סכום הקבוצות אינו שווה לסך הרשומות`);
  }
}

function isTeamBucket(value: unknown): value is RequestTeamBucket {
  return (
    isRecord(value) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isCount(value.count)
  );
}

function isUrgencyBucket(value: unknown): value is UrgencyBucket {
  return isLabelledBucket(value, "urgency") && isCount((value as UrgencyBucket).sort_order);
}

function isPriorityBucket(value: unknown): value is PriorityBucket {
  return isLabelledBucket(value, "priority") && isCount((value as PriorityBucket).sort_order);
}

function isTrendPoint(value: unknown): value is TrendPoint {
  return isRecord(value) && isAwareTimestamp(value.bucket_start) && isCount(value.opened);
}

function isTrendSeries(value: unknown): value is TrendSeries {
  return (
    isRecord(value) &&
    value.key === "opened" &&
    typeof value.label === "string" &&
    isOpenedAxis(value.axis) &&
    isCount(value.total)
  );
}

function isStateBucket(value: unknown): value is StateBucket {
  return isLabelledBucket(value, "state");
}

function isOldestRequest(value: unknown): value is OldestOpenRequest {
  return (
    isRecord(value) &&
    typeof value.sys_id === "string" &&
    isStringOrNull(value.number) &&
    isStringOrNull(value.short_description) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isAwareTimestamp(value.opened_at) &&
    // Eligibility excludes future openings, so an age can never be negative. A
    // negative one means the server broke its own rule, and formatting it would
    // present a data fault as an ordinary duration.
    isNumber(value.age_seconds) &&
    value.age_seconds >= 0
  );
}

export function validateRequestSummary(value: unknown): RequestSummaryResponse {
  const body = withRange(value, "בקשות שנפתחו");
  requireOpenedEnvelope(body, "בקשות שנפתחו");
  if (!isCount(body.opened_count)) {
    fail("מספר הבקשות שנפתחו אינו תקין");
  }
  return value as RequestSummaryResponse;
}

export function validateRequestTeams(value: unknown): RequestTeamResponse {
  const body = withRange(value, "בקשות לפי צוות");
  requireOpenedEnvelope(body, "בקשות לפי צוות");
  const teams = checkedArray(body.teams, "teams", isTeamBucket);
  requireExactTotal(
    teams.map((team) => team.count),
    body.total,
    "בקשות לפי צוות",
  );
  return value as RequestTeamResponse;
}

export function validateRequestUrgencies(value: unknown): RequestUrgencyResponse {
  const body = withRange(value, "בקשות לפי דחיפות");
  requireOpenedEnvelope(body, "בקשות לפי דחיפות");
  const urgencies = checkedArray(body.urgencies, "urgencies", isUrgencyBucket);
  requireExactTotal(
    urgencies.map((bucket) => bucket.count),
    body.total,
    "בקשות לפי דחיפות",
  );
  return value as RequestUrgencyResponse;
}

export function validateRequestPriorities(value: unknown): RequestPriorityResponse {
  const body = withRange(value, "בקשות לפי עדיפות");
  requireOpenedEnvelope(body, "בקשות לפי עדיפות");
  const priorities = checkedArray(body.priorities, "priorities", isPriorityBucket);
  requireExactTotal(
    priorities.map((bucket) => bucket.count),
    body.total,
    "בקשות לפי עדיפות",
  );
  return value as RequestPriorityResponse;
}

export function validateRequestTrend(value: unknown): RequestTrendResponse {
  const body = withRange(value, "מגמת בקשות");
  requireOpenedEnvelope(body, "מגמת בקשות");
  const points = checkedArray(body.points, "points", isTrendPoint);
  const series = checkedArray(body.series, "series", isTrendSeries);

  // Exactly one. A duplicated series would render as a plausible chart while
  // double-drawing the same population.
  if (series.length !== 1) {
    fail("המגמה חייבת לכלול סדרה אחת בלבד של בקשות שנפתחו");
  }

  // The series total must be the sum of the points it summarises.
  //
  // The page decides the trend is empty from this total, so `total: 0` beside
  // points carrying real activity does not render as wrong — it renders as
  // "nothing happened in this range", which is a confident, specific and false
  // statement. Checked after the individual rules, so both sides are already
  // known to be non-negative integers and no coercion is needed.
  const openedSum = points.reduce((sum, point) => sum + point.opened, 0);
  if (series[0]?.total !== openedSum) {
    fail("סך הבקשות שנפתחו אינו שווה לסכום הנקודות במגמה");
  }

  if (typeof body.bucket !== "string" || !BUCKETS.includes(body.bucket)) {
    fail("גודל הפריט בציר הזמן אינו נתמך");
  }
  if (typeof body.timezone !== "string" || body.timezone.length === 0) {
    fail("אזור הזמן חסר");
  }
  return value as RequestTrendResponse;
}

export function validateOpenRequests(value: unknown): OpenRequestsResponse {
  const body = withCapture(value, "בקשות פתוחות");
  const states = checkedArray(body.states, "states", isStateBucket);
  if (!isCount(body.total_open) || !isCount(body.unknown_active_count)) {
    fail("מוני הבקשות הפתוחות חסרים");
  }
  if (states.reduce((sum, bucket) => sum + bucket.count, 0) !== body.total_open) {
    fail("סך הבקשות הפתוחות אינו שווה לסכום המצבים");
  }
  return value as OpenRequestsResponse;
}

export function validateOldestOpenRequests(value: unknown): OldestOpenRequestsResponse {
  const body = withCapture(value, "בקשות פתוחות ותיקות");
  const requests = checkedArray(body.requests, "requests", isOldestRequest);
  if (!isCount(body.missing_opened_at_count) || !isCount(body.invalid_future_opened_at_count)) {
    fail("מוני הרשומות שהוחרגו חסרים");
  }
  // Every listed request opened at or before the capture instant, by the same
  // eligibility rule that produced the exclusion counts.
  const captured = Date.parse(body.captured_at as string);
  for (const request of requests) {
    if (Date.parse(request.opened_at) > captured) {
      fail("בקשה שנפתחה אחרי מועד הדגימה מופיעה ברשימה");
    }
  }
  return value as OldestOpenRequestsResponse;
}

export function validateRequestLifecycle(value: unknown): RequestLifecycleResponse {
  const body = withRange(value, "מצב הבקשות שנפתחו");
  requireOpenedEnvelope(body, "מצב הבקשות שנפתחו");
  const states = checkedArray(body.states, "states", isStateBucket);
  // The strip is a partition of the period's arrivals: its parts are its whole,
  // and no state may appear twice.
  requireExactTotal(
    states.map((bucket) => bucket.count),
    body.total,
    "מצב הבקשות שנפתחו",
  );
  const seen = new Set<number | null>();
  for (const bucket of states) {
    if (seen.has(bucket.state)) {
      fail("מצב מופיע פעמיים במצב הבקשות שנפתחו");
    }
    seen.add(bucket.state);
  }
  return value as RequestLifecycleResponse;
}
