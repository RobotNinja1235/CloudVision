import type {
  DciBucket,
  DciDownLine,
  DciFamily,
  DciFamilySummary,
  DciHistoryResponse,
  DciLastAttempt,
  DciLastChange,
  DciLineDetail,
  DciMeasurement,
  DciOutage,
  DciPairDetailResponse,
  DciPairSummary,
  DciSite,
  DciSourceStatus,
  DciTopologyResponse,
} from "@/types/dci";
import {
  DCI_BUCKET_SIZES,
  DCI_FAMILIES,
  DCI_FAMILY_STATES,
  DCI_LINE_STATES,
  DCI_OUTAGE_ENDS,
  DCI_PAIR_REASONS,
  DCI_PAIR_STATES,
  DCI_RUN_STATUSES,
  DCI_UNKNOWN_REASONS,
} from "@/types/dci";

import { MalformedResponseError } from "./validate";

/**
 * The runtime check for DCI responses: their shape, and the invariants one
 * response makes about itself.
 *
 * Shape is the same defence every dashboard has - a payload that cannot be
 * rendered is rejected at the boundary and becomes that surface's error state
 * instead of an exception that unmounts the page.
 *
 * **The invariants matter more here than anywhere else.** The DCI page draws a
 * picture, and a picture hides contradictions that a table would show: a pair
 * whose DATA and OOB counts do not add up to its line count still renders as a
 * tidy tile, and a pair naming a site the response did not return still gets a
 * path drawn to *some* card. Phase 19 guarantees one response describes one
 * publication, so any of these is a real fault - and the page says so rather
 * than repairing it. A repaired contradiction is a confident wrong answer.
 *
 * Differences *between* responses are not checked here. Two responses may
 * legitimately describe two publications; `published_run_id` tells them apart,
 * and the page compares them where it holds both.
 */

/** A same-snapshot contradiction: well-formed, and impossible. */
export class DciInconsistencyError extends Error {
  constructor(what: string) {
    super(`נתוני DCI סותרים: ${what}`);
    this.name = "DciInconsistencyError";
  }
}

function malformed(what: string): never {
  throw new MalformedResponseError(what);
}

function inconsistent(what: string): never {
  throw new DciInconsistencyError(what);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function isNonNegative(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0;
}

function isTimestamp(value: unknown): value is string {
  return typeof value === "string" && !Number.isNaN(Date.parse(value));
}

function isTimestampOrNull(value: unknown): value is string | null {
  return value === null || isTimestamp(value);
}

function isOneOf<T extends string>(options: readonly T[], value: unknown): value is T {
  return typeof value === "string" && (options as readonly string[]).includes(value);
}

function isStringList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isMeasurementOrNull(value: unknown): value is DciMeasurement | null {
  if (value === null) return true;
  return (
    isRecord(value) &&
    typeof value.value === "number" &&
    Number.isFinite(value.value) &&
    typeof value.unit === "string" &&
    value.unit !== ""
  );
}

function list(value: unknown, field: string): unknown[] {
  if (!Array.isArray(value)) malformed(`השדה ${field} אינו רשימה`);
  return value;
}

function checkAttempt(value: unknown): DciLastAttempt | null {
  if (value === null) return null;
  if (
    !isRecord(value) ||
    !isCount(value.run_id) ||
    !isOneOf(DCI_RUN_STATUSES, value.status) ||
    !isTimestamp(value.started_at) ||
    !isTimestampOrNull(value.finished_at) ||
    !(value.error_kind === null || typeof value.error_kind === "string")
  ) {
    malformed("הניסיון האחרון לקרוא את המקור");
  }
  return value as unknown as DciLastAttempt;
}

function checkSource(value: unknown): DciSourceStatus {
  if (
    !isRecord(value) ||
    typeof value.name !== "string" ||
    typeof value.configured !== "boolean" ||
    !isTimestampOrNull(value.published_at) ||
    !(value.published_run_id === null || isCount(value.published_run_id)) ||
    !(value.age_seconds === null || typeof value.age_seconds === "number") ||
    !isCount(value.freshness_threshold_seconds) ||
    typeof value.is_stale !== "boolean" ||
    !isCount(value.expected_site_count) ||
    !isCount(value.site_count)
  ) {
    malformed("מצב המקור");
  }
  checkAttempt(value.last_attempt);
  // Nothing published is, by definition, nothing current.
  if (value.published_at === null && !value.is_stale) {
    inconsistent("מקור ללא פרסום מסומן כעדכני");
  }
  return value as unknown as DciSourceStatus;
}

function checkSite(value: unknown): DciSite {
  if (!isRecord(value) || typeof value.key !== "string" || value.key === "") {
    malformed("אתר ללא מזהה");
  }
  if (typeof value.display_name !== "string") malformed(`שם האתר ${value.key}`);
  return value as unknown as DciSite;
}

function checkFamily(value: unknown, family: DciFamily): DciFamilySummary {
  if (
    !isRecord(value) ||
    !isOneOf(DCI_FAMILY_STATES, value.state) ||
    !isCount(value.line_count) ||
    !isCount(value.up) ||
    !isCount(value.down) ||
    !isCount(value.unknown)
  ) {
    malformed(`סיכום סוג ${family}`);
  }
  if (value.up + value.down + value.unknown !== value.line_count) {
    inconsistent(`מצבי הקווים בסוג ${family} אינם מסתכמים למספר הקווים`);
  }
  // ABSENT means "no line of this family" - and only that.
  if ((value.state === "ABSENT") !== (value.line_count === 0)) {
    inconsistent(`סוג ${family} מסומן כחסר בניגוד למספר הקווים שלו`);
  }
  // The redundancy tier is the backend's judgement, and the counts beside it
  // are what a reader checks it against: a family drawn as "last line" with two
  // lines still up, or as "redundancy remains" with one, is a picture that
  // disagrees with its own numbers.
  if (value.state === "AT_RISK" && !(value.up === 1 && value.down >= 1 && value.unknown === 0)) {
    inconsistent(`סוג ${family} מסומן כבסיכון בניגוד למספר הקווים הפעילים בו`);
  }
  if (value.state === "PARTIAL" && !(value.up >= 2 && value.down >= 1 && value.unknown === 0)) {
    inconsistent(`סוג ${family} מסומן כחלקי בניגוד למספר הקווים הפעילים בו`);
  }
  return value as unknown as DciFamilySummary;
}

function checkDownLine(value: unknown): DciDownLine {
  if (
    !isRecord(value) ||
    typeof value.key !== "string" ||
    value.key === "" ||
    typeof value.display_name !== "string" ||
    !isOneOf(DCI_FAMILIES, value.family) ||
    !isTimestamp(value.since) ||
    typeof value.since_confirmed !== "boolean"
  ) {
    malformed("קו שנפל");
  }
  return value as unknown as DciDownLine;
}

function checkPair(value: unknown): DciPairSummary {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    value.id === "" ||
    typeof value.site_a !== "string" ||
    typeof value.site_b !== "string" ||
    !isOneOf(DCI_PAIR_STATES, value.state) ||
    !isOneOf(DCI_PAIR_REASONS, value.reason) ||
    !isCount(value.line_count) ||
    !isCount(value.data_count) ||
    !isCount(value.oob_count) ||
    !isRecord(value.families) ||
    !isTimestampOrNull(value.newest_observed_at) ||
    !isTimestampOrNull(value.oldest_observed_at) ||
    typeof value.is_stale !== "boolean" ||
    !isMeasurementOrNull(value.throughput) ||
    !isMeasurementOrNull(value.latency)
  ) {
    malformed("סיכום זוג אתרים");
  }
  const families = value.families as Record<string, unknown>;
  const data = checkFamily(families.DATA, "DATA");
  const oob = checkFamily(families.OOB, "OOB");
  const downLines = list(value.down_lines, "down_lines").map(checkDownLine);

  // A pair exists because at least one circuit does. A zero-line pair is not
  // an empty pair; it is a relationship the source never reported.
  if (value.line_count < 1) inconsistent(`לזוג ${value.id} אין קווים`);
  if (value.site_a === value.site_b) inconsistent(`הזוג ${value.id} מחבר אתר לעצמו`);
  if (value.data_count + value.oob_count !== value.line_count) {
    inconsistent(`קווי DATA ו-OOB של הזוג ${value.id} אינם מסתכמים למספר הקווים`);
  }
  if (data.line_count !== value.data_count || oob.line_count !== value.oob_count) {
    inconsistent(`סיכום הסוגים של הזוג ${value.id} אינו תואם את ספירת הקווים`);
  }
  // The lines named as down are the lines counted as down: the list and the
  // counts are made from the same readings, so each family's list is exactly as
  // long as its count and no line appears twice.
  if (new Set(downLines.map((line) => line.key)).size !== downLines.length) {
    inconsistent(`קו מופיע פעמיים ברשימת הקווים שנפלו של הזוג ${value.id}`);
  }
  for (const [family, summary] of [
    ["DATA", data],
    ["OOB", oob],
  ] as const) {
    if (downLines.filter((line) => line.family === family).length !== summary.down) {
      inconsistent(`רשימת קווי ${family} שנפלו בזוג ${value.id} אינה תואמת את ספירת הקווים שלמטה`);
    }
  }
  return value as unknown as DciPairSummary;
}

/** A line cannot have fallen after the answer that reports it was written. */
function checkFallsBefore(pair: DciPairSummary, asOf: string): void {
  for (const line of pair.down_lines) {
    if (Date.parse(line.since) > Date.parse(asOf)) {
      inconsistent(`הקו ${line.display_name} מסומן כנפל אחרי מועד התשובה`);
    }
  }
}

/** The canonical, order-free name of a site pair, for duplicate detection. */
function unordered(pair: DciPairSummary): string {
  return JSON.stringify([pair.site_a, pair.site_b].sort());
}

export function validateDciTopology(value: unknown): DciTopologyResponse {
  if (!isRecord(value) || !isTimestamp(value.as_of)) malformed("טופולוגיית DCI");
  const source = checkSource(value.source);
  const sites = list(value.sites, "sites").map(checkSite);
  const pairs = list(value.pairs, "pairs").map(checkPair);
  if (!isStringList(value.available_metrics)) malformed("רשימת המדדים הזמינים");

  const siteKeys = new Set(sites.map((site) => site.key));
  if (siteKeys.size !== sites.length) inconsistent("אתר מופיע יותר מפעם אחת");
  if (sites.length !== source.site_count) {
    inconsistent("מספר האתרים ברשימה שונה ממספר האתרים במצב המקור");
  }

  const ids = new Set<string>();
  const endpoints = new Set<string>();
  for (const pair of pairs) {
    checkFallsBefore(pair, value.as_of);
    if (!siteKeys.has(pair.site_a) || !siteKeys.has(pair.site_b)) {
      inconsistent(`הזוג ${pair.id} מפנה לאתר שלא הוחזר`);
    }
    if (ids.has(pair.id)) inconsistent(`הזוג ${pair.id} מופיע יותר מפעם אחת`);
    const name = unordered(pair);
    if (endpoints.has(name)) inconsistent("אותו זוג אתרים מופיע פעמיים");
    ids.add(pair.id);
    endpoints.add(name);
  }
  return value as unknown as DciTopologyResponse;
}

function checkLastChange(value: unknown): DciLastChange | null {
  if (value === null) return null;
  if (
    !isRecord(value) ||
    !isOneOf(DCI_LINE_STATES, value.from_state) ||
    !isOneOf(DCI_LINE_STATES, value.to_state) ||
    !isTimestamp(value.not_before) ||
    !isTimestamp(value.at)
  ) {
    malformed("השינוי האחרון של קו");
  }
  return value as unknown as DciLastChange;
}

function checkLine(value: unknown): DciLineDetail {
  if (
    !isRecord(value) ||
    typeof value.key !== "string" ||
    value.key === "" ||
    typeof value.display_name !== "string" ||
    !isOneOf(DCI_FAMILIES, value.family) ||
    !isOneOf(DCI_LINE_STATES, value.state) ||
    !(value.reported_state === null || isOneOf(DCI_LINE_STATES, value.reported_state)) ||
    !(value.unknown_reason === null || isOneOf(DCI_UNKNOWN_REASONS, value.unknown_reason)) ||
    !isTimestampOrNull(value.observed_at) ||
    !(value.age_seconds === null || typeof value.age_seconds === "number") ||
    typeof value.is_stale !== "boolean" ||
    !isMeasurementOrNull(value.capacity) ||
    !isMeasurementOrNull(value.throughput) ||
    !isMeasurementOrNull(value.utilization) ||
    !isMeasurementOrNull(value.latency)
  ) {
    malformed("פרטי קו");
  }
  checkLastChange(value.last_change);
  // UNKNOWN always says why, and UP or DOWN never needs to.
  if ((value.state === "UNKNOWN") !== (value.unknown_reason !== null)) {
    inconsistent(`הסיבה למצב הלא ידוע של הקו ${value.display_name} אינה תואמת את מצבו`);
  }
  return value as unknown as DciLineDetail;
}

export function validateDciPairDetail(value: unknown): DciPairDetailResponse {
  if (!isRecord(value) || !isTimestamp(value.as_of)) malformed("פרטי זוג אתרים");
  checkSource(value.source);
  const pair = checkPair(value.pair);
  checkFallsBefore(pair, value.as_of);
  const lines = list(value.lines, "lines").map(checkLine);

  if (new Set(lines.map((line) => line.key)).size !== lines.length) {
    inconsistent("קו מופיע יותר מפעם אחת");
  }
  if (lines.length !== pair.line_count) {
    inconsistent("מספר הקווים ברשימה שונה ממספר הקווים בסיכום הזוג");
  }
  // The summary and the rows are computed from the same lines in the same
  // response, so every count must agree exactly - per family and per state.
  for (const family of DCI_FAMILIES) {
    const rows = lines.filter((line) => line.family === family);
    const summary = pair.families[family];
    const counted = {
      up: rows.filter((line) => line.state === "UP").length,
      down: rows.filter((line) => line.state === "DOWN").length,
      unknown: rows.filter((line) => line.state === "UNKNOWN").length,
    };
    if (
      rows.length !== summary.line_count ||
      counted.up !== summary.up ||
      counted.down !== summary.down ||
      counted.unknown !== summary.unknown
    ) {
      inconsistent(`קווי ${family} ברשימה אינם תואמים את סיכום הסוג`);
    }
  }
  // Every line the rows say is down is one the summary names as down, and the
  // other way round - the page puts the time on the row, from the summary.
  const down = new Map(pair.down_lines.map((line) => [line.key, line]));
  for (const line of lines) {
    const named = down.get(line.key);
    if (
      (line.state === "DOWN") !== (named !== undefined) ||
      (named && named.family !== line.family)
    ) {
      inconsistent(`הקו ${line.display_name} אינו תואם את רשימת הקווים שנפלו`);
    }
  }
  return value as unknown as DciPairDetailResponse;
}

function checkBucket(value: unknown): DciBucket {
  if (
    !isRecord(value) ||
    !isTimestamp(value.start) ||
    !isTimestamp(value.end) ||
    !isCount(value.observations) ||
    !isCount(value.up) ||
    !isCount(value.down) ||
    !isCount(value.unknown) ||
    !isCount(value.lines_observed) ||
    !isCount(value.lines_down) ||
    !isCount(value.outage_starts)
  ) {
    malformed("פרק זמן בהיסטוריה");
  }
  if (Date.parse(value.start) >= Date.parse(value.end)) inconsistent("פרק זמן ריק או הפוך");
  if (value.up + value.down + value.unknown !== value.observations) {
    inconsistent("הדגימות לפי מצב אינן מסתכמות למספר הדגימות");
  }
  if (value.lines_down > value.lines_observed) inconsistent("יותר קווים למטה מקווים שנצפו");
  // Every outage start is a DOWN sample.
  if (value.outage_starts > value.down) inconsistent("יותר תחילות נפילה מדגימות למטה");
  return value as unknown as DciBucket;
}

function checkOutage(value: unknown): DciOutage {
  if (
    !isRecord(value) ||
    typeof value.link_key !== "string" ||
    typeof value.line !== "string" ||
    !isOneOf(DCI_FAMILIES, value.family) ||
    typeof value.pair_id !== "string" ||
    !isTimestampOrNull(value.started_at) ||
    !isTimestampOrNull(value.start_not_before) ||
    typeof value.start_confirmed !== "boolean" ||
    typeof value.started_before_range !== "boolean" ||
    !isTimestamp(value.last_down_observed_at) ||
    !isTimestampOrNull(value.recovered_at) ||
    !isTimestampOrNull(value.recovery_not_before) ||
    typeof value.recovery_confirmed !== "boolean" ||
    !isOneOf(DCI_OUTAGE_ENDS, value.end) ||
    !isCount(value.evidence_gaps) ||
    !(value.duration_seconds_at_least === null || isNonNegative(value.duration_seconds_at_least)) ||
    !(value.duration_seconds_at_most === null || isNonNegative(value.duration_seconds_at_most))
  ) {
    malformed("נפילת קו");
  }
  if (value.started_before_range === (value.started_at !== null)) {
    inconsistent(`מועד התחלת הנפילה של ${value.line} סותר את מיקומה בטווח`);
  }
  if (value.start_confirmed && value.start_not_before === null) {
    inconsistent(`לנפילה המאומתת של ${value.line} אין גבול תחתון`);
  }
  if (
    (value.end === "recovered") !== value.recovery_confirmed ||
    (value.recovery_confirmed && value.recovered_at === null)
  ) {
    inconsistent(`סיום הנפילה של ${value.line} אינו תואם את החזרה לפעולה`);
  }
  const least = value.duration_seconds_at_least;
  const most = value.duration_seconds_at_most;
  if ((least === null) !== (most === null) || (least !== null && most !== null && least > most)) {
    inconsistent(`גבולות משך הנפילה של ${value.line} אינם תקינים`);
  }
  return value as unknown as DciOutage;
}

export function validateDciHistory(value: unknown): DciHistoryResponse {
  if (
    !isRecord(value) ||
    !isRecord(value.range) ||
    !isTimestamp(value.range.start) ||
    !isTimestamp(value.range.end) ||
    typeof value.range.timezone !== "string" ||
    !(DCI_BUCKET_SIZES as readonly unknown[]).includes(value.bucket) ||
    !(value.pair_id === null || typeof value.pair_id === "string") ||
    typeof value.outages_truncated !== "boolean" ||
    !isStringList(value.available_metrics) ||
    !isStringList(value.unavailable_metrics)
  ) {
    malformed("היסטוריית DCI");
  }
  const series = list(value.series, "series").map(checkBucket);
  list(value.outages, "outages").map(checkOutage);

  // Buckets tile the range: in order, touching, no overlap and no hole.
  for (let index = 1; index < series.length; index += 1) {
    const previous = series[index - 1] as DciBucket;
    const current = series[index] as DciBucket;
    if (Date.parse(previous.end) !== Date.parse(current.start)) {
      inconsistent("פרקי הזמן בהיסטוריה אינם רציפים");
    }
  }
  return value as unknown as DciHistoryResponse;
}
