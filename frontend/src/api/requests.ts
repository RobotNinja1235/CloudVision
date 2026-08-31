import { useQuery } from "@tanstack/react-query";

import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";
import type {
  OldestOpenRequestsResponse,
  OpenRequestsResponse,
  RequestPriorityResponse,
  RequestSummaryResponse,
  RequestTeamResponse,
  RequestTrendResponse,
  RequestUrgencyResponse,
} from "@/types/requests";

import { apiFetch } from "./client";
import {
  validateOldestOpenRequests,
  validateOpenRequests,
  validateRequestPriorities,
  validateRequestSummary,
  validateRequestTeams,
  validateRequestTrend,
  validateRequestUrgencies,
} from "./requestValidate";

/**
 * Request dashboard queries.
 *
 * Two kinds, and the difference is enforced by the cache key.
 *
 * **Range queries** carry the normalised range in their key, so a range change
 * is a different cache entry and an in-flight response for the old window can
 * never be committed as the new window's data.
 *
 * **Snapshot queries carry no range at all** — not the raw selection, not the
 * normalised form, not the timezone. Changing the global filter must not change
 * a snapshot key, cancel a snapshot request, or trigger a refetch. A snapshot
 * that moved when the date filter moved would be indistinguishable from a range
 * metric, which is the whole confusion the two-section split exists to prevent.
 *
 * Freshness inherits the application defaults in `queryClient.ts` — `retry: 1`,
 * no window-focus refetch, a ten-second stale time. Phase 15 adds no polling
 * and no per-page override.
 */

export const REQUEST_QUERY_ROOT = "request-analytics";

function rangeKey(panel: string, range: ResolvedTimeRange) {
  return [REQUEST_QUERY_ROOT, "range", panel, toQuery(range)] as const;
}

function snapshotKey(panel: string) {
  // Deliberately no range component. See the module docstring.
  return [REQUEST_QUERY_ROOT, "snapshot", panel] as const;
}

function search(range: ResolvedTimeRange): string {
  const query = toQuery(range);
  return new URLSearchParams({
    from: query.from,
    to: query.to,
    timezone: query.timezone,
  }).toString();
}

/**
 * One range panel's query.
 *
 * `enabled` is false while the shared filter has no resolved range — an invalid
 * custom selection produces none — so the page never asks the API about a
 * window the user has not actually described.
 */
function rangeQuery<TResponse>(
  panel: string,
  range: ResolvedTimeRange | null,
  validate: (value: unknown) => TResponse,
) {
  return {
    queryKey: range
      ? rangeKey(panel, range)
      : ([REQUEST_QUERY_ROOT, "range", panel, null] as const),
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/requests/${panel}?${search(range as ResolvedTimeRange)}`,
        { signal },
      );
      // Throwing here fails this query and only this query: the panel shows its
      // error state and offers a retry, and the rest of the page keeps whatever
      // it successfully loaded.
      return validate(body);
    },
    enabled: range !== null,
  };
}

/**
 * One snapshot panel's query.
 *
 * Always enabled, because it does not depend on the filter, and its URL carries
 * no time parameters — the endpoints do not accept any.
 */
function snapshotQuery<TResponse>(
  panel: string,
  path: string,
  validate: (value: unknown) => TResponse,
) {
  return {
    queryKey: snapshotKey(panel),
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(path, { signal });
      return validate(body);
    },
  };
}

export function useRequestSummary(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<RequestSummaryResponse>("summary", range, validateRequestSummary));
}

export function useRequestsByTeam(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<RequestTeamResponse>("by-team", range, validateRequestTeams));
}

export function useRequestsByUrgency(range: ResolvedTimeRange | null) {
  return useQuery(
    rangeQuery<RequestUrgencyResponse>("by-urgency", range, validateRequestUrgencies),
  );
}

export function useRequestsByPriority(range: ResolvedTimeRange | null) {
  return useQuery(
    rangeQuery<RequestPriorityResponse>("by-priority", range, validateRequestPriorities),
  );
}

export function useRequestTrend(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<RequestTrendResponse>("trend", range, validateRequestTrend));
}

export function useOpenRequests() {
  return useQuery(
    snapshotQuery<OpenRequestsResponse>("open", "/analytics/requests/open", validateOpenRequests),
  );
}

export function useOldestOpenRequests(limit = 10) {
  return useQuery({
    // The limit is part of the key because it changes the answer; the selected
    // range is not, because it does not.
    queryKey: [REQUEST_QUERY_ROOT, "snapshot", "open/oldest", limit] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<OldestOpenRequestsResponse> => {
      const body = await apiFetch<unknown>(`/analytics/requests/open/oldest?limit=${limit}`, {
        signal,
      });
      return validateOldestOpenRequests(body);
    },
  });
}
