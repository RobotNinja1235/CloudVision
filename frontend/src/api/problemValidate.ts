import type {
  AxisMetadata,
  CorrelatedMessage,
  LongestOpenResponse,
  LongestResolutionResponse,
  MappingStatus,
  ProblemDetailResponse,
  ProblemRecord,
  ProblemRecordsResponse,
  ProblemServiceBucket,
  ProblemServiceResponse,
  ProblemStateResponse,
  ProblemSummaryResponse,
  ProblemTeamBucket,
  ProblemTeamResponse,
  ProblemTrendResponse,
  ServiceMappingStatus,
  StateBucket,
  TrendPoint,
} from "@/types/problems";

/**
 * The runtime shape and semantic check for problem responses.
 *
 * TypeScript stops existing at build time. The interfaces in `types/problems`
 * describe what the backend *promises*, and a promise is not a guarantee once
 * a proxy, a version skew or a partial failure sits between the two.
 *
 * **Shape alone is not enough.** `age_seconds: -1` is a number,
 * `count: 1.5` is a number, and a summary whose open and closed counts add up
 * to more than its population is three numbers — every one of them
 * type-checks, renders without throwing, and is a lie.
 *
 * A response failing any of these **fails that query** and becomes that panel's
 * error state. Deliberately not repaired: coercing a negative age to a positive
 * one, or a missing average to zero, turns a backend fault into a confident,
 * wrong dashboard.
 */

export class MalformedProblemResponseError extends Error {
  constructor(what: string) {
    super(`תגובת שרת לא תקינה: ${what}`);
    this.name = "MalformedProblemResponseError";
  }
}

function fail(what: string): never {
  throw new MalformedProblemResponseError(what);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A number, and specifically not `NaN` or `Infinity`. */
function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** A count: a non-negative integer. `1.5` and `-1` are neither. */
function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isStringOrNull(value: unknown): value is string | null {
  return value === null || typeof value === "string";
}

function isIntOrNull(value: unknown): value is number | null {
  return value === null || (typeof value === "number" && Number.isInteger(value));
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

function isAwareOrNull(value: unknown): value is string | null {
  return value === null || isAwareTimestamp(value);
}

const MAPPING_STATES: readonly string[] = ["mapped", "unmapped", "ambiguous", "none"];
const SERVICE_MAPPING_STATES: readonly string[] = ["mapped", "unmapped", "none"];

function isMappingStatus(value: unknown): value is MappingStatus {
  return typeof value === "string" && MAPPING_STATES.includes(value);
}

function isServiceMappingStatus(value: unknown): value is ServiceMappingStatus {
  return typeof value === "string" && SERVICE_MAPPING_STATES.includes(value);
}

/**
 * The page's one axis.
 *
 * Both halves must agree. A pair that type-checks but describes nothing real
 * would print a correct-looking subtitle over numbers from another population.
 */
function isAxis(value: unknown): value is AxisMetadata {
  return isRecord(value) && value.time_axis === "opened" && value.axis_field === "opened_at";
}

const BUCKETS: readonly string[] = ["day", "week", "month"];

function checkEnvelope(value: unknown, what: string): Record<string, unknown> {
  if (!isRecord(value)) fail(`${what}: אינה אובייקט`);
  if (!isRecord(value.applied_range)) fail(`${what}: חסר טווח מוחל`);
  if (!isAxis(value.axis)) fail(`${what}: ציר הזמן אינו תקין`);
  return value;
}

/**
 * A mapping that claims a name it is not entitled to.
 *
 * `unmapped` and `none` mean CloudVision has no trusted name; `ambiguous` means
 * it has several and none of them can be trusted. A name arriving with any of
 * those is a backend fault, and rendering it would put a confident team label
 * on another team's work.
 */
function checkTeamNaming(bucket: {
  team_name: string | null;
  mapping_status: MappingStatus;
}): void {
  if (bucket.mapping_status !== "mapped" && bucket.team_name !== null) {
    fail("שם צוות הוחזר עבור מיפוי שאינו חד-משמעי");
  }
  if (bucket.mapping_status === "mapped" && !bucket.team_name) {
    fail("מיפוי צוות מסומן כתקין אך ללא שם");
  }
}

function isTeamBucket(value: unknown): value is ProblemTeamBucket {
  return (
    isRecord(value) &&
    isStringOrNull(value.team_id) &&
    isStringOrNull(value.team_name) &&
    isMappingStatus(value.mapping_status) &&
    isCount(value.count)
  );
}

function isServiceBucket(value: unknown): value is ProblemServiceBucket {
  return (
    isRecord(value) &&
    isStringOrNull(value.service_id) &&
    isStringOrNull(value.service_name) &&
    isServiceMappingStatus(value.mapping_status) &&
    isCount(value.count)
  );
}

function isStateBucket(value: unknown): value is StateBucket {
  return (
    isRecord(value) &&
    isIntOrNull(value.state) &&
    typeof value.label === "string" &&
    value.label.length > 0 &&
    isStringOrNull(value.display_value) &&
    isCount(value.sort_order) &&
    isCount(value.count)
  );
}

/**
 * The sum of a grouped response against the total it reports.
 *
 * The partition is exhaustive by construction — every problem in the population
 * lands in exactly one bucket — so a mismatch means a bucket was dropped, or a
 * row was counted twice. Both render as a perfectly ordinary chart.
 */
function checkTotal(buckets: { count: number }[], total: unknown, what: string): void {
  if (!isCount(total)) fail(`${what}: הסך הכולל אינו תקין`);
  const summed = buckets.reduce((carry, bucket) => carry + bucket.count, 0);
  if (summed !== total) fail(`${what}: סכום הקטגוריות אינו שווה לסך הכולל`);
}

function isProblemRecord(value: unknown): value is ProblemRecord {
  if (
    !isRecord(value) ||
    typeof value.sys_id !== "string" ||
    value.sys_id.length === 0 ||
    !isStringOrNull(value.number) ||
    !isStringOrNull(value.short_description) ||
    !isIntOrNull(value.state) ||
    typeof value.state_label !== "string" ||
    !isStringOrNull(value.state_display_value) ||
    !isStringOrNull(value.team_id) ||
    !isStringOrNull(value.team_name) ||
    !isMappingStatus(value.mapping_status) ||
    !isStringOrNull(value.service_id) ||
    !isStringOrNull(value.service_name) ||
    !isAwareOrNull(value.opened_at) ||
    !isAwareOrNull(value.resolved_at)
  ) {
    return false;
  }
  // A duration is a non-negative quantity of time. Zero is a measurement - a
  // problem opened and resolved in the same second - and rejecting it would
  // turn a real record into a malformed response. A negative one is not a
  // duration at all: it means the record was opened after the instant it was
  // measured against.
  for (const key of ["age_seconds", "resolution_seconds"] as const) {
    const measurement = value[key];
    if (measurement === null || measurement === undefined) continue;
    if (!isNumber(measurement) || measurement < 0) return false;
  }
  return true;
}

/**
 * Whether a ranking is actually ranked.
 *
 * A list that came back in a different order than its heading claims is not a
 * cosmetic fault: the heading is the whole meaning of a top-ten table.
 *
 * Written as a walk over values rather than index arithmetic so it holds under
 * `noUncheckedIndexedAccess`, where every index access is possibly undefined.
 */
function isDescending(measurements: (number | null)[]): boolean {
  let previous: number | null = null;
  for (const measurement of measurements) {
    const value = measurement ?? 0;
    if (previous !== null && value > previous) return false;
    previous = value;
  }
  return true;
}

function readRecords(value: unknown, what: string): ProblemRecord[] {
  if (!Array.isArray(value)) fail(`${what}: רשימת הרשומות אינה מערך`);
  if (!value.every(isProblemRecord)) fail(`${what}: רשומה אינה תקינה`);
  return value as ProblemRecord[];
}

export function validateProblemSummary(value: unknown): ProblemSummaryResponse {
  const body = checkEnvelope(value, "סיכום התקלות");
  const counts = ["opened_count", "still_open_count", "closed_count", "unknown_active_count"];
  for (const key of [...counts, "state_disagreement_count"]) {
    if (!isCount(body[key])) fail(`סיכום התקלות: ${key} אינו מונה תקין`);
  }

  const opened = body.opened_count as number;
  const split =
    (body.still_open_count as number) +
    (body.closed_count as number) +
    (body.unknown_active_count as number);
  // The split is exhaustive: every problem in the population is open, closed or
  // of unknown status. A total that does not reconcile means one of the three
  // is measuring a different set, which no chart would show.
  if (split !== opened) fail("סיכום התקלות: הפילוח אינו מסתכם לאוכלוסייה");
  if ((body.state_disagreement_count as number) > opened) {
    fail("סיכום התקלות: מספר הסתירות גדול מהאוכלוסייה");
  }

  const duration = body.resolution_duration;
  if (!isRecord(duration)) fail("סיכום התקלות: חסר מדד משך טיפול");
  const { average_seconds: average, qualifying_count: qualifying } = duration;
  const contributing = duration.contributing_count;
  if (!isCount(qualifying) || !isCount(contributing)) {
    fail("סיכום התקלות: מוני הכיסוי אינם תקינים");
  }
  if (contributing > qualifying) fail("סיכום התקלות: התורמים רבים מהאוכלוסייה");
  if (qualifying > opened) fail("סיכום התקלות: אוכלוסיית המשך גדולה מהאוכלוסייה");
  if (contributing === 0) {
    // Nothing measurable contributed, so there is no average to report. A
    // number here would be an average of nothing.
    if (average !== null) fail("סיכום התקלות: אין רשומות תורמות אך קיים ממוצע");
  } else if (!isNumber(average) || average < 0) {
    // Zero is reachable honestly: every contributing problem resolved in the
    // second it was opened. Negative is not.
    fail("סיכום התקלות: הממוצע אינו משך זמן תקין");
  }
  return body as unknown as ProblemSummaryResponse;
}

export function validateProblemTrend(value: unknown): ProblemTrendResponse {
  const body = checkEnvelope(value, "מגמת התקלות");
  if (typeof body.timezone !== "string" || !body.timezone) fail("מגמת התקלות: חסר אזור זמן");
  if (typeof body.bucket !== "string" || !BUCKETS.includes(body.bucket)) {
    fail("מגמת התקלות: גודל החלוקה אינו מוכר");
  }
  if (!Array.isArray(body.points)) fail("מגמת התקלות: הסדרה אינה מערך");

  const points = body.points as TrendPoint[];
  for (const point of body.points) {
    if (!isRecord(point) || !isAwareTimestamp(point.bucket_start) || !isCount(point.opened)) {
      fail("מגמת התקלות: נקודה אינה תקינה");
    }
  }
  // The series is the total. A trend whose points do not add up to the figure
  // beside it is two different answers to one question.
  const summed = points.reduce((carry, point) => carry + point.opened, 0);
  if (!isCount(body.opened_total) || summed !== body.opened_total) {
    fail("מגמת התקלות: סכום הנקודות אינו שווה לסך הכולל");
  }
  return body as unknown as ProblemTrendResponse;
}

export function validateProblemStates(value: unknown): ProblemStateResponse {
  const body = checkEnvelope(value, "התקלות לפי מצב");
  if (!Array.isArray(body.states) || !body.states.every(isStateBucket)) {
    fail("התקלות לפי מצב: קטגוריה אינה תקינה");
  }
  const states = body.states as StateBucket[];
  checkTotal(states, body.total, "התקלות לפי מצב");
  // One state, one bucket. A repeated value would draw two bars for one thing.
  const seen = new Set(states.map((bucket) => bucket.state));
  if (seen.size !== states.length) fail("התקלות לפי מצב: מצב מופיע יותר מפעם אחת");
  return body as unknown as ProblemStateResponse;
}

export function validateProblemTeams(value: unknown): ProblemTeamResponse {
  const body = checkEnvelope(value, "התקלות לפי צוות");
  if (!Array.isArray(body.teams) || !body.teams.every(isTeamBucket)) {
    fail("התקלות לפי צוות: קטגוריה אינה תקינה");
  }
  const teams = body.teams as ProblemTeamBucket[];
  teams.forEach(checkTeamNaming);
  checkTotal(teams, body.total, "התקלות לפי צוות");
  return body as unknown as ProblemTeamResponse;
}

export function validateProblemServices(value: unknown): ProblemServiceResponse {
  const body = checkEnvelope(value, "התקלות לפי שירות");
  if (!Array.isArray(body.services) || !body.services.every(isServiceBucket)) {
    fail("התקלות לפי שירות: קטגוריה אינה תקינה");
  }
  const services = body.services as ProblemServiceBucket[];
  for (const bucket of services) {
    // A name that arrived without a catalogue match is a name from nowhere.
    if (bucket.mapping_status !== "mapped" && bucket.service_name !== null) {
      fail("התקלות לפי שירות: שם שירות הוחזר ללא התאמה בקטלוג");
    }
    if (bucket.mapping_status === "mapped" && !bucket.service_name) {
      fail("התקלות לפי שירות: התאמה בקטלוג ללא שם");
    }
  }
  checkTotal(services, body.total, "התקלות לפי שירות");
  return body as unknown as ProblemServiceResponse;
}

export function validateLongestOpen(value: unknown): LongestOpenResponse {
  if (!isRecord(value)) fail("התקלות הפתוחות: אינה אובייקט");
  if (!isAwareTimestamp(value.captured_at)) fail("התקלות הפתוחות: חסר מועד קריאה");
  // A snapshot is not filtered by a range, and must not claim to be.
  if ("applied_range" in value) fail("התקלות הפתוחות: תמונת מצב עם טווח מוחל");
  const problems = readRecords(value.problems, "התקלות הפתוחות");
  for (const key of ["missing_opened_at_count", "invalid_future_opened_at_count"]) {
    if (!isCount(value[key])) fail(`התקלות הפתוחות: ${key} אינו מונה תקין`);
  }
  // Every ranked row is open and therefore has an age. A row without one was
  // not eligible for this list at all.
  if (problems.some((problem) => problem.age_seconds === null)) {
    fail("התקלות הפתוחות: רשומה מדורגת ללא גיל");
  }
  // Oldest first. The order is the answer, and a re-sorted list would present a
  // different one under the same heading.
  if (!isDescending(problems.map((problem) => problem.age_seconds))) {
    fail("התקלות הפתוחות: הדירוג אינו מהוותיקה לחדשה");
  }
  return value as unknown as LongestOpenResponse;
}

export function validateLongestResolution(value: unknown): LongestResolutionResponse {
  const body = checkEnvelope(value, "משכי הטיפול");
  const problems = readRecords(body.problems, "משכי הטיפול");
  if (!isCount(body.excluded_count)) fail("משכי הטיפול: מונה ההחרגות אינו תקין");
  if (problems.some((problem) => problem.resolution_seconds === null)) {
    fail("משכי הטיפול: רשומה מדורגת ללא משך");
  }
  if (!isDescending(problems.map((problem) => problem.resolution_seconds))) {
    fail("משכי הטיפול: הדירוג אינו מהארוך לקצר");
  }
  return body as unknown as LongestResolutionResponse;
}

export function validateProblemRecords(value: unknown): ProblemRecordsResponse {
  const body = checkEnvelope(value, "רשומות התקלות");
  const problems = readRecords(body.problems, "רשומות התקלות");
  if (!isCount(body.total)) fail("רשומות התקלות: הסך הכולל אינו תקין");
  // The list is capped; the total is the population. More rows than the
  // population means the two describe different sets.
  if (problems.length > (body.total as number)) {
    fail("רשומות התקלות: הוחזרו יותר רשומות מגודל האוכלוסייה");
  }
  return body as unknown as ProblemRecordsResponse;
}

function isMessage(value: unknown): value is CorrelatedMessage {
  return (
    isRecord(value) &&
    typeof value.message_id === "number" &&
    Number.isInteger(value.message_id) &&
    isAwareOrNull(value.message_timestamp) &&
    isStringOrNull(value.sender) &&
    typeof value.text === "string" &&
    typeof value.correlation_status === "string" &&
    (value.confidence === null ||
      (isNumber(value.confidence) && value.confidence >= 0 && value.confidence <= 1))
  );
}

export function validateProblemDetail(value: unknown): ProblemDetailResponse {
  if (!isRecord(value)) fail("פרטי התקלה: אינה אובייקט");
  if (!isProblemRecord({ ...value, age_seconds: null, resolution_seconds: null })) {
    fail("פרטי התקלה: שדות המקור אינם תקינים");
  }
  if (value.active !== null && typeof value.active !== "boolean") {
    fail("פרטי התקלה: סימון הפתיחה אינו תקין");
  }
  if (!Array.isArray(value.messages) || !value.messages.every(isMessage)) {
    fail("פרטי התקלה: הודעה מקושרת אינה תקינה");
  }
  const messages = value.messages as CorrelatedMessage[];
  // Canonical message identity. The same message arriving twice would be one
  // human sentence shown twice, which is the double-counting in miniature.
  const identities = new Set(messages.map((message) => message.message_id));
  if (identities.size !== messages.length) fail("פרטי התקלה: הודעה מופיעה יותר מפעם אחת");
  return value as unknown as ProblemDetailResponse;
}
