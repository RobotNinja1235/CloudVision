import { useQuery } from "@tanstack/react-query";

import type {
  ActivitiesResponse,
  ProjectActivity,
  ProjectConfiguration,
  ProjectMessage,
  ProjectMessagesResponse,
} from "@/types/bigProject";

import { apiFetch } from "./client";

/**
 * Big Project queries.
 *
 * Two, one per section, and deliberately independent. A WhatsApp projection
 * that was never imported must not blank the ServiceNow activity list, and a
 * slow activity query must not hold up the message list - so one failing panel
 * is one failing panel, never an empty page.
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

function projectMessage(value: unknown): ProjectMessage {
  if (!isRecord(value)) fail("message entry");
  if (typeof value.is_routine !== "boolean") fail("message.is_routine");

  const related = value.related_change;
  return {
    message_id: num(value.message_id, "message.message_id"),
    occurred_at: nullableStr(value.occurred_at, "message.occurred_at"),
    sender: nullableStr(value.sender, "message.sender"),
    text: str(value.text, "message.text"),
    is_routine: value.is_routine,
    matched_terms: strings(value.matched_terms, "message.matched_terms"),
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
    correlation_count: num(value.correlation_count, "message.correlation_count"),
  };
}

export function validateMessages(body: unknown): ProjectMessagesResponse {
  if (!isRecord(body)) fail("messages body");
  if (typeof body.projection_available !== "boolean") fail("projection_available");
  if (!Array.isArray(body.items)) fail("message items");
  return {
    configuration: configuration(body.configuration),
    items: body.items.map(projectMessage),
    total: num(body.total, "total"),
    limit: num(body.limit, "limit"),
    offset: num(body.offset, "offset"),
    projection_available: body.projection_available,
    // Tolerated as absent, unlike the fields above. An older backend that does
    // not send it should leave the reader with a page that has no sender
    // filter, not a panel that refuses to render.
    senders: body.senders === undefined ? [] : strings(body.senders, "senders"),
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

function messageSearch(
  newestFirst: boolean,
  limit: number,
  offset: number,
  sender: string,
): string {
  const params = new URLSearchParams({
    newest_first: String(newestFirst),
    limit: String(limit),
    offset: String(offset),
  });
  // Encoded rather than interpolated: a sender is a person's name as the export
  // wrote it, and one containing `&`, `#` or a space would otherwise change the
  // query rather than be part of it.
  if (sender) params.set("sender", sender);
  return params.toString();
}

export function useProjectMessages(
  newestFirst: boolean,
  limit: number,
  offset: number,
  sender = "",
) {
  return useQuery({
    queryKey: [BIG_PROJECT_QUERY_ROOT, "messages", newestFirst, limit, offset, sender] as const,
    queryFn: async () =>
      validateMessages(
        await apiFetch<unknown>(
          `/big-project/messages?${messageSearch(newestFirst, limit, offset, sender)}`,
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
