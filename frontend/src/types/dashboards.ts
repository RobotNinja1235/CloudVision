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
  stages: StageCount[];
  total: number;
  unclassified_count: number;
  unsupported_count: number;
}

export interface TeamDuration extends TeamRef {
  average_seconds: number;
  count: number;
}

export interface DurationRecord extends TeamRef {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  impact: string | null;
  impact_label: string | null;
  opened_at: string;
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
export type ResourceUnit = "TB" | "GB" | "vCPU";

export interface ProjectTotal {
  project: string | null;
  total: number;
  request_count: number;
}

export interface ResourceRequest extends TeamRef {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  project: string | null;
  quantity: number;
  /** `YYYY-MM-DD`. */
  planned_date: string | null;
  status_key: StageKey | null;
  status_label: string | null;
  status_value: string | null;
}

export interface ResourceResponse {
  applied_range: AppliedRange;
  impacts: string[];
  resource: ResourceKey;
  unit: ResourceUnit;
  projects: ProjectTotal[];
  requests: ResourceRequest[];
  measured_count: number;
  population_count: number;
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
