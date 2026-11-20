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
}

export interface KnowledgeSources {
  generated_at: string;
  whatsapp: WhatsAppSourceState;
  servicenow: ServiceNowSourceState;
  grafana_dci: GrafanaDciSourceState;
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

/** A table of CloudVision's own database and how many rows it holds: names and counts only. */
export interface DatabaseTableCount {
  name: string;
  /** null: the table could not be counted. */
  rows: number | null;
  /** The count is the planner's estimate: the exact one took too long. */
  approximate: boolean;
}

export interface DatabaseTables {
  generated_at: string;
  database: string;
  total_tables: number;
  total_rows: number;
  tables: DatabaseTableCount[];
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
