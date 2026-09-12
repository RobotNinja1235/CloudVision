import { useQuery } from "@tanstack/react-query";

import type {
  ActivitiesResponse,
  EvidenceMessage,
  ProjectActivity,
  ProjectConfiguration,
  TimelineEvent,
  TimelineResponse,
} from "@/types/bigProject";

import { apiFetch } from "./client";

/**
 * Big Project queries.
 *
 * Two, one per section, and deliberately independent. A WhatsApp projection
 * that was never imported must not blank the ServiceNow activity list, and a
 * slow activity query must not hold up the timeline - so one failing panel is
 * one failing panel, never an empty page.
 *
 * No time range in either key. The Big Project route is not opted into the
 * shared dashboard filter, and giving it one here would invent a second date
 * contract for a page whose two halves run on different clocks.
 *
 * Responses are shape-checked before they are cached. A malformed body caught
 * during render throws inside React and unmounts the whole page; caught here
 * it fails one panel, which is what the reader can act on.
 */

export const BIG_PROJECT_QUERY_ROOT = "big-project";

/** A response that did not match the contract. Fails one panel, not the page. */
export class BigProjectResponseError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "BigProjectResponseError";
  }
}

function fail(what: string): never {
  throw new BigProjectResponseError(`Malformed Big Project response: ${what}`);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function str(value: unknown, what: string): string {
  if (typeof value !== "string") fail(what);
  return value;
}

function nullableStr(value: unknown, what: string): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "string") fail(what);
  return value;
}

function num(value: unknown, what: string): number {
  // Rejected rather than repaired. A count coerced from a malformed value is a
  // number nobody can trace, and it renders exactly like a real one.
  if (typeof value !== "number" || !Number.isFinite(value)) fail(what);
  return value;
}

function strings(value: unknown, what: string): string[] {
  if (!Array.isArray(value) || value.some((entry) => typeof entry !== "string")) fail(what);
  return value as string[];
}

function configuration(value: unknown): ProjectConfiguration {
  if (!isRecord(value)) fail("configuration");
  return { terms: strings(value.terms, "configuration.terms") };
}

function evidence(value: unknown): EvidenceMessage {
  if (!isRecord(value)) fail("evidence entry");
  if (typeof value.is_low_value !== "boolean") fail("evidence.is_low_value");
  return {
    message_id: num(value.message_id, "evidence.message_id"),
    timestamp: nullableStr(value.timestamp, "evidence.timestamp"),
    text: str(value.text, "evidence.text"),
    is_low_value: value.is_low_value,
    matched_terms: strings(value.matched_terms, "evidence.matched_terms"),
  };
}

function timelineEvent(value: unknown): TimelineEvent {
  if (!isRecord(value)) fail("timeline event");
  const kind = str(value.event_kind, "event_kind");
  if (kind !== "change_backed" && kind !== "whatsapp_only") fail(`event_kind ${kind}`);
  if (!Array.isArray(value.evidence)) fail("event.evidence");

  const related = value.related_change;
  return {
    event_id: str(value.event_id, "event_id"),
    event_kind: kind,
    occurred_at: nullableStr(value.occurred_at, "occurred_at"),
    started_at: nullableStr(value.started_at, "started_at"),
    ended_at: nullableStr(value.ended_at, "ended_at"),
    title: str(value.title, "title"),
    digest: str(value.digest, "digest"),
    digest_kind: str(value.digest_kind, "digest_kind"),
    message_count: num(value.message_count, "message_count"),
    related_change:
      related === null || related === undefined
        ? null
        : isRecord(related)
          ? {
              sys_id: str(related.sys_id, "related_change.sys_id"),
              number: nullableStr(related.number, "related_change.number"),
              short_description: nullableStr(
                related.short_description,
                "related_change.short_description",
              ),
            }
          : fail("related_change"),
    evidence: value.evidence.map(evidence),
  };
}

export function validateTimeline(body: unknown): TimelineResponse {
  if (!isRecord(body)) fail("timeline body");
  if (typeof body.projection_available !== "boolean") fail("projection_available");
  if (!Array.isArray(body.items)) fail("timeline items");
  return {
    configuration: configuration(body.configuration),
    items: body.items.map(timelineEvent),
    total: num(body.total, "total"),
    limit: num(body.limit, "limit"),
    offset: num(body.offset, "offset"),
    projection_available: body.projection_available,
  };
}

function activity(value: unknown): ProjectActivity {
  if (!isRecord(value)) fail("activity");
  return {
    sys_id: str(value.sys_id, "activity.sys_id"),
    number: nullableStr(value.number, "activity.number"),
    short_description: nullableStr(value.short_description, "activity.short_description"),
    team: str(value.team, "activity.team"),
    service: str(value.service, "activity.service"),
    planned_start: nullableStr(value.planned_start, "activity.planned_start"),
    planned_end: nullableStr(value.planned_end, "activity.planned_end"),
    u_state:
      value.u_state === null || value.u_state === undefined
        ? null
        : num(value.u_state, "activity.u_state"),
    state_label: str(value.state_label, "activity.state_label"),
    change_type: str(value.change_type, "activity.change_type"),
    matched_terms: strings(value.matched_terms, "activity.matched_terms"),
  };
}

export function validateActivities(body: unknown): ActivitiesResponse {
  if (!isRecord(body)) fail("activities body");
  if (!Array.isArray(body.items)) fail("activity items");
  return {
    configuration: configuration(body.configuration),
    items: body.items.map(activity),
    total: num(body.total, "total"),
    limit: num(body.limit, "limit"),
    offset: num(body.offset, "offset"),
    teams: strings(body.teams, "teams"),
    services: strings(body.services, "services"),
  };
}

export interface ActivityFilters {
  search: string;
  team: string;
  service: string;
  offset: number;
}

function activitySearch(filters: ActivityFilters, limit: number): string {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(filters.offset),
  });
  if (filters.search.trim()) params.set("search", filters.search.trim());
  if (filters.team) params.set("team", filters.team);
  if (filters.service) params.set("service", filters.service);
  return params.toString();
}

export function useProjectTimeline(newestFirst: boolean, limit: number, offset: number) {
  return useQuery({
    queryKey: [BIG_PROJECT_QUERY_ROOT, "timeline", newestFirst, limit, offset] as const,
    queryFn: async () =>
      validateTimeline(
        await apiFetch<unknown>(
          `/big-project/timeline?newest_first=${newestFirst}&limit=${limit}&offset=${offset}`,
        ),
      ),
  });
}

export function useProjectActivities(filters: ActivityFilters, limit: number) {
  return useQuery({
    queryKey: [BIG_PROJECT_QUERY_ROOT, "activities", filters, limit] as const,
    queryFn: async () =>
      validateActivities(
        await apiFetch<unknown>(`/big-project/activities?${activitySearch(filters, limit)}`),
      ),
  });
}
