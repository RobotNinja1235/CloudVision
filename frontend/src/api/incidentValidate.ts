import type {
  AxisMetadata,
  IncidentLifecycleResponse,
  IncidentPriorityResponse,
  IncidentSummaryResponse,
  IncidentTeamBucket,
  IncidentTeamResponse,
  IncidentTrendResponse,
  LongestResolvedResponse,
  MappingStatus,
  OldestOpenIncident,
  OldestOpenResponse,
  OpenIncidentsResponse,
  PriorityBucket,
  ResolvedIncident,
  StateBucket,
  TrendPoint,
  TrendSeries,
} from "@/types/incidents";

/**
 * The runtime shape and semantic check for incident responses.
 *
 * TypeScript stops existing at build time. The interfaces in `types/incidents`
 * describe what the backend *promises*, and a promise is not a guarantee once
 * a proxy, a version skew or a partial failure sits between the two.
 *
 * **Shape alone is not enough.** `age_seconds: -1` is a number, `count: 1.5`
 * is a number, and `contributing_count: 9` beside `qualifying_count: 3` is two
 * numbers — every one of them type-checks, renders without throwing, and is a
 * lie. So this validates the invariants the contract actually asserts, not
 * only the field types.
 *
 * A response failing any of them **fails that query** and becomes that panel's
 * error state. Deliberately not repaired: coercing a negative age to a positive
 * one, or a missing average to zero, turns a backend fault into a confident,
 * wrong dashboard — which is the failure this whole phase is written to avoid.
 */

export class MalformedIncidentResponseError extends Error {
  constructor(what: string) {
    super(`תגובת שרת לא תקינה: ${what}`);
    this.name = "MalformedIncidentResponseError";
  }
}

function fail(what: string): never {
  throw new MalformedIncidentResponseError(what);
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

function isStringOrNull(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

/**
 * A timezone-aware ISO-8601 instant.
 *
 * The UI formats these into a reader's local time, so an instant with no offset
 * is not merely untidy — it is ambiguous by exactly the offset it omits, and
 * would silently render as a different moment. `Date.parse` alone accepts
 * naive strings, so the offset is required explicitly.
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
 * Axis metadata, as an exact pair.
 *
 * The two halves must agree. `{time_axis: "opened", axis_field: "resolved_at"}`
 * satisfies both field types and describes nothing real — and a panel would
 * happily print the wrong subtitle over the right numbers.
 */
const VALID_AXES: Record<string, string> = {
  opened: "opened_at",
  resolved_current_mirror: "resolved_at",
};

function isAxis(value: unknown): value is AxisMetadata {
  if (!isRecord(value) || typeof value.time_axis !== "string") {
    return false;
  }
  return VALID_AXES[value.time_axis] === value.axis_field;
}

function isExactAxis(value: unknown, timeAxis: string): boolean {
  return isAxis(value) && value.time_axis === timeAxis;
}

const BUCKETS: readonly string[] = ["day", "week", "month"];

/**
 * An average and the counts that qualify it, checked against each other.
 *
 * Three relationships matter, and none is visible from the types:
 * contributors cannot outnumber the population they came from; nothing
 * contributing means there is no average to report; and a duration average
 * built from strictly positive intervals cannot itself be zero or negative.
 */
function checkAverage(
  average: unknown,
  qualifying: unknown,
  contributing: unknown,
  what: string,
): void {
  if (!isCount(qualifying) || !isCount(contributing)) {
    fail(`${what}: מוני הכיסוי אינם תקינים`);
  }
  if (contributing > qualifying) {
    fail(`${what}: מספר הרשומות התורמות גדול מגודל האוכלוסייה`);
  }
  if (contributing === 0) {
    if (average !== null) {
      fail(`${what}: אין רשומות תורמות אך קיים ממוצע`);
    }
    return;
  }
  if (!isNumber(average) || average <= 0) {
    fail(`${what}: הממוצע אינו משך זמן חיובי`);
  }
}

function isTeamBucket(value: unknown): value is IncidentTeamBucket {
  return (
    isRecord(value) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isCount(value.count)
  );
}

function isPriorityBucket(value: unknown): value is PriorityBucket {
  return (
    isRecord(value) &&
    (value.priority === null ||
      (typeof value.priority === "number" && Number.isInteger(value.priority))) &&
    typeof value.label === "string" &&
    isCount(value.sort_order) &&
    isCount(value.count)
  );
}

function isTrendPoint(value: unknown): value is TrendPoint {
  return (
    isRecord(value) &&
    isAwareTimestamp(value.bucket_start) &&
    isCount(value.opened) &&
    isCount(value.resolved)
  );
}

function isTrendSeries(value: unknown): value is TrendSeries {
  return (
    isRecord(value) &&
    (value.key === "opened" || value.key === "resolved") &&
    typeof value.label === "string" &&
    isAxis(value.axis) &&
    isCount(value.total)
  );
}

function isStateBucket(value: unknown): value is StateBucket {
  return (
    isRecord(value) &&
    (value.state === null || (typeof value.state === "number" && Number.isInteger(value.state))) &&
    typeof value.label === "string" &&
    isStringOrNull(value.display_value) &&
    isCount(value.count)
  );
}

function isOldestIncident(value: unknown): value is OldestOpenIncident {
  return (
    isRecord(value) &&
    typeof value.sys_id === "string" &&
    isStringOrNull(value.number) &&
    isStringOrNull(value.short_description) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isAwareTimestamp(value.opened_at) &&
    // Eligibility excludes future openings, so an age can never be negative.
    // A negative one means the server broke its own rule, and formatting it
    // would present a data fault as an ordinary duration.
    isNumber(value.age_seconds) &&
    value.age_seconds >= 0
  );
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

/** Single-axis endpoints must carry the exact envelope metadata. */
function requireOpenedEnvelope(body: Record<string, unknown>, what: string): void {
  if (body.time_axis !== "opened" || body.axis_field !== "opened_at") {
    fail(`${what}: ציר הזמן של התגובה אינו מועד הפתיחה`);
  }
}

export function validateIncidentSummary(value: unknown): IncidentSummaryResponse {
  const body = withRange(value, "מדדים ראשיים");
  // Deliberately no envelope axis on this response: three figures, two
  // populations. Each metric states its own.
  const opened = body.opened;
  if (!isRecord(opened) || !isCount(opened.count) || !isExactAxis(opened.axis, "opened")) {
    fail("המדד פניות שנפתחו חסר או שגוי");
  }
  const resolved = body.resolved;
  if (
    !isRecord(resolved) ||
    !isCount(resolved.count) ||
    !isExactAxis(resolved.axis, "resolved_current_mirror")
  ) {
    fail("המדד פניות שטופלו חסר או שגוי");
  }
  const duration = body.resolution_duration;
  if (!isRecord(duration) || !isExactAxis(duration.axis, "resolved_current_mirror")) {
    fail("משך הטיפול חסר או שגוי");
  }
  checkAverage(
    duration.average_seconds,
    duration.qualifying_count,
    duration.contributing_count,
    "משך הטיפול",
  );
  return value as IncidentSummaryResponse;
}

export function validateIncidentTeams(value: unknown): IncidentTeamResponse {
  const body = withRange(value, "פניות לפי צוות");
  requireOpenedEnvelope(body, "פניות לפי צוות");
  const teams = checkedArray(body.teams, "teams", isTeamBucket);
  if (!isCount(body.total)) {
    fail("סך הפניות חסר");
  }
  if (teams.reduce((sum, team) => sum + team.count, 0) > body.total) {
    fail("סך הפניות קטן מסכום הקבוצות");
  }
  return value as IncidentTeamResponse;
}

export function validateIncidentPriorities(value: unknown): IncidentPriorityResponse {
  const body = withRange(value, "פניות לפי עדיפות");
  requireOpenedEnvelope(body, "פניות לפי עדיפות");
  const priorities = checkedArray(body.priorities, "priorities", isPriorityBucket);
  if (!isCount(body.total)) {
    fail("סך הפניות חסר");
  }
  if (priorities.reduce((sum, bucket) => sum + bucket.count, 0) > body.total) {
    fail("סך הפניות קטן מסכום העדיפויות");
  }
  return value as IncidentPriorityResponse;
}

export function validateIncidentTrend(value: unknown): IncidentTrendResponse {
  const body = withRange(value, "מגמת פניות");
  const points = checkedArray(body.points, "points", isTrendPoint);
  const series = checkedArray(body.series, "series", isTrendSeries);

  // Exactly one of each, each on its own axis. Two "opened" series would render
  // as a plausible two-line chart while silently omitting completions.
  const opened = series.filter((item) => item.key === "opened");
  const resolved = series.filter((item) => item.key === "resolved");
  if (opened.length !== 1 || resolved.length !== 1) {
    fail("המגמה חייבת לכלול סדרה אחת של פניות שנפתחו ואחת של פניות שטופלו");
  }
  if (!isExactAxis(opened[0]?.axis, "opened")) {
    fail("סדרת הפניות שנפתחו אינה לפי מועד הפתיחה");
  }
  if (!isExactAxis(resolved[0]?.axis, "resolved_current_mirror")) {
    fail("סדרת הפניות שטופלו אינה לפי מועד הטיפול");
  }

  // Each series total must be the sum of the points it claims to summarise.
  //
  // This is the one place where two halves of the same response can disagree
  // and still look entirely ordinary. The page decides the trend is empty from
  // the series totals, so `total: 0` beside points carrying real activity does
  // not render as wrong — it renders as "nothing happened in this range",
  // which is a confident, specific and false statement. A partial disagreement
  // is no better: the chart would plot the points while the summary figures
  // beside it described a different dataset.
  //
  // Checked after the individual rules, so both sides are already known to be
  // finite non-negative integers and the comparison needs no coercion. The two
  // series are independent and both are checked: a correct opened total says
  // nothing about the resolved one.
  //
  // Deliberately not repaired. Substituting the computed sum for the declared
  // total would hide a backend fault behind a plausible chart, which is the
  // failure this validator exists to prevent.
  const openedSum = points.reduce((sum, point) => sum + point.opened, 0);
  const resolvedSum = points.reduce((sum, point) => sum + point.resolved, 0);
  if (opened[0]?.total !== openedSum) {
    fail("סך הפניות שנפתחו אינו שווה לסכום הנקודות במגמה");
  }
  if (resolved[0]?.total !== resolvedSum) {
    fail("סך הפניות שטופלו אינו שווה לסכום הנקודות במגמה");
  }

  if (typeof body.bucket !== "string" || !BUCKETS.includes(body.bucket)) {
    fail("גודל הפריט בציר הזמן אינו נתמך");
  }
  if (typeof body.timezone !== "string" || body.timezone.length === 0) {
    fail("אזור הזמן חסר");
  }
  return value as IncidentTrendResponse;
}

export function validateOpenIncidents(value: unknown): OpenIncidentsResponse {
  const body = withCapture(value, "פניות פתוחות");
  const states = checkedArray(body.states, "states", isStateBucket);
  if (!isCount(body.total_open) || !isCount(body.unknown_active_count)) {
    fail("מוני הפניות הפתוחות חסרים");
  }
  if (states.reduce((sum, bucket) => sum + bucket.count, 0) !== body.total_open) {
    fail("סך הפניות הפתוחות אינו שווה לסכום המצבים");
  }
  return value as OpenIncidentsResponse;
}

export function validateOldestOpen(value: unknown): OldestOpenResponse {
  const body = withCapture(value, "פניות פתוחות ותיקות");
  const incidents = checkedArray(body.incidents, "incidents", isOldestIncident);
  if (!isCount(body.missing_opened_at_count) || !isCount(body.invalid_future_opened_at_count)) {
    fail("מוני הרשומות שהוחרגו חסרים");
  }
  // Every listed incident opened at or before the capture instant, by the same
  // eligibility rule that produced the exclusion counts.
  const captured = Date.parse(body.captured_at as string);
  for (const incident of incidents) {
    if (Date.parse(incident.opened_at) > captured) {
      fail("פנייה שנפתחה אחרי מועד הדגימה מופיעה ברשימה");
    }
  }
  return value as OldestOpenResponse;
}

export function validateIncidentLifecycle(value: unknown): IncidentLifecycleResponse {
  const body = withRange(value, "מצב הפניות שנפתחו");
  requireOpenedEnvelope(body, "מצב הפניות שנפתחו");
  const states = checkedArray(body.states, "states", isStateBucket);
  if (!isCount(body.total)) {
    fail("סך הפניות חסר");
  }
  // The strip is a partition of the period's arrivals: its parts are its whole.
  // A strip that summed to less would read as "some arrivals are in no state"
  // and one that summed to more would count a ticket twice, and either renders
  // as an ordinary row of counts.
  if (states.reduce((sum, bucket) => sum + bucket.count, 0) !== body.total) {
    fail("סך הפניות שנפתחו אינו שווה לסכום המצבים");
  }
  const seen = new Set<number | null>();
  for (const bucket of states) {
    if (seen.has(bucket.state)) {
      fail("מצב מופיע פעמיים במצב הפניות שנפתחו");
    }
    seen.add(bucket.state);
  }
  return value as IncidentLifecycleResponse;
}

function isResolvedIncident(value: unknown): value is ResolvedIncident {
  return (
    isRecord(value) &&
    typeof value.sys_id === "string" &&
    isStringOrNull(value.number) &&
    isStringOrNull(value.short_description) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isAwareTimestamp(value.opened_at) &&
    isAwareTimestamp(value.resolved_at) &&
    // The ranking only admits a strictly positive interval; anything else is an
    // excluded row, so a zero or a negative here means the server broke its own
    // rule and formatting it would present a data fault as a duration.
    isNumber(value.resolution_seconds) &&
    value.resolution_seconds > 0
  );
}

export function validateLongestResolved(value: unknown): LongestResolvedResponse {
  const body = withRange(value, "הפניות שטיפולן ארך הכי הרבה");
  if (body.time_axis !== "resolved_current_mirror" || body.axis_field !== "resolved_at") {
    fail("הפניות שטיפולן ארך הכי הרבה: ציר הזמן של התגובה אינו מועד הטיפול");
  }
  const incidents = checkedArray(body.incidents, "incidents", isResolvedIncident);
  if (!isCount(body.excluded_count)) {
    fail("מונה הרשומות שהוחרגו חסר");
  }
  incidents.forEach((incident, index) => {
    // The duration says what the two timestamps say. They are one fact written
    // twice, so a disagreement is a backend fault - and the one on screen is the
    // duration, which would simply be wrong.
    const interval = (Date.parse(incident.resolved_at) - Date.parse(incident.opened_at)) / 1000;
    if (Math.abs(interval - incident.resolution_seconds) > 1) {
      fail("משך הטיפול אינו מתיישב עם מועדי הפתיחה והטיפול");
    }
    // Ranked longest first. The page labels the list that way, and a list in any
    // other order would still look like a ranking.
    const previous = incidents[index - 1];
    if (previous && previous.resolution_seconds < incident.resolution_seconds) {
      fail("הרשימה אינה ממוינת לפי משך הטיפול");
    }
  });
  return value as LongestResolvedResponse;
}
