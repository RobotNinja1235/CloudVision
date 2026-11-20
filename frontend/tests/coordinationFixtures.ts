/**
 * Record payloads for the coordination tests - what `GET /activity-coordination/
 * activities/{id}` and `GET /activity-coordination/records` answer.
 *
 * Built once so every test describes a record in the same words: the ten form
 * fields with the labels the instance gives them, a file column, and the six
 * related tables each in a state of its own.
 */

export const SYS = (n: number) => n.toString(16).padStart(32, "0");

type Json = Record<string, unknown>;

/** A copy of `value` without one key: what a server that does not send it sends. */
export function without(value: Json, key: string): Json {
  return Object.fromEntries(Object.entries(value).filter(([name]) => name !== key));
}

export function fieldValue(
  name: string,
  label: string,
  kind: string,
  value: string | null,
  display: string | null = value,
): Json {
  return { name, label, kind, value, display };
}

/**
 * The fields the record shows, in form order, as the read returns them: the ten the owner first
 * named, then the three added on 2026-11-04 - the unique impact and the affected sites (lists, each
 * member after a comma and a space; a site never says "Region") and the area (`u_merhav`), whose
 * default here is the quiet one.
 */
export function formFields(overrides: Record<string, Json> = {}): Json[] {
  const base: Json[] = [
    fieldValue("number", "Number", "text", "CHG0030061"),
    fieldValue("assignment_group", "Assignment group", "reference", "g1", "Cloud Platform"),
    fieldValue("business_service", "Service", "reference", "s1", "Cloud Migration"),
    fieldValue("short_description", "Short description", "text", "Cloud Migration - Phase 2"),
    fieldValue("description", "Description", "text", "Move the workloads"),
    fieldValue("u_state", "סטטוס פעילות", "choice", "-3", "ממתין לביצוע"),
    fieldValue("u_type", "סוג פעילות", "choice", "0", "תיאום פעילות יחידתי"),
    fieldValue(
      "start_date",
      "Planned start date",
      "datetime",
      "2026-09-10T06:00:00Z",
      "10/09/2026 09:00:00",
    ),
    fieldValue("u_duration", "משך מתוכנן", "duration", "21600", "6 Hours"),
    fieldValue(
      "end_date",
      "Planned end date",
      "datetime",
      "2026-09-10T12:00:00Z",
      "10/09/2026 15:00:00",
    ),
    fieldValue(
      "u_operational_impact_selectbox",
      "השפעה ייחודית",
      "text",
      "9,12",
      "השבתה מלאה, סיכון להשפעה",
    ),
    fieldValue("u_affected_sites", "אתרים מושפעים", "text", `${SYS(41)},${SYS(42)}`, "Eyal, Dafna"),
    fieldValue("u_merhav", "מרחב", "text", "1", "נוק האוט הממשלתי"),
  ];
  return base.map((entry) => overrides[entry.name as string] ?? entry);
}

export function summary(sysId: string, title: string, extra: Json = {}): Json {
  return {
    sys_id: sysId,
    number: "CHG0030061",
    title,
    team: "Cloud Platform",
    service: "Cloud Migration",
    planned_start: "2026-09-10T06:00:00+00:00",
    planned_end: "2026-09-10T12:00:00+00:00",
    u_state: -3,
    state_label: "ממתין לביצוע",
    u_type: 0,
    type_label: "תיאום פעילות יחידתי",
    planned_duration_seconds: 21600,
    actual_start: null,
    actual_end: null,
    change_type: null,
    state_since: null,
    ...extra,
  };
}

export const SECTION_DEFS = [
  ["participants", "u_list_activity_promotions", "full"],
  ["preparations", "u_preliminary_actions_preparations", "full"],
  ["execution", "u_perform_change", "full"],
  ["rollback", "u_roll_back", "full"],
  ["rollback_total", "u_total_roll_back", "attached"],
  ["risk", "u_risk_management", "full"],
] as const;

const COLUMNS = [
  { name: "u_order", label: "Order", kind: "number" },
  { name: "u_subject", label: "Subject", kind: "text" },
];

export function row(sysId: string, order: number, subject: string): Json {
  return {
    sys_id: sysId,
    cells: [
      fieldValue("u_order", "Order", "number", String(order)),
      fieldValue("u_subject", "Subject", "text", subject),
    ],
  };
}

export function section(key: string, state: string, rows: Json[] = [], extra: Json = {}): Json {
  const definition = SECTION_DEFS.find(([candidate]) => candidate === key);
  return {
    key,
    table: definition?.[1] ?? `u_${key}`,
    label: `section ${key}`,
    technical_label: key,
    layout: definition?.[2] ?? "full",
    state,
    reason: state === "unavailable" ? "table_not_found" : null,
    columns: state === "loaded" ? COLUMNS : [],
    rows,
    total: state === "loaded" ? rows.length : null,
    has_more: false,
    ...extra,
  };
}

/** The six sections, each in a different truthful state. */
export function sections(overrides: Record<string, Json> = {}): Json[] {
  const base: Record<string, Json> = {
    participants: section("participants", "unavailable"),
    preparations: section("preparations", "error", [], { reason: "rows_read_failed" }),
    execution: section("execution", "loaded", [row("r1", 1, "Deploy")]),
    rollback: section("rollback", "loaded"),
    rollback_total: section("rollback_total", "unavailable"),
    risk: section("risk", "forbidden", [], { reason: "rows_forbidden" }),
  };
  return SECTION_DEFS.map(([key]) => overrides[key] ?? (base[key] as Json));
}

/** The token the server gives a stored file's version: ``<epoch>-<digest prefix>``. */
export const FILE_VERSION = "1790000000-abcdef012345";

/** A file the server holds in full, current: what a record's file is unless a test says. */
export function file(sysId: string, name: string, extra: Json = {}): Json {
  return {
    sys_id: sysId,
    file_name: name,
    content_type: "text/plain",
    size_bytes: 1536,
    created_at: "2026-09-02T08:15:00+00:00",
    created_by: "harel",
    is_image: false,
    content_state: "available",
    update_state: null,
    version: FILE_VERSION,
    source_updated_at: "2026-09-02T08:15:00+00:00",
    stored_updated_at: "2026-09-02T08:15:00+00:00",
    stored_published_at: "2026-09-02T08:25:00+00:00",
    ...extra,
  };
}

export function recordPayload(sysId: string, title: string, overrides: Json = {}): Json {
  return {
    summary: summary(sysId, title),
    approval: null,
    nature: {
      value: "שדרוג",
      source: "ai",
      confidence: 0.92,
      classified_at: "2026-09-02T08:00:00+00:00",
      model: "qwen",
    },
    similar: {
      state: "none",
      reason: null,
      window_start: "2026-07-10T06:00:00+00:00",
      window_end: "2026-09-10T06:00:00+00:00",
      total: 0,
      items: [],
    },
    form: {
      state: "loaded",
      fields: formFields(),
      schedule_changed: false,
      fetched_at: "2026-09-03T08:59:00+00:00",
    },
    attachments: { state: "loaded", groups: [] },
    sections: sections(),
    ...overrides,
  };
}
