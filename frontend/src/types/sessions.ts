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
