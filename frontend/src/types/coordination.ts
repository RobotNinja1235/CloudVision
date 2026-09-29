/**
 * The activity coordination API contract (Phase 18).
 *
 * Every instant is an ISO 8601 string with an offset; the page formats it in
 * the application zone. Nothing here is a ServiceNow credential, table name the
 * browser may choose, or query it may send.
 */

export interface CoordinationWindow {
  start_date: string;
  end_date_exclusive: string;
  timezone: string;
  start: string;
  end: string;
}

export interface CoordinationActivity {
  sys_id: string;
  number: string | null;
  title: string | null;
  team: string | null;
  service: string | null;
  planned_start: string;
  planned_end: string;
  u_state: number | null;
  state_label: string | null;
  u_type: number | null;
  type_label: string | null;
  change_type: string | null;
  updated_at: string | null;
}

export interface ScheduleIssue {
  sys_id: string;
  number: string | null;
  title: string | null;
  team: string | null;
  problem: "missing" | "invalid";
  planned_start: string | null;
  planned_end: string | null;
}

export interface ActivitiesResponse {
  window: CoordinationWindow;
  items: CoordinationActivity[];
  total: number;
  coverage: "complete" | "partial";
  excluded_states: number[];
  schedule_issues: ScheduleIssue[];
  schedule_issue_count: number;
  as_of: string | null;
}

export interface FieldValue {
  name: string;
  label: string;
  kind: string;
  value: string | null;
  display: string | null;
}

export type FormState = "loaded" | "not_configured" | "forbidden" | "not_found" | "error";

export interface LiveForm {
  state: FormState;
  sections: { caption: string; fields: FieldValue[] }[];
  narrative: FieldValue[];
  risk: FieldValue | null;
  impact: FieldValue | null;
  assigned_to: FieldValue | null;
  actual_start: FieldValue | null;
  actual_end: FieldValue | null;
  excluded: { name: string; reason: string }[];
  schedule_changed: boolean;
  fetched_at: string | null;
}

export interface ActivitySummary {
  sys_id: string;
  number: string | null;
  title: string | null;
  team: string | null;
  service: string | null;
  planned_start: string | null;
  planned_end: string | null;
  u_state: number | null;
  state_label: string | null;
  u_type: number | null;
  type_label: string | null;
  planned_duration_seconds: number | null;
  actual_start: string | null;
  actual_end: string | null;
  change_type: string | null;
}

export interface SectionDescriptor {
  key: string;
  table: string;
  label: string;
  technical_label: string;
  layout: "full" | "narrow" | "wide";
}

export interface ActivityDetail {
  summary: ActivitySummary;
  form: LiveForm;
  related_sections: SectionDescriptor[];
}

export type SectionState =
  "loaded" | "unavailable" | "unmapped" | "forbidden" | "not_configured" | "error";

export interface RelatedSection {
  key: string;
  table: string;
  state: SectionState;
  reason: string | null;
  parent_field: string | null;
  relationship_source: string | null;
  columns: { name: string; label: string; kind: string }[];
  rows: { sys_id: string; cells: FieldValue[] }[];
  total: number | null;
  offset: number;
  limit: number;
}
