import type { AppliedRange, MappingStatus } from "@/types/analytics";
import type {
  BoardResponse,
  DurationRecord,
  DurationResponse,
  FalseUrgentResponse,
  FalseUrgentState,
  FalseUrgentTeam,
  NatureResponse,
  NatureTeam,
  NatureValue,
  ProjectTotal,
  RecordDetail,
  ResourceKey,
  ResourceRequest,
  ResourceResponse,
  ResourceUnit,
  SlaState,
  StageCount,
  StageKey,
  RecordsDateKind,
  StatusRecord,
  StatusRecordsResponse,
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
const UNITS: readonly string[] = ["TB", "GB"];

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
    requester: textOrNull(body.requester ?? null, "סוג הפונה"),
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

const SLA_STATES: readonly string[] = ["ok", "warn", "late"];

function slaState(value: unknown): SlaState | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string" || !SLA_STATES.includes(value)) fail("מצב ה-SLA שגוי");
  return value as SlaState;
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
    sla_state: slaState(body.sla_state),
    service: textOrNull(body.service ?? null, "שירות"),
    project: textOrNull(body.project ?? null, "פרויקט"),
    project_id: textOrNull(body.project_id ?? null, "מזהה פרויקט"),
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
    project_id: textOrNull(body.project_id ?? null, "מזהה פרויקט"),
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
    number: textOrNull(body.number, "מספר"),
    short_description: textOrNull(body.short_description, "כותרת בקשה"),
    project_id: textOrNull(body.project_id ?? null, "מזהה פרויקט"),
    project: textOrNull(body.project, "פרויקט"),
    impact: textOrNull(body.impact ?? null, "Impact"),
    impact_label: textOrNull(body.impact_label ?? null, "תווית Impact"),
    quantity: amount(body.quantity, "כמות"),
    opened_at: textOrNull(body.opened_at ?? null, "מועד פתיחה"),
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
    requester: text(body.requester ?? "all", "סוג הפונה"),
    resource: resource as ResourceKey,
    unit: unit as ResourceUnit,
    projects: list(body.projects, "הפרויקטים").map(projectTotal),
    requests: list(body.requests, "הבקשות").map(resourceRequest),
    measured_count: measured,
    population_count: population,
  };
}

function statusRecord(value: unknown): StatusRecord {
  const body = record(value, "רשומה");
  return {
    ...team(body),
    sys_id: text(body.sys_id, "מזהה רשומה"),
    number: textOrNull(body.number, "מספר רשומה"),
    short_description: textOrNull(body.short_description, "כותרת"),
    impact: textOrNull(body.impact ?? null, "Impact"),
    impact_label: textOrNull(body.impact_label ?? null, "תווית Impact"),
    date: textOrNull(body.date ?? null, "תאריך"),
    service: textOrNull(body.service ?? null, "שירות"),
    project: textOrNull(body.project ?? null, "פרויקט"),
    project_id: textOrNull(body.project_id ?? null, "מזהה פרויקט"),
    duration_seconds: numberOrNull(body.duration_seconds, "משך"),
    quantity: numberOrNull(body.quantity, "כמות"),
    unit: textOrNull(body.unit ?? null, "יחידה"),
    nature_label: textOrNull(body.nature_label ?? null, "מהות"),
  };
}

function numberOrNull(value: unknown, what: string): number | null {
  if (value === null || value === undefined) return null;
  return amount(value, what);
}

const DATE_KINDS: readonly string[] = ["opened", "created", "planned_start", "completed"];

export function validateStatusRecords(value: unknown): StatusRecordsResponse {
  const body = record(value, "תגובת הרשומות");
  const total = count(body.total, "סך הרשומות");
  const offset = count(body.offset, "היסט העמוד");
  const limit = count(body.limit, "גודל העמוד");
  const records = list(body.records, "הרשומות").map(statusRecord);
  if (records.length > limit) fail("בעמוד יש יותר רשומות מגודל העמוד");
  if (offset + records.length > total) fail("הרשומות בעמוד חורגות מהסך");
  const kind = body.date_kind ?? "opened";
  if (typeof kind !== "string" || !DATE_KINDS.includes(kind)) fail("סוג התאריך שגוי");
  return {
    applied_range: appliedRange(body.applied_range),
    impacts: impacts(body.impacts),
    requester: textOrNull(body.requester ?? null, "סוג הפונה"),
    status_key: text(body.status_key, "מפתח הסטטוס"),
    status_label: text(body.status_label, "שם הסטטוס"),
    total,
    offset,
    limit,
    date_kind: kind as RecordsDateKind,
    records,
    status: textOrNull(body.status ?? null, "מצב הנתונים"),
    reason: textOrNull(body.reason ?? null, "סיבת אי-זמינות"),
  };
}

const FALSE_URGENT_STATES: readonly string[] = ["available", "partial", "unavailable"];

function falseUrgentTeam(value: unknown): FalseUrgentTeam {
  const body = record(value, "צוות");
  return { ...team(body), count: count(body.count, "ספירת צוות") };
}

export function validateFalseUrgent(value: unknown): FalseUrgentResponse {
  const body = record(value, "תגובת False Urgent");
  const state = body.status;
  if (typeof state !== "string" || !FALSE_URGENT_STATES.includes(state)) fail("מצב הכרטיס שגוי");
  const teams = list(body.teams, "הצוותים").map(falseUrgentTeam);
  const total = count(body.total, "סך הטיקטים");
  if (teams.reduce((sum, item) => sum + item.count, 0) !== total) {
    fail("סך הטיקטים אינו שווה לסכום הצוותים");
  }
  const population = count(body.population_count, "גודל האוכלוסייה");
  const checked = count(body.checked_count, "טיקטים שנבדקו");
  if (checked > population) fail("יותר טיקטים נבדקו מאשר באוכלוסייה");
  return {
    applied_range: appliedRange(body.applied_range),
    impacts: impacts(body.impacts),
    status: state as FalseUrgentState,
    reason: textOrNull(body.reason ?? null, "סיבת אי-זמינות"),
    sla_name: text(body.sla_name, "שם ה-SLA"),
    sla_sys_id: textOrNull(body.sla_sys_id ?? null, "מזהה ה-SLA"),
    definition_count: count(body.definition_count, "מספר הגדרות ה-SLA"),
    similar_definitions: list(body.similar_definitions ?? [], "הגדרות דומות").map((item) => {
      const similar = record(item, "הגדרה דומה");
      return {
        sys_id: text(similar.sys_id, "מזהה הגדרה"),
        name: textOrNull(similar.name ?? null, "שם הגדרה"),
      };
    }),
    teams,
    total,
    population_count: population,
    checked_count: checked,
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

const KINDS: readonly string[] = ["incident", "request", "problem"];

export function validateRecordDetail(value: unknown): RecordDetail {
  const body = record(value, "הרשומה");
  const kind = body.kind;
  if (typeof kind !== "string" || !KINDS.includes(kind)) fail("סוג הרשומה שגוי");
  const minutes = body.first_response_minutes ?? null;
  if (
    minutes !== null &&
    !(typeof minutes === "number" && Number.isFinite(minutes) && minutes >= 0)
  ) {
    fail("זמן התגובה הראשונה שגוי");
  }
  const urgent = body.urgent ?? null;
  if (urgent !== null && typeof urgent !== "boolean") fail("סימון הדחיפות שגוי");
  const optional = (key: string) => textOrNull(body[key] ?? null, key);
  return {
    ...team(body),
    kind: kind as RecordDetail["kind"],
    sys_id: text(body.sys_id, "מזהה רשומה"),
    number: textOrNull(body.number, "מספר רשומה"),
    short_description: textOrNull(body.short_description, "כותרת"),
    description: optional("description"),
    status_key: optional("status_key"),
    status_label: optional("status_label"),
    status_value: optional("status_value"),
    impact: optional("impact"),
    impact_label: optional("impact_label"),
    urgent: urgent as boolean | null,
    service: optional("service"),
    project: optional("project"),
    project_id: optional("project_id"),
    opened_at: optional("opened_at"),
    resolved_at: optional("resolved_at"),
    closed_at: optional("closed_at"),
    first_response_at: optional("first_response_at"),
    first_response_minutes: minutes as number | null,
    first_response_state: slaState(body.first_response_state),
    nature_label: optional("nature_label"),
    resources: list(body.resources ?? [], "המשאבים").map((item) => {
      const resource = record(item, "משאב");
      const key = resource.key;
      const unit = resource.unit;
      if (typeof key !== "string" || !RESOURCES.includes(key)) fail("משאב שגוי");
      if (typeof unit !== "string" || !UNITS.includes(unit)) fail("יחידת מידה שגויה");
      const amountValue = resource.value ?? null;
      return {
        key: key as ResourceKey,
        unit: unit as ResourceUnit,
        value: amountValue === null ? null : amount(amountValue, "כמות משאב"),
      };
    }),
    created_at: optional("created_at"),
    updated_at: optional("updated_at"),
  };
}
