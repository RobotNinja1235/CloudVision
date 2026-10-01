import type { ActivitySummary, FieldValue } from "@/types/coordination";

/**
 * The record's form fields: which are read and how they are laid out.
 *
 * The *list* is the product's - the eleven Change fields the owner named, read
 * live by the server - and the *labels* are the instance's own. This module only
 * decides how the fields already read are arranged, and what stands in for them
 * when ServiceNow cannot be read.
 */

/** The badge colour of an activity's state, by the `u_state` value. */
export const STATE_TONE: Record<number, string> = {
  [-5]: "open",
  [-2]: "waiting",
  [-3]: "waiting",
  [-1]: "active",
  3: "done",
  4: "cancelled",
};

export function stateTone(state: number | null): string {
  return state === null ? "unknown" : (STATE_TONE[state] ?? "unknown");
}

/**
 * What the instance calls the eleven fields, for the record to say when it has to
 * show the mirror's copy because the live form could not be read. They are the
 * labels the form carries, in English for the standard fields and in Hebrew for the
 * company's own.
 */
export const FIELD_LABELS: Record<string, string> = {
  number: "Number",
  assignment_group: "Assignment group",
  business_service: "Service",
  cmdb_ci: "Configuration item",
  short_description: "Short description",
  description: "Description",
  u_state: "סטטוס פעילות",
  u_type: "סוג פעילות",
  start_date: "Planned start date",
  u_duration: "משך מתוכנן",
  end_date: "Planned end date",
};

/** Fields that are text to read, not a fact to scan: each takes the record's width. */
const TEXT_FIELDS: ReadonlySet<string> = new Set(["short_description", "description"]);

/** The facts in a grid, in form order, and the long texts below it, in form order. */
export function splitFields(fields: readonly FieldValue[]): {
  facts: FieldValue[];
  texts: FieldValue[];
} {
  return {
    facts: fields.filter((field) => !TEXT_FIELDS.has(field.name)),
    texts: fields.filter((field) => TEXT_FIELDS.has(field.name)),
  };
}

/**
 * The fields the mirror holds, in the shape the live ones come in.
 *
 * What the record shows when ServiceNow cannot be asked: the board's own copy of
 * the nine fields it keeps. The configuration item and the description are not in
 * the mirror and are not invented - they are simply not shown.
 */
export function fieldsFromSummary(summary: ActivitySummary): FieldValue[] {
  const field = (
    name: string,
    kind: string,
    value: string | null,
    display: string | null = value,
  ): FieldValue => ({ name, label: FIELD_LABELS[name] ?? name, kind, value, display });
  const text = (value: number | null) => (value === null ? null : String(value));
  return [
    field("number", "text", summary.number),
    field("assignment_group", "reference", summary.team),
    field("business_service", "reference", summary.service),
    field("short_description", "text", summary.title),
    field("u_state", "choice", text(summary.u_state), summary.state_label),
    field("u_type", "choice", text(summary.u_type), summary.type_label),
    field("start_date", "datetime", summary.planned_start),
    field("u_duration", "duration", text(summary.planned_duration_seconds)),
    field("end_date", "datetime", summary.planned_end),
  ];
}
