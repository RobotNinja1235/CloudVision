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
