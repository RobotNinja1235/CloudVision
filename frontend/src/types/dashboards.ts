import type { AppliedRange, MappingStatus } from "@/types/analytics";

/**
 * Shapes the Tickets, Requests and Problems dashboards receive.
 *
 * Mirrors `app/schemas/dashboards.py`. One shape per kind of panel, shared by the three pages: a
 * **board** (the status rail), a **duration** panel (a bar per team and the records behind it),
 * and each page's own - a resource's biggest requests, the nature of problems.
 *
 * Three properties are load-bearing and easy to lose in a refactor.
 *
 * **A figure carries the population it rests on.** `measured_count` against `population_count` is
 * how a reader tells an average over every ticket from one over three of forty. A duration that
 * could not be measured is absent, never zero.
 *
 * **A status the page does not know is reported, not hidden.** A record is in a stage, or it is
 * `unclassified` (the instance gave it no new status) or `unsupported` (a value this page does
 * not know); the three always add up to the population.
 *
 * **A team is its identity first.** `team_id` is the assignment group's `sys_id`; the name is
 * resolved afterwards and may be missing, shared or ambiguous.
 */

export interface TeamRef {
  team_id: string | null;
  team_name: string | null;
  mapping_status: MappingStatus;
}

/** The one rail stage keys the three pages use, each the stored `u_new_status` value. */
export type StageKey =
  "new" | "open" | "awaiting_caller" | "in_progress" | "closed" | "investigating" | "resolved";

export interface StageCount {
  key: StageKey;
  label: string;
  count: number;
  /** A fraction of 1 of the classified records; null when there are none. */
  share: number | null;
}

export interface BoardResponse {
  applied_range: AppliedRange;
  impacts: string[];
  /** The type-of-requester narrowing in force; absent on the pages that have none. */
  requester?: string | null;
  stages: StageCount[];
  total: number;
  unclassified_count: number;
  unsupported_count: number;
}

export interface TeamDuration extends TeamRef {
  average_seconds: number;
  count: number;
}

export type SlaState = "ok" | "warn" | "late";

export interface DurationRecord extends TeamRef {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  impact: string | null;
  impact_label: string | null;
  opened_at: string;
  /** The first answer against the ticket's SLA: ok, warn (past yellow) or late (past red). */
  sla_state?: SlaState | null;
  /** The business service's name and the project, on the pages whose records have them. */
  service?: string | null;
  project?: string | null;
  project_id?: string | null;
  /** Where the measured interval ends, when it ends at a recorded moment. */
  ended_at: string | null;
  duration_seconds: number;
}

export interface DurationResponse {
  applied_range: AppliedRange;
  impacts: string[];
  teams: TeamDuration[];
  records: DurationRecord[];
  measured_count: number;
  population_count: number;
}

export type ResourceKey = "object_storage" | "block_storage" | "memory" | "cpu";
export type ResourceUnit = "TB" | "GB";

export interface ProjectTotal {
  /** The project's identity - what the bar is grouped by; null for requests naming none. */
  project_id: string | null;
  /** Its display text. */
  project: string | null;
  total: number;
  request_count: number;
}

export interface ResourceRequest extends TeamRef {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  project_id: string | null;
  project: string | null;
  /** The request's SLA: Urgent, or Normal for everything else. */
  impact: string | null;
  impact_label: string | null;
  quantity: number;
  /** When the request was opened (the page has no planned date: ServiceNow holds none). */
  opened_at: string | null;
  status_key: StageKey | null;
  status_label: string | null;
  status_value: string | null;
}

export interface ResourceResponse {
  applied_range: AppliedRange;
  impacts: string[];
  requester?: string;
  resource: ResourceKey;
  unit: ResourceUnit;
  projects: ProjectTotal[];
  requests: ResourceRequest[];
  measured_count: number;
  population_count: number;
}

/** One record in the dialog behind a rail shape, or behind a False Urgent bar. */
export interface StatusRecord extends TeamRef {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  impact: string | null;
  impact_label: string | null;
  /** When it was opened - or created, or planned to start; `date_kind` says which. */
  date: string | null;
  service?: string | null;
  project?: string | null;
  project_id?: string | null;
  /** What the bar being opened measured for this record. */
  duration_seconds?: number | null;
  quantity?: number | null;
  unit?: string | null;
  nature_label?: string | null;
}

export type RecordsDateKind = "opened" | "created" | "planned_start" | "completed";

export interface ResourceValue {
  key: ResourceKey;
  unit: ResourceUnit;
  /** Null is "not asked for"; zero is zero. */
  value: number | null;
}

/** One ticket, request or problem in full, for the dialog a table row opens. */
export interface RecordDetail extends TeamRef {
  kind: "incident" | "request" | "problem";
  sys_id: string;
  number: string | null;
  short_description: string | null;
  description: string | null;
  status_key: string | null;
  status_label: string | null;
  status_value: string | null;
  impact: string | null;
  impact_label: string | null;
  /** Requests only. Null is unknown (missing or unreadable) and is not false. */
  urgent: boolean | null;
  service: string | null;
  project: string | null;
  project_id: string | null;
  opened_at: string | null;
  resolved_at: string | null;
  closed_at: string | null;
  first_response_at: string | null;
  first_response_minutes: number | null;
  first_response_state: SlaState | null;
  /** A problem's nature, chosen by a model; null until it has been classified. */
  nature_label: string | null;
  resources: ResourceValue[];
  created_at: string | null;
  updated_at: string | null;
}

/** A page of the records behind one number on a page. `total` is the whole stage. */
export interface StatusRecordsResponse {
  applied_range: AppliedRange;
  impacts: string[];
  requester: string | null;
  status_key: string;
  status_label: string;
  total: number;
  offset: number;
  limit: number;
  date_kind: RecordsDateKind;
  records: StatusRecord[];
  /** Only the cards that can be unavailable set these, and return no records then. */
  status: string | null;
  reason: string | null;
}

export type FalseUrgentState = "available" | "partial" | "unavailable";

export interface FalseUrgentTeam extends TeamRef {
  count: number;
}

export interface FalseUrgentResponse {
  applied_range: AppliedRange;
  impacts: string[];
  status: FalseUrgentState;
  reason: string | null;
  sla_name: string;
  /** The exact id the card was told to use, when it was. */
  sla_sys_id: string | null;
  definition_count: number;
  /** Names that merely resemble the wanted one: shown for diagnosis, never chosen. */
  similar_definitions: { sys_id: string; name: string | null }[];
  teams: FalseUrgentTeam[];
  total: number;
  population_count: number;
  checked_count: number;
}

export interface NatureValue {
  key: string;
  label: string;
  count: number;
}

export interface NatureTeam extends TeamRef {
  total: number;
  natures: NatureValue[];
}

export interface NatureResponse {
  applied_range: AppliedRange;
  natures: NatureValue[];
  teams: NatureTeam[];
  classified_count: number;
  unclassified_count: number;
}
