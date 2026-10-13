/**
 * What the Big Project API returns, and the vocabulary the page reads it with.
 *
 * Two sections, two shapes: the WhatsApp messages that name the project, and
 * the ServiceNow Changes that belong to it.
 *
 * The message shape replaced a timeline-of-events shape in Phase 17.1. The old
 * one turned Phase 09 conversation groups into synthesised progress cards with
 * a generated excerpt and the whole group attached as evidence; this one is the
 * messages themselves. `total` therefore counts distinct canonical messages
 * rather than promoted groups, which is a larger and much more direct number.
 */

export interface ProjectConfiguration {
  /**
   * The terms membership was decided by, so the page can explain why a record
   * is present. Never empty: the canonical phrase is a product decision, and a
   * deployment override replaces it rather than clearing it.
   */
  terms: string[];
}

export interface RelatedChangeRef {
  sys_id: string;
  number: string | null;
  short_description: string | null;
}

export interface ProjectMessage {
  /** Canonical message identity. Never an import occurrence. */
  message_id: number;
  occurred_at: string | null;
  sender: string | null;
  /** The source text, unchanged. Nothing here is summarised or generated. */
  text: string;
  /**
   * Documented operational boilerplate - a start notice, a bridge opening, the
   * daily roll-call. A label, never a reason to hide the message: it is still
   * something somebody said about the project.
   */
  is_routine: boolean;
  matched_terms: string[];
  /**
   * Populated only when Phase 09 holds exactly one positive Change reference
   * for this message *and* that Change qualifies for the project.
   */
  related_change: RelatedChangeRef | null;
  /**
   * How many distinct positive Change references this message holds. Above one
   * with a null `related_change` is an ambiguity being reported rather than
   * silently resolved.
   */
  correlation_count: number;
}

export interface ProjectMessagesResponse {
  configuration: ProjectConfiguration;
  items: ProjectMessage[];
  /** Distinct canonical messages naming the project; may exceed `items`. */
  total: number;
  limit: number;
  offset: number;
  /** False when no export has been imported - a different fact from "none found". */
  projection_available: boolean;
  /**
   * Every sender in the qualifying population, for the sender filter's options.
   *
   * The whole population rather than the current page, so the options do not
   * change as the reader pages, and unnarrowed by the current selection, so
   * choosing one never removes the way back to the others.
   */
  senders: string[];
}

export interface ProjectActivity {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  team: string;
  service: string;
  planned_start: string | null;
  planned_end: string | null;
  u_state: number | null;
  state_label: string;
  change_type: string;
  matched_terms: string[];
}

export interface ActivitiesResponse {
  configuration: ProjectConfiguration;
  items: ProjectActivity[];
  total: number;
  limit: number;
  offset: number;
  teams: string[];
  services: string[];
  /**
   * With a date window, how many of the otherwise-filtered activities have no
   * planned start and so cannot be placed in it. Zero without a window.
   */
  undated_count: number;
}

/**
 * The columns of the activity table a header can sort by, in the API's own
 * words - one per visible column. The sort is the server's: the table is paged,
 * so a browser sorting what it holds would reorder 25 rows of thousands.
 */
export const ACTIVITY_SORT_KEYS = [
  "number",
  "name",
  "team",
  "service",
  "planned_start",
  "planned_end",
  "state",
  "nature",
] as const;

export type ActivitySortKey = (typeof ACTIVITY_SORT_KEYS)[number];

export type SortDirection = "asc" | "desc";

/** A column and its direction. Absent means the server's default order. */
export interface ActivitySort {
  key: ActivitySortKey;
  direction: SortDirection;
}

/**
 * The two section headings.
 *
 * The axis chips that used to sit beside them ("לפי מועד הדיון ב-WhatsApp",
 * "לפי מועד ההתחלה המתוכנן") are gone: they restated in a chip what the section
 * titles and the column headers already say, and two chips making the same
 * point differently is how a reader starts wondering whether they differ. The
 * distinct timestamp semantics survive where they are actually load-bearing -
 * the column headers, the accessible descriptions and the API documentation.
 */
export const MESSAGES_SECTION_TITLE = "הודעות WhatsApp על הפרויקט הגדול";
export const ACTIVITIES_SECTION_TITLE = "פעילויות על הפרויקט הגדול";
