/**
 * Shapes returned by the assistant endpoints.
 *
 * Deliberately narrow. The backend sends a model *alias* as provenance and
 * nothing about how to reach it - no gateway URL, no key, no configuration -
 * so there is nothing of that kind to type here, and adding a field for it
 * would be the first step to leaking one into the bundle.
 *
 * Source cards arrive in two kinds. A record card points at something in the
 * mirror; a structured card carries a number the database computed. They are
 * kept apart in the UI because they are evidence of different things: a count
 * over two hundred records is evidenced by the query, not by whichever chunks
 * happened to be retrieved beside it.
 */

export type AssistantRoute = "structured" | "semantic" | "hybrid" | "clarification";

/**
 * Why a turn ended as it did.
 *
 * These are not shades of the same thing. "Nothing matched" means the data
 * does not answer the question; "the index is not built" means nothing was
 * searched at all. Rendering both as a generic no-answer notice tells a user
 * their data is empty when it is not, and they have no way to tell from the
 * prose which one they are looking at.
 */
export type AnswerStatus =
  | "answered"
  | "clarification"
  | "no_evidence"
  | "record_not_found"
  | "retrieval_unavailable"
  | "partial"
  | "gateway_unavailable"
  | "invalid_model_response";

export const EVIDENCE_STRUCTURED = "structured";
export const EVIDENCE_EXACT_RECORD = "exact_record";
export const EVIDENCE_SEMANTIC = "semantic";

/** The window a turn applied, when it applied one. */
export interface TimeRangeSummary {
  start?: string | null;
  end?: string | null;
  axis?: string | null;
  label?: string | null;
}

/**
 * What a question said about a record's name: it starts with, ends with, contains or is these
 * words. `negate` is "שלא מכילות" - every record whose name does *not* match.
 */
export interface NameFilter {
  mode: "starts" | "ends" | "contains" | "equals";
  term: string;
  negate?: boolean;
}

/** The typed filters a structured card was computed under. Only the part the page reads. */
export interface SourceFilters {
  names?: NameFilter[];
}

/**
 * What a cell of a table of records is. The kind decides how it is drawn and how it sits: a
 * `name` reads from its start, every other kind is centred.
 */
export type RecordCellKind = "number" | "name" | "status" | "text" | "moment";

/**
 * One column of the table a listing is drawn as, as the server sent it with the listing
 * (`record_tables.RECORD_TABLE_COLUMNS`): what it is called, what kind of cell it is, the key of
 * the row it reads and, for a cell only some rows have, when it is drawn. The page keeps no list of
 * its own beyond a fallback for a listing that arrives without one.
 */
export interface RecordColumn {
  key: string;
  label: string;
  kind: RecordCellKind;
  field: string;
  /**
   * A cell only some rows have: it is drawn for a row whose `field` is one of `in`, and is a dash
   * for every other (the start in fact of an activity: only one in execution or finished has one).
   */
  visible_when?: { field: string; in: (number | string)[] };
}

/**
 * One status of a breakdown by status - the chip under a table: its word, the stage the dashboards
 * colour it by (`null` for an activity, which is coloured by its state number `states[0]`, and for a
 * state no page draws), the stored states it stands for - what a click on the chip asks the
 * records of - and how many records have it. States that share a word are one group.
 */
export interface StatusGroup {
  label: string;
  key: string | null;
  states: number[];
  count: number;
}

/**
 * One source card.
 *
 * Every field past `evidence_id` is optional because the two card kinds carry
 * different things, and because the conversation transcript returns a narrower
 * projection than a live turn does. A card is rendered from what it has.
 */
export interface AssistantSource {
  evidence_id: string;
  evidence_type: string;
  /**
   * Where this came from, in words - "ServiceNow · CHG0030078".
   *
   * Built by the backend rather than assembled here, so a card rendered from a
   * reopened conversation reads identically to the one the live turn showed.
   * `evidence_id` stays in the payload because it is the token the answer text
   * cites; it is not what a reader is shown.
   */
  display_label?: string | null;
  source_kind?: string | null;
  source_table?: string | null;
  source_identity?: string | null;
  source_reference?: string | null;
  title?: string | null;
  source_timestamp?: string | null;
  search_generation_id?: number | null;
  search_document_id?: number | null;
  chunk_indexes?: number[];
  score?: number | null;
  metadata?: Record<string, unknown>;
  /** Structured cards only. */
  operation?: string | null;
  value?: unknown;
  unit?: string | null;
  time_range?: TimeRangeSummary | null;
  filters?: SourceFilters | null;
  contributing_count?: number | null;
  representative_records?: Record<string, unknown>[];
  /** Where a listing's page starts; non-zero only on a continuation ("תראה לי עוד"). */
  offset?: number | null;
  /** A listing only: the columns of its table, in reading order. */
  columns?: RecordColumn[] | null;
  /** A breakdown by status only: one group per status word, for the chips under the table. */
  groups?: StatusGroup[] | null;
}

export interface ModelProvenance {
  name?: string | null;
  version?: string | null;
}

export interface TimingsMs {
  planning: number;
  structured: number;
  retrieval: number;
  generation: number;
  total: number;
}

export interface ChatRequest {
  message: string;
  conversation_id?: number | null;
  timezone?: string | null;
}

export interface ChatResponse {
  conversation_id: number;
  message_id: number;
  answer: string;
  route: AssistantRoute;
  status: AnswerStatus;
  sources: AssistantSource[];
  insufficient_evidence: boolean;
  model: ModelProvenance;
  timings_ms: TimingsMs;
  /**
   * How far the records behind the answer are to be believed as the company's: `demo_only` is the
   * development instance whatever its data looks like, `company_unverified` the owner's instance
   * until it is verified. Absent from an older backend; read as `demo_only`, the cautious value.
   */
  data_trust?: "company" | "company_unverified" | "demo_only";
}

export interface ConversationMessage {
  message_id: number;
  role: "user" | "assistant";
  content: string;
  route?: string | null;
  status?: string | null;
  created_at: string;
  insufficient_evidence: boolean;
  sources: AssistantSource[];
}

export interface ConversationResponse {
  conversation_id: number;
  messages: ConversationMessage[];
}

/** A turn as the page holds it, before or after the server has answered. */
export interface ChatTurn {
  key: string;
  role: "user" | "assistant";
  content: string;
  /** When the turn was written, as an ISO timestamp. Shown under a question. */
  createdAt?: string | null;
  route?: AssistantRoute | string | null;
  status?: AnswerStatus | string | null;
  insufficientEvidence?: boolean;
  sources?: AssistantSource[];
  messageId?: number;
  conversationId?: number;
  /** Written in this sitting (not restored from history): it arrives with a movement of its own. */
  fresh?: boolean;
}

export function isStructuredSource(source: AssistantSource): boolean {
  return source.evidence_type === EVIDENCE_STRUCTURED;
}

/**
 * Readiness, reported per component rather than as one flag.
 *
 * The page needs to tell four situations apart that used to render as the
 * same sentence: nobody configured a gateway, no index was ever built, the
 * index belongs to a different embedding model, and the search backend is a
 * hash function that ranks nothing. Only the first is fixed by starting a
 * service.
 *
 * `degraded` is the one worth explaining: the component works, and its output
 * is not fit for the purpose. The deterministic embedding backend answers
 * every call and orders results meaninglessly, so a page that showed it as
 * ready would be agreeing with retrieval that is not retrieval.
 */
export type ReadinessState = "ready" | "degraded" | "not_configured" | "unavailable";

export interface ComponentReadiness {
  name: string;
  state: ReadinessState;
  reason?: string | null;
  detail?: Record<string, unknown>;
}

export interface AIReadiness {
  assistant_ready: boolean;
  database: "ok" | "unavailable";
  reasons: string[];
  components: ComponentReadiness[];
}
