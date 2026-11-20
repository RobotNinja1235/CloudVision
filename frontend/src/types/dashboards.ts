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

/** The one rail stage keys the three pages use, each the stage the registry's `state` ladder gives a state. */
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
  /** The cluster narrowing in force (Requests only); null is every cluster. */
  cluster?: string | null;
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

/**
 * Where the first-response figures come from. The instance's own time is the authority; then the
 * end of the ticket's first SLA cycle (the company's source, every priority); an Urgent ticket
 * with neither is read once from its journal (the demonstration's source); any other ticket
 * without one is not measured.
 */
export interface FirstResponseBasis {
  instance_recorded: number;
  /** The end of the ticket's first SLA cycle: its first answer. Absent from an older server. */
  sla_recorded: number;
  journal_urgent: number;
  /** Urgent tickets whose journal was read and holds no answer yet: out of every average. */
  awaiting_urgent: number;
  not_measured: number;
  /** An answer recorded before the ticket opened: a fault in the source, in no average. */
  negative_interval: number;
  /**
   * Tickets holding a journal result that cannot be counted (no evidence level, another rule, or
   * a read that did not see the whole journal). Part of `not_measured`; read again each round.
   */
  unverified_journal: number;
  journal_cohort: string | null;
  rule_version: string | null;
}

export interface DurationResponse {
  applied_range: AppliedRange;
  impacts: string[];
  teams: TeamDuration[];
  records: DurationRecord[];
  measured_count: number;
  population_count: number;
  /** Only the first-response panel has one. */
  basis?: FirstResponseBasis | null;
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
  /** The cluster the request is for (its catalogue variable `cluster`); null where it names none. */
  cluster?: string | null;
  /** The service the request is for, by name; null where the instance holds none. */
  service?: string | null;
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
  cluster?: string | null;
  resource: ResourceKey;
  unit: ResourceUnit;
  /** The stage every request here is in: the panels draw the closed requests only. */
  status_key: string;
  projects: ProjectTotal[];
  requests: ResourceRequest[];
  /**
   * The whole quantity the panel's requests asked for, in `unit` - every request that asked, not
   * only the projects drawn as bars. Null on an answer from before it existed: then none is said.
   */
  total_quantity: number | null;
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
  /** A request's cluster (its catalogue variable `cluster`); only the Requests lists carry one. */
  cluster?: string | null;
  /** What the bar being opened measured for this record. */
  duration_seconds?: number | null;
  quantity?: number | null;
  unit?: string | null;
  nature_label?: string | null;
  /** The ticket's environment (`production` / `pre_production` / `non_production` / `unknown`). */
  environment?: string | null;
  environment_label?: string | null;
  /** The record's status where its list has the column: the stage it is drawn at, its words, and
   * for an activity its `u_state`. Absent elsewhere. */
  state_key?: string | null;
  state_label?: string | null;
  state_value?: number | null;
  /** An activity's planned start and end, on the lists that show both. */
  planned_start?: string | null;
  planned_end?: string | null;
}

export type RecordsDateKind = "opened" | "created" | "planned_start" | "completed";

export interface ResourceValue {
  key: ResourceKey;
  unit: ResourceUnit;
  /** Null is "not asked for"; zero is zero. */
  value: number | null;
}

/** How a value in the dialog is drawn. */
export type DetailValueKind =
  "text" | "number" | "boolean" | "choice" | "list" | "datetime" | "date" | "reference";

/** One value, said by its type. A list also carries its members; a reference only a name. */
export interface DetailValue {
  kind: DetailValueKind;
  text: string | null;
  items: string[];
}

/** One field of a record that has content, from the registry: there is never an empty one. */
export interface DetailField {
  key: string;
  label: string;
  group: string;
  group_label: string;
  order: number;
  /** How sure the registry is of the field (USER_CONFIRMED, PHOTO_OBSERVED, ...). */
  evidence: string;
  /** The field's technical name in ServiceNow, when the live profile has one. */
  source?: string | null;
  value: DetailValue;
}

/** One answer of a request's form. The identity of a reference answer is never its name. */
export interface DetailVariable {
  name: string;
  label: string;
  order: number | null;
  value: DetailValue;
}

/** A field the registry lists and the live profile has no technical name for: said once. */
export interface UnboundField {
  key: string;
  label: string;
  binding: string;
}

/**
 * Whether the form a request's dialog shows was read at all. `covered` means what is shown is what
 * the hourly plan holds (an empty form really is empty); every other state means the form may be
 * missing fields - or all of them - because it was not read, which is not the same as having none.
 */
export type VariablesCoverageState =
  "covered" | "off" | "no_baseline" | "before_baseline" | "not_read_yet" | "blocked";

export interface VariablesCoverage {
  state: VariablesCoverageState;
  baseline: string | null;
  read_through: string | null;
  /** Why the plan's last attempt did not complete, when it did not. */
  blockage: string | null;
}

/**
 * The state of a person a record names. `resolved`: the person's own row (name, phone);
 * `phone_unavailable`: known, with no phone to show; `pending`: named by the record and not read
 * yet; `not_found`: the instance returned nobody; `no_contact`: the record names nobody.
 */
export type ContactState =
  "resolved" | "phone_unavailable" | "pending" | "not_found" | "no_contact";

/** Where a shown name or phone came from: the person's own row, or the record's snapshot. */
export type ContactSource = "user" | "snapshot";

export interface DetailContact {
  role: string;
  state: ContactState;
  name: string | null;
  phone: string | null;
  name_source: ContactSource | null;
  phone_source: ContactSource | null;
  /** When what is shown was last confirmed against the source. */
  as_of: string | null;
}

/**
 * What the stored facts can claim about a ticket's first answer: it is known; the whole journal was
 * read and nobody has answered; an answer was seen but an earlier one may exist; or nothing is known.
 * "Nobody answered" and "not known" are different statements and are never merged.
 */
export type FirstResponseHistory =
  | "known_first_response"
  | "no_response_with_complete_coverage"
  | "earliest_observed_only"
  | "unknown_history";

/** One earlier problem on the same service with the same nature, in a problem's dialog. */
export interface SimilarProblem extends TeamRef {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  /** When it began: its fault's start, else the day it was opened. */
  started_at: string | null;
  /** The stage it is drawn at (`investigating` / `resolved`) and its words. */
  status_key: string | null;
  status_label: string | null;
}

/**
 * Were there problems like this one lately: the same service, the same nature, in the two months
 * before it began. `unknown` is "nothing to compare by" (`reason`) - which is not "none".
 */
export interface SimilarProblems {
  state: "found" | "none" | "unknown";
  reason: "no_service" | "no_nature" | "no_start" | null;
  window_start: string | null;
  window_end: string | null;
  /** Exact, whatever `items` holds. */
  total: number;
  items: SimilarProblem[];
}

/** One ticket, request or problem in full, for the dialog a table row opens. */
export interface RecordDetail extends TeamRef {
  kind: "incident" | "request" | "problem";
  sys_id: string;
  number: string | null;
  short_description: string | null;
  description: string | null;
  /** Requests only: the cluster the request is for (its catalogue variable `cluster`). */
  cluster?: string | null;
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
  /** Incidents only; null on an answer from before it existed (then nothing is claimed). */
  first_response_history: FirstResponseHistory | null;
  /** A problem's nature, chosen by a model; null until it has been classified. */
  nature_label: string | null;
  /** A problem's earlier problems on the same service with the same nature; null for the others. */
  similar: SimilarProblems | null;
  resources: ResourceValue[];
  /** The registry's fields that apply to this record and have content, in order. */
  fields: DetailField[];
  /** A ticket's teams: its assignment group, then the groups it is shared with; empty elsewhere. */
  team_names: string[];
  /** The ServiceNow name of each field the dialog draws itself, by the dialog's own key. */
  names: Record<string, string>;
  /** The person the record names, or `no_contact`; empty on an answer from before it existed. */
  contacts: DetailContact[];
  /** A request's own form answers, in the form's order; absent answers are not listed. */
  variables: DetailVariable[];
  /** Requests only; null on an answer from before this existed (then nothing is said). */
  variables_coverage: VariablesCoverage | null;
  unbound: UnboundField[];
  created_at: string | null;
  updated_at: string | null;
}

/** What a records dialog needs of a page of records: the rows, where they are, how many there are. */
export interface RecordsPage {
  total: number;
  offset: number;
  limit: number;
  date_kind: RecordsDateKind;
  records: StatusRecord[];
  /** Only the cards that can be unavailable set these, and return no records then. */
  status: string | null;
  reason: string | null;
}

/** A page of the records behind one number on a page. `total` is the whole stage. */
export interface StatusRecordsResponse extends RecordsPage {
  applied_range: AppliedRange;
  impacts: string[];
  requester: string | null;
  cluster?: string | null;
  status_key: string;
  status_label: string;
}

/** One cluster the Requests page can be narrowed to: its name, and how many requests carry it. */
export interface ClusterOption {
  value: string;
  label: string;
  count: number;
}

/** The clusters of the requests the page can show, by name: what the filter's list offers. */
export interface ClustersResponse {
  clusters: ClusterOption[];
}

/** A page of every record a page can show, narrowed by the words typed in its search. */
export interface SearchRecordsResponse extends RecordsPage {
  query: string;
}

/** What a condition on a field is about: words, one of a closed list, or a day. */
export type SearchFieldKind = "text" | "choice" | "date";

/** How many values a condition takes: none, one, two (a span of days) or a list of choices. */
export type SearchArity = "none" | "one" | "two" | "many";

/** One condition a field can take, in the words of the list ("מכיל", "אינו אחד מ", "בין תאריכים"). */
export interface SearchFieldOperator {
  key: string;
  label: string;
  arity: SearchArity;
}

/** One choice of a field: the value a condition carries and the words it is shown as. */
export interface SearchFieldOption {
  value: string;
  label: string;
}

/**
 * One thing a search list can be filtered and ordered by, as the server describes it
 * (`/search-fields`): the screen draws its filter from these and offers nothing else.
 */
export interface SearchField {
  key: string;
  label: string;
  kind: SearchFieldKind;
  operators: SearchFieldOperator[];
  sortable: boolean;
  /** The closed list of a `choice` field; null for the other kinds. */
  options: SearchFieldOption[] | null;
}

export interface SearchFieldsResponse {
  fields: SearchField[];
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
  /** Tickets that carry the SLA and are not Urgent but whose environment cannot be told: not in
   * `total`, and never counted as false urgent. */
  environment_unknown_count: number;
  /** Whether those tickets are counted in `total` and the bars (the demonstration, whose tickets
   * carry no environment) or kept apart (the company's rule). */
  unknown_counted: boolean;
  /** Tickets that carry the SLA and are not Urgent but are in Production: not false urgent. */
  production_excluded_count: number;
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
