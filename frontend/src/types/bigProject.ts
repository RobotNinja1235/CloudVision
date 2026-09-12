/**
 * What the Big Project API returns, and the vocabulary the page reads it with.
 *
 * The one distinction worth stating in the types themselves is `event_kind`.
 * A `change_backed` event is a ServiceNow Change that WhatsApp discussed; a
 * `whatsapp_only` event is a discussion no accepted correlation points at a
 * qualifying Change. There is deliberately no third kind - a conversation
 * correlated to two Changes stays `whatsapp_only`, because picking one would
 * be resolving an ambiguity Phase 09 declined to resolve.
 */

export type EventKind = "change_backed" | "whatsapp_only";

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

export interface EvidenceMessage {
  /** Canonical message identity. Never an import occurrence. */
  message_id: number;
  timestamp: string | null;
  text: string;
  /** Documented boilerplate: kept as evidence, never a milestone on its own. */
  is_low_value: boolean;
  matched_terms: string[];
}

export interface TimelineEvent {
  event_id: string;
  event_kind: EventKind;
  occurred_at: string | null;
  started_at: string | null;
  ended_at: string | null;
  title: string;
  digest: string;
  /** `deterministic` - a source-backed excerpt, never model-generated. */
  digest_kind: string;
  /** Distinct canonical messages behind the event, not occurrences. */
  message_count: number;
  related_change: RelatedChangeRef | null;
  evidence: EvidenceMessage[];
}

export interface TimelineResponse {
  configuration: ProjectConfiguration;
  items: TimelineEvent[];
  /** Size of the qualifying population, which may exceed `items`. */
  total: number;
  limit: number;
  offset: number;
  /** False when no export has been imported - a different fact from "no events". */
  projection_available: boolean;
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
}

/** The axis each section runs on, said out loud because they are different. */
export const TIMELINE_AXIS_LABEL = "לפי מועד הדיון ב-WhatsApp";
export const ACTIVITIES_AXIS_LABEL = "לפי מועד ההתחלה המתוכנן";
