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

/**
 * An activity the coordination meeting has approved, and for which plan.
 *
 * The meeting's own record, kept in CloudVision - ServiceNow has no such field
 * and is never written. `plan_changed` is the server's judgement that the
 * activity's planned window is no longer the one that was approved: the page
 * shows it, and never works it out from the two windows.
 */
export interface Approval {
  approved_at: string;
  /** The planned window the approval was given for. */
  planned_start: string | null;
  planned_end: string | null;
  plan_changed: boolean;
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
  /** Set when the coordination meeting has approved it. */
  approval: Approval | null;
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
  /** The ServiceNow technical name: `assignment_group`, `u_state`. */
  name: string;
  /** The instance's own label for it. */
  label: string;
  kind: string;
  value: string | null;
  display: string | null;
}

export type FormState = "loaded" | "not_configured" | "forbidden" | "not_found" | "error";

/**
 * The Change fields the record shows - the eleven the owner named, in the order the
 * Change form lays them out - read live from ServiceNow. A field the instance does
 * not have is absent from `fields`, not present and empty.
 */
export interface RecordForm {
  state: FormState;
  fields: FieldValue[];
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

export interface AttachmentFile {
  sys_id: string;
  file_name: string;
  content_type: string | null;
  size_bytes: number | null;
  created_at: string | null;
  created_by: string | null;
  /** A picture the page may show in place; anything else is only downloaded. */
  is_image: boolean;
}

/**
 * The files of one file column ("previous investigations"), or - with a null
 * `field` - the files added to the record itself. An empty group is a statement:
 * nothing was uploaded.
 */
export interface AttachmentGroup {
  field: string | null;
  label: string;
  files: AttachmentFile[];
}

export type AttachmentState = "loaded" | "not_configured" | "forbidden" | "error";

export interface RecordAttachments {
  state: AttachmentState;
  groups: AttachmentGroup[];
}

export type SectionState =
  "loaded" | "unavailable" | "unmapped" | "forbidden" | "not_configured" | "error";

export interface RelatedColumn {
  /** The ServiceNow technical name of the column. */
  name: string;
  label: string;
  kind: string;
}

export interface RelatedRow {
  sys_id: string;
  cells: FieldValue[];
}

export type SectionLayout = "full" | "narrow" | "wide";

/**
 * One related table of a record, with its first rows. `total` is how many rows the
 * activity has when the read saw them all; `has_more` says more exist than `rows`
 * holds (or may), and the rest are asked from the section's own endpoint.
 */
export interface RecordSection {
  key: string;
  table: string;
  label: string;
  technical_label: string;
  layout: SectionLayout;
  state: SectionState;
  reason: string | null;
  columns: RelatedColumn[];
  rows: RelatedRow[];
  total: number | null;
  has_more: boolean;
}

/** Everything the modal shows for an activity, in one answer. */
export interface ActivityRecord {
  summary: ActivitySummary;
  approval: Approval | null;
  form: RecordForm;
  attachments: RecordAttachments;
  sections: RecordSection[];
}

export interface RecordsResponse {
  records: ActivityRecord[];
  /** Requested identities the mirror does not know. */
  unknown: string[];
}

/** A page of one related section, from the section's own endpoint. */
export interface RelatedSection {
  key: string;
  table: string;
  state: SectionState;
  reason: string | null;
  parent_field: string | null;
  relationship_source: string | null;
  columns: RelatedColumn[];
  rows: RelatedRow[];
  total: number | null;
  offset: number;
  limit: number;
}
