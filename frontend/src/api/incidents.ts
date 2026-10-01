import { useQuery } from "@tanstack/react-query";

import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";
import type {
  IncidentLifecycleResponse,
  IncidentPriorityResponse,
  IncidentSummaryResponse,
  IncidentTeamResponse,
  IncidentTrendResponse,
  LongestResolvedResponse,
  OldestOpenResponse,
  OpenIncidentsResponse,
} from "@/types/incidents";

import { apiFetch } from "./client";
import {
  validateIncidentLifecycle,
  validateIncidentPriorities,
  validateIncidentSummary,
  validateIncidentTeams,
  validateIncidentTrend,
  validateLongestResolved,
  validateOldestOpen,
  validateOpenIncidents,
} from "./incidentValidate";

/**
 * Incident dashboard queries.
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
 * no window-focus refetch, a ten-second stale time. Phase 14 adds no polling
 * and no per-page override; a dashboard that silently re-queries forever is a
 * load source nobody asked for.
 */

export const INCIDENT_QUERY_ROOT = "incident-analytics";

/** `null` and the empty string are the one spelling of "every team". */
type Team = string | null | undefined;

function rangeKey(panel: string, range: ResolvedTimeRange, team: Team, extra: Extra) {
  return [INCIDENT_QUERY_ROOT, "range", panel, toQuery(range), team ?? "", extra] as const;
}

function snapshotKey(panel: string, team: Team) {
  // Deliberately no range component. See the module docstring.
  return [INCIDENT_QUERY_ROOT, "snapshot", panel, team ?? ""] as const;
}

type Extra = Record<string, string>;

function teamParams(team: Team): Extra {
  return team ? { team } : {};
}

function search(range: ResolvedTimeRange, team: Team, extra: Extra): string {
  const query = toQuery(range);
  return new URLSearchParams({
    from: query.from,
    to: query.to,
    timezone: query.timezone,
    ...teamParams(team),
    ...extra,
  }).toString();
}

/**
 * One range panel's query.
 *
 * `enabled` is false while the shared filter has no resolved range — an
 * invalid custom selection produces none — so the page never asks the API
 * about a window the user has not actually described.
 */
function rangeQuery<TResponse>(
  panel: string,
  range: ResolvedTimeRange | null,
  validate: (value: unknown) => TResponse,
  team: Team = null,
  extra: Extra = {},
) {
  return {
    queryKey: range
      ? rangeKey(panel, range, team, extra)
      : ([INCIDENT_QUERY_ROOT, "range", panel, null, team ?? "", extra] as const),
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/incidents/${panel}?${search(range as ResolvedTimeRange, team, extra)}`,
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

export function useIncidentSummary(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(
    rangeQuery<IncidentSummaryResponse>("summary", range, validateIncidentSummary, team),
  );
}

export function useIncidentsByTeam(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(rangeQuery<IncidentTeamResponse>("by-team", range, validateIncidentTeams, team));
}

export function useIncidentsByPriority(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(
    rangeQuery<IncidentPriorityResponse>("by-priority", range, validateIncidentPriorities, team),
  );
}

export function useIncidentTrend(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(rangeQuery<IncidentTrendResponse>("trend", range, validateIncidentTrend, team));
}

/** The period's arrivals, by the state each ended up in. */
export function useIncidentLifecycle(range: ResolvedTimeRange | null, team: Team = null) {
  return useQuery(
    rangeQuery<IncidentLifecycleResponse>("lifecycle", range, validateIncidentLifecycle, team),
  );
}

/**
 * The incidents resolved in the range that took longest.
 *
 * A range query on the *resolution* axis - the population the resolved count and
 * the average use - so it is a different population from the arrival panels and
 * the response says so.
 */
export function useLongestResolvedIncidents(
  range: ResolvedTimeRange | null,
  team: Team = null,
  limit = 5,
) {
  return useQuery(
    rangeQuery<LongestResolvedResponse>("resolved/longest", range, validateLongestResolved, team, {
      limit: String(limit),
    }),
  );
}

export function useOpenIncidents(team: Team = null) {
  return useQuery(
    snapshotQuery<OpenIncidentsResponse>(
      "open",
      "/analytics/incidents/open",
      validateOpenIncidents,
      team,
    ),
  );
}

export function useOldestOpenIncidents(limit = 10, team: Team = null) {
  return useQuery(
    // The limit and the team are part of the key because they change the answer;
    // the selected range is not, because it does not.
    snapshotQuery<OldestOpenResponse>(
      "open/oldest",
      "/analytics/incidents/open/oldest",
      validateOldestOpen,
      team,
      { limit: String(limit) },
    ),
  );
}
