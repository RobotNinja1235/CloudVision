import { useQuery } from "@tanstack/react-query";

import type {
  ActivitiesResponse,
  ActivitySort,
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
 * Both sections read the one shared dashboard range, each against its own
 * clock: the server places a message by when it was sent and a Change by its
 * planned start, as the Activities dashboard does. The window travels as the
 * shared contract's half-open instants (`from` inclusive, `to` exclusive) and is
 * part of each section's query key.
 *
 * The activity table sorts on the server, by any of its columns, because it is
 * paged; the sort is part of the query key and so is the page it applies to.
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
    // Tolerated as absent, like the senders above: an older backend that does
    // not send it should leave the page without an undated note, not a panel
    // that refuses to render.
    undated_count: body.undated_count === undefined ? 0 : num(body.undated_count, "undated_count"),
  };
}

/**
 * A window as instants.
 *
 * `from` is inclusive and `to` exclusive, both ISO-8601 with an offset, and
 * either may be absent: "since the first" and "until the cutover" are questions
 * with one end. An empty window is no date filter at all.
 */
export interface DateWindow {
  from?: string;
  to?: string;
}

function windowParams(params: URLSearchParams, window: DateWindow): void {
  if (window.from) params.set("from", window.from);
  if (window.to) params.set("to", window.to);
}

export interface ActivityFilters {
  search: string;
  team: string;
  service: string;
  /** The column the table is sorted by, or null for the server's default order. */
  sort: ActivitySort | null;
  offset: number;
}

function activitySearch(filters: ActivityFilters, limit: number, window: DateWindow): string {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(filters.offset),
  });
  if (filters.search.trim()) params.set("search", filters.search.trim());
  if (filters.team) params.set("team", filters.team);
  if (filters.service) params.set("service", filters.service);
  if (filters.sort) {
    params.set("sort", filters.sort.key);
    params.set("direction", filters.sort.direction);
  }
  windowParams(params, window);
  return params.toString();
}

export interface MessageQuery {
  newestFirst: boolean;
  limit: number;
  offset: number;
  sender: string;
  search: string;
  window: DateWindow;
  /** False while the reader's own dates contradict each other: nothing is asked. */
  enabled: boolean;
}

function messageSearch(query: MessageQuery): string {
  const params = new URLSearchParams({
    newest_first: String(query.newestFirst),
    limit: String(query.limit),
    offset: String(query.offset),
  });
  // Encoded rather than interpolated: a sender is a person's name as the export
  // wrote it, and one containing `&`, `#` or a space would otherwise change the
  // query rather than be part of it. The same holds for free text.
  if (query.sender) params.set("sender", query.sender);
  if (query.search.trim()) params.set("search", query.search.trim());
  windowParams(params, query.window);
  return params.toString();
}

export function useProjectMessages(query: MessageQuery) {
  return useQuery({
    queryKey: [
      BIG_PROJECT_QUERY_ROOT,
      "messages",
      query.newestFirst,
      query.limit,
      query.offset,
      query.sender,
      query.search.trim(),
      query.window.from ?? "",
      query.window.to ?? "",
    ] as const,
    queryFn: async () =>
      validateMessages(await apiFetch<unknown>(`/big-project/messages?${messageSearch(query)}`)),
    enabled: query.enabled,
  });
}

export function useProjectActivities(
  filters: ActivityFilters,
  limit: number,
  window: DateWindow = {},
  enabled = true,
) {
  return useQuery({
    queryKey: [
      BIG_PROJECT_QUERY_ROOT,
      "activities",
      filters,
      limit,
      window.from ?? "",
      window.to ?? "",
    ] as const,
    queryFn: async () =>
      validateActivities(
        await apiFetch<unknown>(
          `/big-project/activities?${activitySearch(filters, limit, window)}`,
        ),
      ),
    enabled,
  });
}
