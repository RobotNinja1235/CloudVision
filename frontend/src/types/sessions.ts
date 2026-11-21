import type { ConversationMessage } from "./assistant";

/**
 * Chat history, as the sidebar reads it.
 *
 * A summary carries no message bodies on purpose: the sidebar draws a title and
 * a time, and shipping every transcript to render that would send the whole
 * conversation history to the browser on page load.
 */
export interface SessionSummary {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
  /** Null until the conversation has been spoken to. */
  last_message_at: string | null;
  message_count: number;
}

export interface SessionListResponse {
  sessions: SessionSummary[];
  /** How many match the current filter - not how many exist. */
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

/** One conversation, restored, each answer carrying the sources it cited. */
export interface SessionDetail {
  id: number;
  title: string;
  created_at: string;
  updated_at: string;
  last_message_at: string | null;
  messages: ConversationMessage[];
}

/**
 * How current a knowledge source is.
 *
 * Four states, because an operator acts differently on each. `empty` is
 * reachable but never loaded; `not_configured` means nobody told CloudVision
 * how to reach it; `not_connected` means the ingestion path does not exist
 * yet. Collapsing them into one "unavailable" would send somebody to fix
 * configuration that is already correct.
 */
export type SourceStatus = "ready" | "empty" | "not_configured" | "not_connected";

export interface WhatsAppSourceState {
  status: SourceStatus;
  /**
   * Newest message inside the imported export. This is how current the *data*
   * is, which is not the same question as when it was read.
   */
  export_contains_through: string | null;
  /** When CloudVision committed that import. */
  imported_at: string | null;
}

export interface ServiceNowSourceState {
  status: SourceStatus;
  /** The last run that succeeded. A later failure does not move it. */
  last_successful_sync_at: string | null;
}

export interface GrafanaDciSourceState {
  status: SourceStatus;
  last_successful_sync_at: string | null;
  /**
   * Grafana has an address and a token: there is something to look at in the Grafana category of
   * the sources window, even before the DCI source reads it. Absent from an older backend.
   */
  configured?: boolean;
}

/** CloudVision's own database, where what it knows is kept: counts and a size, no row. */
export interface PostgresSourceState {
  status: SourceStatus;
  database: string | null;
  server_version: string | null;
  size_bytes: number | null;
  tables: number | null;
  /** The planner's estimate, summed: the popup is opened often. */
  rows_estimate: number | null;
}

export interface KnowledgeSources {
  generated_at: string;
  whatsapp: WhatsAppSourceState;
  servicenow: ServiceNowSourceState;
  grafana_dci: GrafanaDciSourceState;
  /** Absent from an older backend. */
  postgres?: PostgresSourceState;
}

/**
 * One table of the ServiceNow pull and the request last sent for it.
 *
 * `url` is the address the way the instance's own transaction log writes it (decoded), so it can be
 * copied into a browser unchanged. `null` while no request has been stored for the table.
 */
export interface ServiceNowQuery {
  table: string;
  url: string | null;
  requested_at: string | null;
  /** The HTTP status once the request ended with one. */
  status_code: number | null;
  /** How many rows the answer held; 0 is `{"result": []}`, null is no answer read. */
  result_rows: number | null;
  /** Why the request is made (`delta_scan`, `feed_sync`, ...). */
  purpose: string | null;
  /** The execution that sent it (`startup`, `scheduled`, `manual`). */
  context: string | null;
  /** The class of the error that ended the request without an HTTP status. */
  error: string | null;
  /** The answer was kept: the output can be asked for (`/servicenow/queries/{table}/output`). */
  has_output: boolean;
  /** How long the request took, in milliseconds; null: it has not ended. */
  duration_ms: number | null;
  /** The table this table's read hangs on (`change_request` for a related table); null: none. */
  depends_on: string | null;
  /** Why it hangs on it: `files`, `related_rows`, `journal`, `sla`, `sla_definitions`, `variables`. */
  link: string | null;
  /** The root of the chain: the tables of one family are drawn in one colour. */
  family: string;
  /** `parent`, `dependent`, `reference` (a name dictionary) or `independent`. */
  role: "parent" | "dependent" | "reference" | "independent";
  /** 0 for a parent or an independent table, 1 for what hangs on it, 2 for what hangs on that. */
  depth: number;
  /** What the last cycle decided about this read: `sent` or `skipped`; null: nothing decides. */
  decision: "sent" | "skipped" | null;
  /** The word that says why (`quiet`, `parent_moved`, `overdue`, `active`, `hot` ...). */
  decision_reason: string | null;
  /**
   * How the table is read: `hourly` (a request in every round), `periodic` (one every `every_hours`,
   * the service catalogue weekly) or `derived` (no request at all: its content is built from the
   * records of `derived_from`, the group names). A table of the general sync's category is
   * `general`: the request is the one the first sync sent for it.
   */
  cadence: "hourly" | "periodic" | "derived" | "general";
  /** For a periodic table, how often it is read, in hours. */
  every_hours: number | null;
  /** For a derived table, the tables whose records give it its content. */
  derived_from: string[];
  /** For a derived table, when the step that fills it last finished; null: it has not run yet. */
  derived_at: string | null;
}

/**
 * The rule the window's explanation is written from: a table that hangs on another is not asked for
 * while its parent table gave no output (the owner's rule, 2026-11-07). Waiting only waits - the next
 * read asks the whole gap - and it is off when `quiet_enabled` is false.
 */
export interface ServiceNowQueryRules {
  quiet_enabled: boolean;
}

/**
 * What the instance answered to a table's last request, as much of it as was kept.
 *
 * `output` is the body the instance sent - or, when it did not fit, its first records as valid JSON
 * (`omitted` says how many are left out) - and `null` when it was not kept at all.
 */
export interface ServiceNowOutput {
  table: string;
  requested_at: string;
  /** How many rows the whole answer held; 0 is `{"result": []}`. */
  result_rows: number | null;
  output: string | null;
  output_bytes: number | null;
  omitted: number;
}

/** How far a table of the general sync has come. */
export type GeneralTableStatus =
  "pending" | "running" | "loaded" | "handed_over" | "failed" | "skipped";

/** One table of the general sync: its last request (like any table's), and where the table stands. */
export interface GeneralSyncTable extends ServiceNowQuery {
  status: GeneralTableStatus;
  /** The instance's own count of the table's window at the first page. */
  expected_rows: number | null;
  requests: number;
  rows_received: number;
  rows_written: number;
  rows_failed: number;
  started_at: string | null;
  finished_at: string | null;
  /** When the hourly sync was given the table's position; null: not yet. */
  handed_over_at: string | null;
  /** Why a skipped table was not read. */
  reason: string | null;
  /** Why a table failed. */
  failure: string | null;
}

export type GeneralSyncState = "not_run" | "running" | "succeeded" | "partial" | "failed";

/**
 * The system's first sync (the owner, 2026-11-10): every record created in the last `months` months
 * of every table the system reads, once, in pages - then the hourly sync carries on from `handover_at`,
 * the moment the pass read up to (not the moment it ended: what changed while it read is the hourly
 * sync's).
 */
export interface GeneralSync {
  state: GeneralSyncState;
  run_id: number | null;
  months: number | null;
  /** The oldest creation time the pass read. */
  window_from: string | null;
  /** The moment the pass read up to: the upper bound of every request. */
  anchor_at: string | null;
  /** Where the hourly sync was given its position (the anchor, less the clock skew). */
  handover_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  note: string | null;
  /** Why the hourly rounds wait for the first sync (`general_sync_running`, `general_sync_not_begun`). */
  waiting: string | null;
  tables: GeneralSyncTable[];
}

/** What a table of CloudVision's database is for, by its name (the window owns the words). */
export type PostgresFamily =
  | "servicenow_mirror"
  | "servicenow_sync"
  | "activity"
  | "derived"
  | "search_ai"
  | "whatsapp"
  | "dci"
  | "organization"
  | "system"
  | "other";

/** One table: its rows, what they weigh, and how it is looked after. */
export interface PostgresTable {
  name: string;
  family: PostgresFamily;
  /** null: the table could not be counted. */
  rows: number | null;
  /** The count is the planner's estimate: the exact one took too long. */
  approximate: boolean;
  /** The rows themselves, without large values and indexes. */
  heap_bytes: number;
  /** The large values PostgreSQL keeps apart (long text, JSON). */
  toast_bytes: number;
  index_bytes: number;
  /** Rows, large values and indexes together. */
  total_bytes: number;
  columns: number;
  indexes: number;
  /** Rows deleted or replaced and not yet reclaimed; null when the statistics hold none. */
  dead_rows: number | null;
  last_vacuum: string | null;
  last_analyze: string | null;
  comment: string | null;
}

export interface PostgresExtension {
  name: string;
  version: string;
}

export interface PostgresOverview {
  generated_at: string;
  database: string;
  schema_name: string;
  server_version: string;
  started_at: string | null;
  /** The whole database on disk. */
  size_bytes: number;
  /** Sessions open on this database right now. */
  connections: number;
  max_connections: number | null;
  extensions: PostgresExtension[];
  /** The migration the database is at. */
  migration: string | null;
  total_tables: number;
  total_rows: number;
  /** What the tables take, indexes included. */
  tables_bytes: number;
  index_bytes: number;
  tables: PostgresTable[];
}

/** No address or no token / both, but no dashboard and panels / all. */
export type GrafanaState = "not_configured" | "inspect_only" | "configured";

export interface GrafanaConfig {
  state: GrafanaState;
  /** The settings still missing for the DCI source (names only). */
  missing: string[];
  /** A setting written wrongly: the message names it, never its value. */
  invalid: string | null;
  host: string | null;
  url: string | null;
  dashboard_uid: string | null;
  dashboard_url: string | null;
  panel_ids: number[];
  site_variable: string | null;
  /** Which returned field carries which fact (role: field). */
  fields: Record<string, string>;
  sync_interval_minutes: number;
  inspection_interval_hours: number;
  /** `GRAFANA_LAST_ANSWER_BYTES` is above 0. */
  keeps_answers: boolean;
  answer_bytes: number;
}

export interface GrafanaRun {
  status: string;
  started_at: string;
  finished_at: string | null;
  records_seen: number;
  error_kind: string | null;
  error: string | null;
  trigger: string | null;
}

/** A field of a frame: free-form on purpose, the backend bounds it. */
export interface GrafanaSummaryField {
  name: string | null;
  type: string | null;
  labels: string[];
}

export interface GrafanaFrame {
  name: string | null;
  ref_id: string | null;
  fields: GrafanaSummaryField[];
  rows: number;
  sample: Record<string, string | number | boolean | null>[];
}

export interface GrafanaQueryResult {
  ref_id: string | null;
  status: number | null;
  error: string | null;
  frames_total: number;
  frames: GrafanaFrame[];
  legacy: boolean;
}

export interface GrafanaPanelSummary {
  id: number | null;
  type: string | null;
  title: string | null;
  datasource: string | null;
  queries: number;
  hidden_queries: number;
  parent: number | null;
  children: number;
  query_details: {
    ref_id: string | null;
    datasource: string | null;
    text: string | null;
    hidden: boolean;
  }[];
}

export interface GrafanaVariableSummary {
  name: string | null;
  type: string | null;
  label: string | null;
  query: string | null;
  options: number;
  current: string | null;
}

/** What an answer holds, by what it was an answer to (`kind`). */
export type GrafanaSummary =
  | {
      kind: "dashboard";
      uid: string | null;
      title: string | null;
      version: number | null;
      tags: (string | null)[];
      folder: string | null;
      url: string | null;
      updated: string | null;
      refresh: string | null;
      time_from: string | null;
      time_to: string | null;
      panel_count: number;
      panels: GrafanaPanelSummary[];
      variables: GrafanaVariableSummary[];
    }
  | {
      kind: "query";
      asked: (string | null)[];
      results: GrafanaQueryResult[];
      frames_total: number;
      rows_total: number;
    }
  | {
      kind: "search";
      dashboards_total: number;
      folders_total: number;
      dashboards: {
        uid: string | null;
        title: string | null;
        folder: string | null;
        tags: (string | null)[];
        url: string | null;
      }[];
    }
  | {
      kind: "datasources";
      total: number;
      items: { name: string | null; type: string | null; uid: string | null; default: boolean }[];
    }
  | { kind: "health"; version: string | null; database: string | null; commit: string | null }
  | { kind: "error"; status: number; message: string | null; json: boolean }
  | { kind: "not_json"; status: number }
  | { kind: "no_answer" }
  | { kind: "not_asked" }
  | { kind: "other"; json_type: string; keys?: string[]; length?: number };

export type GrafanaPhase = "sync" | "inspection";

/** One request that left for Grafana, how it ended, and a summary of what came back. */
export interface GrafanaCapture {
  phase: GrafanaPhase;
  /** `health`, `search`, `datasources`, `dashboard` or `panel:<id>`. */
  purpose: string;
  method: string;
  /** The path and query as sent; never a host, never a header. */
  path: string;
  requested_at: string;
  elapsed_ms: number;
  attempts: number;
  status_code: number | null;
  error_kind: string | null;
  error_message: string | null;
  response_bytes: number | null;
  content_type: string | null;
  /** The JSON body of a POST (the panel's queries). */
  request_json: string | null;
  has_output: boolean;
  output_bytes: number | null;
  output_truncated: boolean;
  summary: GrafanaSummary;
}

export interface GrafanaContractRow {
  role: string;
  field: string;
  required: boolean;
  found: boolean;
  seen_in: string[];
}

export interface GrafanaFieldSeen {
  name: string;
  type: string | null;
  seen_in: string[];
}

export interface GrafanaPanelCheck {
  id: number;
  /** On the dashboard? null when the dashboard was not read. */
  found: boolean | null;
  title: string | null;
}

export interface GrafanaOverview {
  generated_at: string;
  config: GrafanaConfig;
  sync: { last_run: GrafanaRun | null; last_success_at: string | null };
  inventory: { sites: number; links: number; last_observation_at: string | null };
  inspection: {
    last_at: string | null;
    next_at: string | null;
    panels_asked: number;
    panels_not_asked: number;
  };
  captures: GrafanaCapture[];
  configured_panels: GrafanaPanelCheck[];
  contract: GrafanaContractRow[];
  fields_seen: GrafanaFieldSeen[];
}

/** The answer to one request, as much of it as was kept. */
export interface GrafanaOutput {
  phase: GrafanaPhase;
  purpose: string;
  requested_at: string;
  output: string | null;
  output_bytes: number | null;
  /** How many bytes Grafana answered with (more than were kept?). */
  response_bytes: number | null;
  truncated: boolean;
}

export interface ServiceNowQueries {
  generated_at: string;
  /** How often the hourly round runs, in minutes. */
  interval_minutes: number;
  /** The answer of a request is kept at all (`SERVICENOW_LAST_ANSWER_BYTES` is above 0). */
  keeps_answers: boolean;
  /** When the next round starts: the next point of the schedule's grid. Null before one has run. */
  next_round_at: string | null;
  /**
   * The zone the time written in an address is in: `UTC` (plain text) or the account's zone (a
   * `gs.dateGenerate` expression), so a window can be read back from the address as an instant.
   */
  query_literal_zone: string;
  /** The waiting rule's numbers; null when the backend did not say. */
  rules: ServiceNowQueryRules | null;
  tables: ServiceNowQuery[];
  /** The general sync, as its own category of the window; absent from an older backend. */
  general?: GeneralSync | null;
}

/**
 * What one export upload did.
 *
 * Counters only - no message text, no sender, no path. The two message numbers
 * answer different questions and the UI shows both: `messages_in_file` is the
 * whole conversation the operator uploaded, `messages_new` is the part
 * CloudVision did not already have.
 */
export interface WhatsAppImportResult {
  accepted: boolean;
  file_bytes: number;
  messages_in_file: number;
  messages_new: number;
  messages_skipped: number;
  already_imported: boolean;
  ingest_batch_id: number | null;
  source_import_id: number | null;
  /**
   * Whether the conversation was re-grouped before the response returned.
   *
   * False means the export is imported and durable but the pages that read the
   * projection still show the previous one until the scheduler rebuilds it.
   * Worth saying out loud: the alternative is a reader concluding the upload
   * lost their history.
   */
  projected: boolean;
  /**
   * How far the request actually got: `ingested`, `projected` or `promoted`.
   *
   * Reported rather than collapsed into a boolean because the three have
   * different consequences, and because the previous version said "the previous
   * file is unchanged" in cases where it had already been replaced.
   */
  stage: string;
  /** Whether the canonical `_chat.txt` was replaced by this request. */
  canonical_replaced: boolean;
}

/**
 * What a candidate export turned out to be, before anything was changed.
 *
 * The first half of the two-step upload. Nothing in the system has moved when
 * this arrives: the file is staged, the live export is untouched, and no row has
 * been written. It exists so the operator can be shown what they are about to do
 * and then confirm it - the single-call version imported on selection, so
 * choosing the wrong file in a picker replaced a year of history immediately.
 */
export interface WhatsAppValidationResult {
  /** Identity of the staged candidate. Required to confirm it. */
  token: string;
  valid: boolean;
  file_bytes: number;
  messages_in_file: number;
  /** How many of them CloudVision does not already have. */
  messages_new: number;
  already_imported: boolean;
  /**
   * The stored messages were produced under a different interpretation - a
   * changed timezone or date order. Importing is refused until an operator
   * reconciles it deliberately, because the new reading would be stored beside
   * the old one rather than replacing it.
   */
  semantics_drift: boolean;
  semantics_changed_fields: string[];
}
