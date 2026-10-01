import { useQuery } from "@tanstack/react-query";

import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";
import type {
  OldestOpenRequestsResponse,
  OpenRequestsResponse,
  RequestLifecycleResponse,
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
  validateRequestLifecycle,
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
 * **Both carry the selected team**, and it is part of the key for the same
 * reason the range is: "all teams" and one team are different questions, so an
 * answer to one can never be committed as the answer to the other. A team
 * narrows who is counted. It is not a time parameter, which is why a snapshot
 * may take one and still must not take a range.
 *
 * Freshness inherits the application defaults in `queryClient.ts` — `retry: 1`,
 * no window-focus refetch, a ten-second stale time. Phase 15 adds no polling
 * and no per-page override.
 */

export const REQUEST_QUERY_ROOT = "request-analytics";

/** `null` and the empty string are the one spelling of "every team". */
type Team = string | null | undefined;

type Extra = Record<string, string>;

function rangeKey(panel: string, range: ResolvedTimeRange, team: Team) {
  return [REQUEST_QUERY_ROOT, "range", panel, toQuery(range), team ?? ""] as const;
}

function snapshotKey(panel: string, team: Team) {
  // Deliberately no range component. See the module docstring.
  return [REQUEST_QUERY_ROOT, "snapshot", panel, team ?? ""] as const;
}

function teamParams(team: Team): Extra {
  return team ? { team } : {};
}

function search(range: ResolvedTimeRange, team: Team): string {
  const query = toQuery(range);
  return new URLSearchParams({
    from: query.from,
    to: query.to,
    timezone: query.timezone,
    ...teamParams(team),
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
  team: Team = null,
) {
  return {
    queryKey: range
      ? rangeKey(panel, range, team)
      : ([REQUEST_QUERY_ROOT, "range", panel, null, team ?? ""] as const),
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/requests/${panel}?${search(range as ResolvedTimeRange, team)}`,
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
 * no time parameters — the endpoints do not accept any. A team is the one
 * parameter it may carry.
 */
function snapshotQuery<TResponse>(
  panel: string,
  path: string,
  validate: (value: unknown) => TResponse,
  team: Team = null,
  extra: Extra = {},
) {
  const parameters = new URLSearchParams({ ...teamParams(team), ...extra }).toString();
  return {
    queryKey: [...snapshotKey(panel, team), extra] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(parameters ? `${path}?${parameters}` : path, { signal });
      return validate(body);
    },
  };
}

export function useRequestSummary(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(
    rangeQuery<RequestSummaryResponse>("summary", range, validateRequestSummary, team),
  );
}

export function useRequestsByTeam(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(rangeQuery<RequestTeamResponse>("by-team", range, validateRequestTeams, team));
}

export function useRequestsByUrgency(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(
    rangeQuery<RequestUrgencyResponse>("by-urgency", range, validateRequestUrgencies, team),
  );
}

export function useRequestsByPriority(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(
    rangeQuery<RequestPriorityResponse>("by-priority", range, validateRequestPriorities, team),
  );
}

export function useRequestTrend(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(rangeQuery<RequestTrendResponse>("trend", range, validateRequestTrend, team));
}

/** The period's arrivals, by the raw state each carries now. */
export function useRequestLifecycle(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(
    rangeQuery<RequestLifecycleResponse>("lifecycle", range, validateRequestLifecycle, team),
  );
}

export function useOpenRequests(team: Team = null) {
  return useQuery(
    snapshotQuery<OpenRequestsResponse>(
      "open",
      "/analytics/requests/open",
      validateOpenRequests,
      team,
    ),
  );
}

export function useOldestOpenRequests(limit = 10, team: Team = null) {
  return useQuery(
    // The limit and the team are part of the key because they change the answer;
    // the selected range is not, because it does not.
    snapshotQuery<OldestOpenRequestsResponse>(
      "open/oldest",
      "/analytics/requests/open/oldest",
      validateOldestOpenRequests,
      team,
      { limit: String(limit) },
    ),
  );
}
