import type { AppliedRange, MappingStatus } from "@/types/analytics";
import type {
  BoardResponse,
  DurationRecord,
  DurationResponse,
  NatureResponse,
  NatureTeam,
  NatureValue,
  ProjectTotal,
  ResourceKey,
  ResourceRequest,
  ResourceResponse,
  ResourceUnit,
  StageCount,
  StageKey,
  TeamDuration,
  TeamRef,
} from "@/types/dashboards";

import { MalformedResponseError } from "./validate";

/**
 * The runtime shape check for the three dashboards' responses.
 *
 * The interfaces in `types/dashboards` are what the backend promises, and a promise is not a
 * guarantee once a proxy or a version skew sits between the two. A response that cannot be
 * rendered is rejected here and becomes that panel's error state - not repaired: turning a
 * missing average into zero or a broken list into an empty one would draw a confident, wrong
 * dashboard.
 *
 * Asks only what rendering needs, plus the invariants that make a figure honest: a share is a
 * fraction, the counts that describe a population are whole numbers, and a duration is never
 * negative.
 */

function fail(what: string): never {
  throw new MalformedResponseError(what);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function record(value: unknown, what: string): Record<string, unknown> {
  return isRecord(value) ? value : fail(what);
}

function count(value: unknown, what: string): number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0
    ? value
    : fail(`${what} אינו מספר שלם`);
}

function amount(value: unknown, what: string): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? value
    : fail(`${what} אינו מספר`);
}

function text(value: unknown, what: string): string {
  return typeof value === "string" ? value : fail(`${what} אינו טקסט`);
}

function textOrNull(value: unknown, what: string): string | null {
  return value === null ? null : text(value, what);
}

function list(value: unknown, what: string): unknown[] {
  return Array.isArray(value) ? value : fail(`${what} אינו רשימה`);
}

const MAPPING: readonly string[] = ["mapped", "unmapped", "ambiguous", "none"];
const STAGES: readonly string[] = [
  "new",
  "open",
  "awaiting_caller",
  "in_progress",
  "closed",
  "investigating",
  "resolved",
];
const RESOURCES: readonly string[] = ["object_storage", "block_storage", "memory", "cpu"];
const UNITS: readonly string[] = ["TB", "GB", "vCPU"];

function appliedRange(value: unknown): AppliedRange {
  const body = record(value, "הטווח");
  return {
    start: text(body.start, "תחילת הטווח"),
    end: text(body.end, "סוף הטווח"),
    timezone: text(body.timezone, "אזור הזמן"),
  };
}

function team(body: Record<string, unknown>): TeamRef {
  const status = body.mapping_status;
  if (typeof status !== "string" || !MAPPING.includes(status)) fail("מצב מיפוי הצוות שגוי");
  return {
    team_id: textOrNull(body.team_id, "מזהה הצוות"),
    team_name: textOrNull(body.team_name ?? null, "שם הצוות"),
    mapping_status: status as MappingStatus,
  };
}

function impacts(value: unknown): string[] {
  return list(value ?? [], "בחירת ה-Impact").map((item) => text(item, "רמת Impact"));
}

function stage(value: unknown): StageCount {
  const body = record(value, "שלב");
  const key = body.key;
  if (typeof key !== "string" || !STAGES.includes(key)) fail("מפתח שלב שגוי");
  const share = body.share;
  if (share !== null && !(typeof share === "number" && share >= 0 && share <= 1)) {
    fail("חלק מהשלבים אינו שבר");
  }
  return {
    key: key as StageKey,
    label: text(body.label, "שם שלב"),
    count: count(body.count, "ספירת שלב"),
    share: share as number | null,
  };
}

export function validateBoard(value: unknown): BoardResponse {
  const body = record(value, "תגובת הסטטוסים");
  const stages = list(body.stages, "השלבים").map(stage);
  const total = count(body.total, "סך השלבים");
  if (stages.reduce((sum, item) => sum + item.count, 0) !== total) {
    fail("סך השלבים אינו שווה לסכום ספירותיהם");
  }
  return {
    applied_range: appliedRange(body.applied_range),
    impacts: impacts(body.impacts),
    stages,
    total,
    unclassified_count: count(body.unclassified_count, "רשומות ללא סטטוס"),
    unsupported_count: count(body.unsupported_count, "רשומות עם סטטוס לא נתמך"),
  };
}

function teamDuration(value: unknown): TeamDuration {
  const body = record(value, "ממוצע צוות");
  return {
    ...team(body),
    average_seconds: amount(body.average_seconds, "הממוצע"),
    count: count(body.count, "מספר הרשומות בממוצע"),
  };
}

function durationRecord(value: unknown): DurationRecord {
  const body = record(value, "רשומה");
  return {
    ...team(body),
    sys_id: text(body.sys_id, "מזהה רשומה"),
    number: textOrNull(body.number, "מספר רשומה"),
    short_description: textOrNull(body.short_description, "כותרת"),
    impact: textOrNull(body.impact ?? null, "Impact"),
    impact_label: textOrNull(body.impact_label ?? null, "תווית Impact"),
    opened_at: text(body.opened_at, "מועד פתיחה"),
    ended_at: textOrNull(body.ended_at ?? null, "מועד סיום"),
    duration_seconds: amount(body.duration_seconds, "משך"),
  };
}

export function validateDuration(value: unknown): DurationResponse {
  const body = record(value, "תגובת המשכים");
  const measured = count(body.measured_count, "רשומות שנמדדו");
  const population = count(body.population_count, "גודל האוכלוסייה");
  if (measured > population) fail("יותר רשומות נמדדו מאשר באוכלוסייה");
  return {
    applied_range: appliedRange(body.applied_range),
    impacts: impacts(body.impacts),
    teams: list(body.teams, "הצוותים").map(teamDuration),
    records: list(body.records, "הרשומות").map(durationRecord),
    measured_count: measured,
    population_count: population,
  };
}

function projectTotal(value: unknown): ProjectTotal {
  const body = record(value, "פרויקט");
  return {
    project: textOrNull(body.project, "שם פרויקט"),
    total: amount(body.total, "סך פרויקט"),
    request_count: count(body.request_count, "מספר בקשות"),
  };
}

function resourceRequest(value: unknown): ResourceRequest {
  const body = record(value, "בקשה");
  const key = body.status_key;
  if (key !== null && (typeof key !== "string" || !STAGES.includes(key))) fail("שלב בקשה שגוי");
  return {
    ...team(body),
    sys_id: text(body.sys_id, "מזהה בקשה"),
    number: textOrNull(body.number, "מספר בקשה"),
    short_description: textOrNull(body.short_description, "כותרת בקשה"),
    project: textOrNull(body.project, "פרויקט"),
    quantity: amount(body.quantity, "כמות"),
    planned_date: textOrNull(body.planned_date, "תאריך מתוכנן"),
    status_key: key as StageKey | null,
    status_label: textOrNull(body.status_label, "שם סטטוס"),
    status_value: textOrNull(body.status_value, "ערך סטטוס"),
  };
}

export function validateResource(value: unknown): ResourceResponse {
  const body = record(value, "תגובת המשאבים");
  const resource = body.resource;
  const unit = body.unit;
  if (typeof resource !== "string" || !RESOURCES.includes(resource)) fail("משאב שגוי");
  if (typeof unit !== "string" || !UNITS.includes(unit)) fail("יחידת מידה שגויה");
  const measured = count(body.measured_count, "בקשות שביקשו את המשאב");
  const population = count(body.population_count, "גודל האוכלוסייה");
  if (measured > population) fail("יותר בקשות ביקשו משאב מאשר באוכלוסייה");
  return {
    applied_range: appliedRange(body.applied_range),
    impacts: impacts(body.impacts),
    resource: resource as ResourceKey,
    unit: unit as ResourceUnit,
    projects: list(body.projects, "הפרויקטים").map(projectTotal),
    requests: list(body.requests, "הבקשות").map(resourceRequest),
    measured_count: measured,
    population_count: population,
  };
}

function natureValue(value: unknown): NatureValue {
  const body = record(value, "מהות");
  return {
    key: text(body.key, "מפתח מהות"),
    label: text(body.label, "שם מהות"),
    count: count(body.count, "ספירת מהות"),
  };
}

function natureTeam(value: unknown): NatureTeam {
  const body = record(value, "צוות");
  const natures = list(body.natures, "המהויות").map(natureValue);
  const total = count(body.total, "סך הצוות");
  if (natures.reduce((sum, item) => sum + item.count, 0) !== total) {
    fail("סך הצוות אינו שווה לסכום המהויות");
  }
  return { ...team(body), total, natures };
}

export function validateNature(value: unknown): NatureResponse {
  const body = record(value, "תגובת המהות");
  return {
    applied_range: appliedRange(body.applied_range),
    natures: list(body.natures, "המהויות").map(natureValue),
    teams: list(body.teams, "הצוותים").map(natureTeam),
    classified_count: count(body.classified_count, "תקלות שסווגו"),
    unclassified_count: count(body.unclassified_count, "תקלות שלא סווגו"),
  };
}
