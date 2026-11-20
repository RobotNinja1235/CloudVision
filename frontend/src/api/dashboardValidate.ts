import type { AppliedRange, MappingStatus } from "@/types/analytics";
import type {
  BoardResponse,
  ClusterOption,
  ClustersResponse,
  ContactSource,
  ContactState,
  DetailContact,
  DetailField,
  DetailValue,
  DetailVariable,
  DurationRecord,
  DurationResponse,
  FalseUrgentResponse,
  FirstResponseHistory,
  FalseUrgentState,
  FalseUrgentTeam,
  FirstResponseBasis,
  NatureResponse,
  NatureTeam,
  NatureValue,
  ProjectTotal,
  RecordDetail,
  ResourceKey,
  ResourceRequest,
  ResourceResponse,
  ResourceUnit,
  SimilarProblem,
  SimilarProblems,
  SlaState,
  StageCount,
  StageKey,
  RecordsDateKind,
  RecordsPage,
  SearchArity,
  SearchField,
  SearchFieldKind,
  SearchFieldsResponse,
  SearchRecordsResponse,
  StatusRecord,
  StatusRecordsResponse,
  TeamDuration,
  TeamRef,
  VariablesCoverage,
  VariablesCoverageState,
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
    cluster: textOrNull(body.cluster ?? null, "קלאסטר"),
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
    basis: firstResponseBasis(body.basis ?? null, population),
  };
}

function firstResponseBasis(value: unknown, population: number): FirstResponseBasis | null {
  if (value === null) return null;
  const body = record(value, "בסיס המדידה");
  const basis: FirstResponseBasis = {
    instance_recorded: count(body.instance_recorded, "טיקטים לפי המקור"),
    sla_recorded: count(body.sla_recorded ?? 0, "טיקטים לפי ה-SLA"),
    journal_urgent: count(body.journal_urgent, "טיקטי Urgent לפי היומן"),
    awaiting_urgent: count(body.awaiting_urgent, "טיקטי Urgent שממתינים"),
    not_measured: count(body.not_measured, "טיקטים ללא מדידה"),
    negative_interval: count(body.negative_interval ?? 0, "תגובות לפני הפתיחה"),
    unverified_journal: count(body.unverified_journal ?? 0, "תוצאות יומן שלא אומתו"),
    journal_cohort: textOrNull(body.journal_cohort ?? null, "אוכלוסיית היומן"),
    rule_version: textOrNull(body.rule_version ?? null, "גרסת הכלל"),
  };
  const placed =
    basis.instance_recorded +
    basis.sla_recorded +
    basis.journal_urgent +
    basis.awaiting_urgent +
    basis.not_measured +
    basis.negative_interval;
  // Every ticket of the population is in exactly one place; a basis that does not add up would
  // draw a confident, wrong account of where the figure comes from. (`unverified_journal` is a
  // part of `not_measured`, said apart, so it is not placed a second time.)
  if (placed !== population) fail("בסיס המדידה אינו שווה לגודל האוכלוסייה");
  if (basis.unverified_journal > basis.not_measured) fail("תוצאות יומן שלא אומתו מעל לא נמדדו");
  return basis;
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
    cluster: textOrNull(body.cluster ?? null, "קלאסטר"),
    service: textOrNull(body.service ?? null, "שירות") ?? undefined,
    impact: textOrNull(body.impact ?? null, "Impact"),
    impact_label: textOrNull(body.impact_label ?? null, "תווית Impact"),
    quantity: amount(body.quantity, "כמות"),
    opened_at: textOrNull(body.opened_at ?? null, "מועד פתיחה"),
    status_key: key as StageKey | null,
    status_label: textOrNull(body.status_label, "שם סטטוס"),
    status_value: textOrNull(body.status_value, "ערך סטטוס"),
  };
}

function clusterOption(value: unknown): ClusterOption {
  const body = record(value, "קלאסטר");
  return {
    value: text(body.value, "שם קלאסטר"),
    label: text(body.label, "תווית קלאסטר"),
    count: count(body.count, "מספר הבקשות בקלאסטר"),
  };
}

/** The clusters the Requests page can be narrowed to, by name. */
export function validateClusters(value: unknown): ClustersResponse {
  const body = record(value, "תגובת הקלאסטרים");
  return { clusters: list(body.clusters, "הקלאסטרים").map(clusterOption) };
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
    cluster: textOrNull(body.cluster ?? null, "קלאסטר"),
    resource: resource as ResourceKey,
    unit: unit as ResourceUnit,
    status_key: text(body.status_key ?? "closed", "שלב הבקשות"),
    projects: list(body.projects, "הפרויקטים").map(projectTotal),
    requests: list(body.requests, "הבקשות").map(resourceRequest),
    // Absent on an answer from before it existed: no total is said, which is not zero.
    total_quantity:
      body.total_quantity === undefined || body.total_quantity === null
        ? null
        : amount(body.total_quantity, "סך הכמות"),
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
    cluster: textOrNull(body.cluster ?? null, "קלאסטר"),
    duration_seconds: numberOrNull(body.duration_seconds, "משך"),
    quantity: numberOrNull(body.quantity, "כמות"),
    unit: textOrNull(body.unit ?? null, "יחידה"),
    nature_label: textOrNull(body.nature_label ?? null, "מהות"),
    // Only some lists carry a status or the planned dates; a list without them has no such column.
    state_key: textOrNull(body.state_key ?? null, "שלב הרשומה") ?? undefined,
    state_label: textOrNull(body.state_label ?? null, "מצב הרשומה") ?? undefined,
    state_value: stateValue(body.state_value),
    planned_start: textOrNull(body.planned_start ?? null, "התחלה מתוכננת") ?? undefined,
    planned_end: textOrNull(body.planned_end ?? null, "סיום מתוכנן") ?? undefined,
  };
}

/** An activity's stored ``u_state``: a whole number that may be negative (-5, -3, -2, -1 are states). */
function stateValue(value: unknown): number | undefined {
  if (value === null || value === undefined) return undefined;
  return typeof value === "number" && Number.isInteger(value) ? value : fail("מצב אינו מספר שלם");
}

function numberOrNull(value: unknown, what: string): number | null {
  if (value === null || value === undefined) return null;
  return amount(value, what);
}

const DATE_KINDS: readonly string[] = ["opened", "created", "planned_start", "completed"];

/** The part of a records response every list has: the rows, where they are, how many there are. */
function recordsPage(body: Record<string, unknown>): RecordsPage {
  const total = count(body.total, "סך הרשומות");
  const offset = count(body.offset, "היסט העמוד");
  const limit = count(body.limit, "גודל העמוד");
  const records = list(body.records, "הרשומות").map(statusRecord);
  if (records.length > limit) fail("בעמוד יש יותר רשומות מגודל העמוד");
  if (offset + records.length > total) fail("הרשומות בעמוד חורגות מהסך");
  const kind = body.date_kind ?? "opened";
  if (typeof kind !== "string" || !DATE_KINDS.includes(kind)) fail("סוג התאריך שגוי");
  return {
    total,
    offset,
    limit,
    date_kind: kind as RecordsDateKind,
    records,
    status: textOrNull(body.status ?? null, "מצב הנתונים"),
    reason: textOrNull(body.reason ?? null, "סיבת אי-זמינות"),
  };
}

export function validateStatusRecords(value: unknown): StatusRecordsResponse {
  const body = record(value, "תגובת הרשומות");
  return {
    ...recordsPage(body),
    applied_range: appliedRange(body.applied_range),
    impacts: impacts(body.impacts),
    requester: textOrNull(body.requester ?? null, "סוג הפונה"),
    cluster: textOrNull(body.cluster ?? null, "קלאסטר"),
    status_key: text(body.status_key, "מפתח הסטטוס"),
    status_label: text(body.status_label, "שם הסטטוס"),
  };
}

export function validateSearchRecords(value: unknown): SearchRecordsResponse {
  const body = record(value, "תגובת החיפוש");
  return { ...recordsPage(body), query: typeof body.query === "string" ? body.query : "" };
}

const FIELD_KINDS: readonly string[] = ["text", "choice", "date"];
const ARITIES: readonly string[] = ["none", "one", "two", "many"];

function searchField(value: unknown): SearchField {
  const body = record(value, "שדה בחיפוש");
  const kind = text(body.kind, "סוג השדה");
  if (!FIELD_KINDS.includes(kind)) fail("סוג השדה אינו מוכר");
  const operators = list(body.operators, "התנאים של השדה").map((item) => {
    const operator = record(item, "תנאי");
    const arity = text(operator.arity, "מספר הערכים");
    if (!ARITIES.includes(arity)) fail("מספר הערכים בתנאי אינו מוכר");
    return {
      key: text(operator.key, "מפתח התנאי"),
      label: text(operator.label, "שם התנאי"),
      arity: arity as SearchArity,
    };
  });
  if (operators.length === 0) fail("לשדה אין תנאים");
  const options =
    body.options === null || body.options === undefined
      ? null
      : list(body.options, "הערכים של השדה").map((item) => {
          const option = record(item, "ערך");
          return { value: text(option.value, "ערך"), label: text(option.label, "שם הערך") };
        });
  return {
    key: text(body.key, "מפתח השדה"),
    label: text(body.label, "שם השדה"),
    kind: kind as SearchFieldKind,
    operators,
    sortable: body.sortable === true,
    options,
  };
}

export function validateSearchFields(value: unknown): SearchFieldsResponse {
  const body = record(value, "תגובת השדות");
  return { fields: list(body.fields, "השדות").map(searchField) };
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
    // Absent on an older answer: nothing was counted apart then, which is zero, not unknown.
    environment_unknown_count: count(body.environment_unknown_count ?? 0, "סביבה לא ידועה"),
    // Absent on an older answer: nothing was counted from the unknown, which is the company's rule.
    unknown_counted: body.unknown_counted === true,
    production_excluded_count: count(body.production_excluded_count ?? 0, "טיקטים בפרודקשן"),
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

const VALUE_KINDS: readonly string[] = [
  "text",
  "number",
  "boolean",
  "choice",
  "list",
  "datetime",
  "date",
  "reference",
];

function detailValue(value: unknown): DetailValue {
  const body = record(value, "ערך");
  const kind = body.kind;
  if (typeof kind !== "string" || !VALUE_KINDS.includes(kind)) fail("סוג ערך שגוי");
  return {
    kind: kind as DetailValue["kind"],
    text: textOrNull(body.text ?? null, "ערך"),
    items: list(body.items ?? [], "פריטי הרשימה").map((item) => text(item, "פריט")),
  };
}

function detailField(value: unknown): DetailField {
  const body = record(value, "שדה");
  const order = body.order;
  if (typeof order !== "number" || !Number.isFinite(order)) fail("סדר שדה שגוי");
  return {
    key: text(body.key, "מפתח שדה"),
    label: text(body.label, "שם שדה"),
    group: text(body.group, "קבוצת שדה"),
    group_label: text(body.group_label, "שם קבוצה"),
    order: order as number,
    evidence: text(body.evidence ?? "UNKNOWN", "רמת ראיה"),
    source: textOrNull(body.source ?? null, "שם השדה במקור"),
    value: detailValue(body.value),
  };
}

function detailNames(value: unknown): Record<string, string> {
  // Absent on an older answer: then no technical name is shown for the dialog's own fields.
  if (value === undefined || value === null) return {};
  const body = record(value, "שמות השדות");
  return Object.fromEntries(
    Object.entries(body).map(([key, name]) => [key, text(name, "שם שדה במקור")]),
  );
}

function detailVariable(value: unknown): DetailVariable {
  const body = record(value, "משתנה");
  const order = body.order ?? null;
  if (order !== null && !(typeof order === "number" && Number.isFinite(order))) {
    fail("סדר משתנה שגוי");
  }
  return {
    name: text(body.name, "שם משתנה"),
    label: text(body.label, "תווית משתנה"),
    order: order as number | null,
    value: detailValue(body.value),
  };
}

const HISTORY_STATES: readonly string[] = [
  "known_first_response",
  "no_response_with_complete_coverage",
  "earliest_observed_only",
  "unknown_history",
];

function firstResponseHistory(value: unknown): FirstResponseHistory | null {
  if (value === undefined || value === null) return null;
  if (typeof value !== "string" || !HISTORY_STATES.includes(value))
    fail("מצב היסטוריית התגובה שגוי");
  return value as FirstResponseHistory;
}

const CONTACT_STATES: readonly string[] = [
  "resolved",
  "phone_unavailable",
  "pending",
  "not_found",
  "no_contact",
];
const CONTACT_SOURCES: readonly string[] = ["user", "snapshot"];

function contactSource(value: unknown): ContactSource | null {
  if (value === undefined || value === null) return null;
  if (typeof value !== "string" || !CONTACT_SOURCES.includes(value)) fail("מקור איש קשר שגוי");
  return value as ContactSource;
}

function detailContact(value: unknown): DetailContact {
  const body = record(value, "איש קשר");
  const state = body.state;
  if (typeof state !== "string" || !CONTACT_STATES.includes(state)) fail("מצב איש קשר שגוי");
  return {
    role: text(body.role, "תפקיד איש קשר"),
    state: state as ContactState,
    name: textOrNull(body.name ?? null, "שם איש קשר"),
    phone: textOrNull(body.phone ?? null, "טלפון איש קשר"),
    name_source: contactSource(body.name_source),
    phone_source: contactSource(body.phone_source),
    as_of: textOrNull(body.as_of ?? null, "מועד אימות איש קשר"),
  };
}

const COVERAGE_STATES: readonly string[] = [
  "covered",
  "off",
  "no_baseline",
  "before_baseline",
  "not_read_yet",
  "blocked",
];

/** Absent on an answer from before it existed: nothing is said, which is not "covered". */
function variablesCoverage(value: unknown): VariablesCoverage | null {
  if (value === undefined || value === null) return null;
  const body = record(value, "כיסוי משתני הבקשה");
  const state = body.state;
  if (typeof state !== "string" || !COVERAGE_STATES.includes(state)) {
    fail("מצב כיסוי משתני הבקשה שגוי");
  }
  return {
    state: state as VariablesCoverageState,
    baseline: textOrNull(body.baseline ?? null, "תחילת הכיסוי"),
    read_through: textOrNull(body.read_through ?? null, "סוף הכיסוי"),
    blockage: textOrNull(body.blockage ?? null, "סיבת החסימה"),
  };
}

const SIMILAR_STATES: readonly string[] = ["found", "none", "unknown"];
const SIMILAR_REASONS: readonly string[] = ["no_service", "no_nature", "no_start"];

function similarProblem(value: unknown): SimilarProblem {
  const body = record(value, "תקלה דומה");
  return {
    ...team(body),
    sys_id: text(body.sys_id, "מזהה תקלה דומה"),
    number: textOrNull(body.number ?? null, "מספר תקלה דומה"),
    short_description: textOrNull(body.short_description ?? null, "שם תקלה דומה"),
    started_at: textOrNull(body.started_at ?? null, "מועד תחילת תקלה דומה"),
    status_key: textOrNull(body.status_key ?? null, "שלב תקלה דומה"),
    status_label: textOrNull(body.status_label ?? null, "סטטוס תקלה דומה"),
  };
}

/** Absent for a ticket, a request and an answer from before it existed: nothing is said. */
function similarProblems(value: unknown): SimilarProblems | null {
  if (value === undefined || value === null) return null;
  const body = record(value, "תקלות דומות");
  const state = body.state;
  if (typeof state !== "string" || !SIMILAR_STATES.includes(state)) fail("מצב התקלות הדומות שגוי");
  const reason = body.reason ?? null;
  if (reason !== null && (typeof reason !== "string" || !SIMILAR_REASONS.includes(reason))) {
    fail("סיבת אי-הבדיקה של תקלות דומות שגויה");
  }
  return {
    state: state as SimilarProblems["state"],
    reason: reason as SimilarProblems["reason"],
    window_start: textOrNull(body.window_start ?? null, "תחילת חלון התקלות הדומות"),
    window_end: textOrNull(body.window_end ?? null, "סוף חלון התקלות הדומות"),
    total: count(body.total ?? 0, "מספר התקלות הדומות"),
    items: list(body.items ?? [], "התקלות הדומות").map(similarProblem),
  };
}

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
    cluster: optional("cluster"),
    opened_at: optional("opened_at"),
    resolved_at: optional("resolved_at"),
    closed_at: optional("closed_at"),
    first_response_at: optional("first_response_at"),
    first_response_minutes: minutes as number | null,
    first_response_state: slaState(body.first_response_state),
    first_response_history: firstResponseHistory(body.first_response_history),
    nature_label: optional("nature_label"),
    similar: similarProblems(body.similar),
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
    // Absent on an older answer: then there is nothing registry-driven to show, which is not
    // an error and not an empty box.
    fields: list(body.fields ?? [], "שדות הרשומה").map(detailField),
    team_names: list(body.team_names ?? [], "הצוותים").map((name) => text(name, "שם צוות")),
    names: detailNames(body.names),
    contacts: list(body.contacts ?? [], "אנשי הקשר").map(detailContact),
    variables: list(body.variables ?? [], "משתני הבקשה").map(detailVariable),
    variables_coverage: variablesCoverage(body.variables_coverage),
    unbound: list(body.unbound ?? [], "שדות שלא נקשרו").map((item) => {
      const field = record(item, "שדה שלא נקשר");
      return {
        key: text(field.key, "מפתח שדה"),
        label: text(field.label, "שם שדה"),
        binding: text(field.binding ?? "", "קישור"),
      };
    }),
    created_at: optional("created_at"),
    updated_at: optional("updated_at"),
  };
}
