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
 * An activity the coordination meeting has approved.
 *
 * The meeting's own record, kept in CloudVision - ServiceNow has no such field
 * and is never written. An approval stays an approval: rescheduling the activity
 * afterwards does not change it, only a withdrawal does.
 */
export interface Approval {
  approved_at: string;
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
 * The Change fields the record shows - the ten the owner named, in the order the
 * Change form lays them out, then the three added on 2026-11-04 (`u_operational_impact_selectbox`
 * and `u_affected_sites`, lists whose `display` already joins the members with a comma and a
 * space, and the area `u_merhav`) - read from CloudVision's copy of ServiceNow. A field the
 * instance does not have is absent from `fields`, not present and empty.
 */
export interface RecordForm {
  state: FormState;
  fields: FieldValue[];
  schedule_changed: boolean;
  fetched_at: string | null;
}

/** Where a search hit matched: the field or section, and the words around the match. */
export interface SearchMatch {
  field: string;
  label: string;
  snippet: string;
}

export interface SearchHit {
  sys_id: string;
  number: string | null;
  title: string | null;
  team: string | null;
  planned_start: string | null;
  planned_end: string | null;
  state_label: string | null;
  type_label: string | null;
  matches: SearchMatch[];
}

export interface SearchResponse {
  query: string;
  terms: string[];
  /** How many activities matched, whatever the answer carries. */
  total: number;
  items: SearchHit[];
  truncated: boolean;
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
  /** What a finished activity overran by; null where the instance holds no value. */
  actual_duration_seconds: number | null;
  delay_seconds: number | null;
  percents_exceeded: number | null;
  /**
   * When the activity entered the status it has now, as CloudVision observed it; null when that
   * moment was never seen. The record words "approved N days ago" and "closed N days ago" from it.
   */
  state_since: string | null;
}

/**
 * What CloudVision holds of a file - in PostgreSQL, never fetched from ServiceNow when
 * somebody opens it:
 *
 * - `available` - the stored bytes are of the file's current version;
 * - `outdated` - the stored bytes are of an *earlier* version; a newer one is known and
 *   its bytes are not stored yet (`update_state` says why);
 * - `pending` - nothing stored yet; the first fetch is waiting for a synchronisation;
 * - `failed` - nothing stored, and the last attempt failed (it is retried by itself);
 * - `too_large` - above the supported limit: never stored, and not downloadable here.
 */
export type FileContentState = "available" | "outdated" | "pending" | "failed" | "too_large";

/** For an `outdated` file: what became of the newer version. */
export type FileUpdateState = "pending" | "failed" | "too_large";

export interface AttachmentFile {
  sys_id: string;
  file_name: string;
  content_type: string | null;
  size_bytes: number | null;
  created_at: string | null;
  created_by: string | null;
  /** A picture the page may show in place; anything else is only downloaded. */
  is_image: boolean;
  content_state: FileContentState;
  update_state: FileUpdateState | null;
  /**
   * An opaque token of the stored bytes' version. The file's address carries it, so a
   * replaced file has a new address and a browser never keeps showing the old one.
   * Null when nothing is stored.
   */
  version: string | null;
  /** The newest version the source reported (`sys_updated_on`). */
  source_updated_at: string | null;
  /** The source version the stored bytes belong to. */
  stored_updated_at: string | null;
  /** When the stored bytes were put in PostgreSQL - the copy's own moment. */
  stored_published_at: string | null;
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

/**
 * `not_synced` - the record is read from CloudVision's own copy and this activity's
 * related data has not been published there yet. Not "empty": nothing is known.
 */
export type AttachmentState = "loaded" | "not_configured" | "forbidden" | "error" | "not_synced";

export interface RecordAttachments {
  state: AttachmentState;
  groups: AttachmentGroup[];
}

/**
 * Whether the files of the activities from last week to next month are being kept up to date, and
 * since when. The synchronisation does it - one list request every ten minutes - never the page:
 *
 * - `ok` - the last attempt completed; `failed` - it did not, and `refreshed_at` is the last one
 *   that did; `never` - none has completed yet; `disabled` - it is switched off.
 *
 * `start_date` to `end_date_exclusive` are local dates in `timezone`: whole weeks, so a week the
 * reader reaches is complete.
 */
export type FilesWindowState = "ok" | "failed" | "never" | "disabled";

export interface FilesWindow {
  state: FilesWindowState;
  start_date: string;
  end_date_exclusive: string;
  timezone: string;
  refreshed_at: string | null;
  attempted_at: string | null;
  activities: number | null;
  files: number | null;
}

export type SectionState =
  | "loaded"
  | "unavailable"
  | "unmapped"
  | "forbidden"
  | "not_configured"
  | "error"
  /** Read from CloudVision's copy, and this activity's data is not published there yet. */
  | "not_synced"
  /** The instance's table no longer matches the verified mapping; on hold. */
  | "changed";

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

/**
 * Where a section is drawn: `full` is a card of its own; `attached` is drawn inside the card of the
 * section before it, under a dashed divider (the rollback total, under the rollback steps).
 */
export type SectionLayout = "full" | "attached";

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

/**
 * An activity's nature (מהות הפעילות) and who decided it. Not a ServiceNow field:
 * CloudVision's own classification, which a model makes. `ai` only when a model's
 * accepted answer stands behind the value; `default` when the activity is waiting
 * for one (or predates the classifier) and carries the default; `unknown` when
 * nothing vouches for it.
 */
export type NatureSource = "ai" | "default" | "unknown";

export interface RecordNature {
  value: string;
  source: NatureSource;
  /** How sure the model said it was, 0 to 1. Only for `ai`. */
  confidence: number | null;
  classified_at: string | null;
  model: string | null;
}

export interface SimilarActivity {
  sys_id: string;
  number: string | null;
  title: string | null;
  team: string | null;
  planned_start: string | null;
  planned_end: string | null;
  u_state: number | null;
  state_label: string | null;
}

export type SimilarState = "found" | "none" | "unknown";

/**
 * "Were there similar activities lately?" - same service, same nature, in the two
 * months before (or the last two months, for an activity that has not started),
 * computed when asked and never stored. `unknown` means it could not be answered,
 * which is not the same as no.
 */
export interface RecordSimilar {
  state: SimilarState;
  reason: "no_service" | "no_planned_start" | null;
  window_start: string | null;
  window_end: string | null;
  /** How many there are in all - which may exceed `items`. */
  total: number;
  items: SimilarActivity[];
}

/** Everything the modal shows for an activity, in one answer. */
/**
 * How current a record is. Every record is read from CloudVision's copy in PostgreSQL;
 * opening it never reads ServiceNow.
 *
 * Three moments, kept apart because they mean different things: when this activity's
 * related data was published, when the last cycle completed (the copy was compared
 * with ServiceNow then), and when the nightly comparison - the only thing that notices
 * a row ServiceNow deleted - last completed.
 */
export interface RecordFreshness {
  source: "db";
  state: "fresh" | "stale" | "unknown";
  published_at: string | null;
  mirror_checked_at: string | null;
  children_checked_at: string | null;
  reconciled_at: string | null;
  stale_after_minutes: number;
  last_error: string | null;
  /** Streams that failed in the latest cycle; their data may be behind the others'. */
  failed_streams: string[];
  /** A change was reported that this record has not caught up with. */
  waiting: boolean;
  /** The last attempt to refresh this record failed: what is shown is from an earlier read. */
  refresh_failed: boolean;
  /**
   * Something the source stopped listing is still shown here: its removal waits for a later
   * complete read to confirm it, so that a read problem is never taken for a deletion.
   */
  removal_pending: boolean;
}

export interface ActivityRecord {
  summary: ActivitySummary;
  approval: Approval | null;
  nature: RecordNature;
  similar: RecordSimilar;
  form: RecordForm;
  attachments: RecordAttachments;
  sections: RecordSection[];
  freshness: RecordFreshness | null;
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
