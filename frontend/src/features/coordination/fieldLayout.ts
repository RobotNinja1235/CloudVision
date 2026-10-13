import type { ActivitySummary, FieldValue } from "@/types/coordination";

/**
 * The record's form fields: which are read and what stands in for them.
 *
 * The *list* is the product's - the ten Change fields the owner named, read live by
 * the server - and the *labels* are the instance's own. This module only knows what
 * to call them when ServiceNow cannot be asked, and what the mirror can give instead.
 */

/** The badge colour of an activity's state, by the `u_state` value. */
export const STATE_TONE: Record<number, string> = {
  [-5]: "open",
  [-2]: "waiting",
  [-3]: "scheduled",
  [-1]: "active",
  3: "done",
  4: "cancelled",
};

export function stateTone(state: number | null): string {
  return state === null ? "unknown" : (STATE_TONE[state] ?? "unknown");
}

/**
 * What the instance calls the ten fields, for the record to say when it has to show
 * the mirror's copy because the live form could not be read. They are the labels the
 * form carries, in English for the standard fields and in Hebrew for the company's own.
 */
export const FIELD_LABELS: Record<string, string> = {
  number: "Number",
  assignment_group: "Assignment group",
  business_service: "Service",
  short_description: "Short description",
  description: "Description",
  u_state: "סטטוס פעילות",
  u_type: "סוג פעילות",
  start_date: "Planned start date",
  u_duration: "משך מתוכנן",
  end_date: "Planned end date",
};

/** The fields by their ServiceNow name, for a layout that places each by what it is. */
export function fieldMap(fields: readonly FieldValue[]): Map<string, FieldValue> {
  return new Map(fields.map((field) => [field.name, field]));
}

/**
 * The fields the mirror holds, in the shape the live ones come in.
 *
 * What the record shows when ServiceNow cannot be asked: the board's own copy of the
 * nine fields it keeps. The description is not in the mirror and is not invented -
 * it is simply not shown.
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
