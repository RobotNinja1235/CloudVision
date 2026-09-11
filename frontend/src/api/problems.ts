import { useQuery } from "@tanstack/react-query";

import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";
import type {
  Narrowing,
  LongestOpenResponse,
  LongestResolutionResponse,
  ProblemDetailResponse,
  ProblemRecordsResponse,
  ProblemServiceResponse,
  ProblemStateResponse,
  ProblemSummaryResponse,
  ProblemTeamResponse,
  ProblemTrendResponse,
} from "@/types/problems";
import { ANY_VALUE, narrowingKey } from "@/types/problems";

import { apiFetch } from "./client";
import {
  validateLongestOpen,
  validateLongestResolution,
  validateProblemDetail,
  validateProblemRecords,
  validateProblemServices,
  validateProblemStates,
  validateProblemSummary,
  validateProblemTeams,
  validateProblemTrend,
} from "./problemValidate";

/**
 * Problem dashboard queries.
 *
 * Three kinds, and the difference is enforced by the cache key.
 *
 * **Range queries** carry the normalised range in their key, so a range change
 * is a different cache entry and an in-flight response for the old window can
 * never be committed as the new window's data.
 *
 * **The snapshot query carries no range at all** — not the raw selection, not
 * the normalised form, not the timezone. Changing the global filter must not
 * change its key, cancel its request, or trigger a refetch. A snapshot that
 * moved when the date filter moved would be indistinguishable from a range
 * metric, which is the whole confusion the two-section split prevents.
 *
 * **The detail query** is keyed by the record, and is only enabled once a
 * record has been chosen — the endpoint answers about one problem and there is
 * no such thing as asking it about none.
 *
 * Freshness inherits the application defaults in `queryClient.ts`. This page
 * adds no polling: a dashboard that silently re-queries forever is a load
 * source nobody asked for.
 */

export const PROBLEM_QUERY_ROOT = "problem-analytics";

function rangeKey(panel: string, range: ResolvedTimeRange) {
  return [PROBLEM_QUERY_ROOT, "range", panel, toQuery(range)] as const;
}

function search(range: ResolvedTimeRange, extra: Record<string, string> = {}): string {
  const query = toQuery(range);
  return new URLSearchParams({
    from: query.from,
    to: query.to,
    timezone: query.timezone,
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
  extra: Record<string, string> = {},
) {
  return {
    queryKey: range
      ? ([...rangeKey(panel, range), extra] as const)
      : ([PROBLEM_QUERY_ROOT, "range", panel, null] as const),
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/problems/${panel}?${search(range as ResolvedTimeRange, extra)}`,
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

export function useProblemSummary(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<ProblemSummaryResponse>("summary", range, validateProblemSummary));
}

export function useProblemTrend(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<ProblemTrendResponse>("trend", range, validateProblemTrend));
}

export function useProblemsByState(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<ProblemStateResponse>("by-state", range, validateProblemStates));
}

export function useProblemsByTeam(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<ProblemTeamResponse>("by-team", range, validateProblemTeams));
}

export function useProblemsByService(range: ResolvedTimeRange | null) {
  return useQuery(rangeQuery<ProblemServiceResponse>("by-service", range, validateProblemServices));
}

export function useLongestResolutions(range: ResolvedTimeRange | null, limit = 5) {
  return useQuery(
    rangeQuery<LongestResolutionResponse>("resolution/longest", range, validateLongestResolution, {
      limit: String(limit),
    }),
  );
}

/**
 * The longest-standing open problems.
 *
 * Deliberately no range component in the key. See the module docstring: the
 * endpoint accepts no time parameters, and this must not refetch when the
 * filter moves.
 */
export function useLongestOpenProblems(limit = 10) {
  return useQuery({
    // The limit is part of the key because it changes the answer; the selected
    // range is not, because it does not.
    queryKey: [PROBLEM_QUERY_ROOT, "snapshot", "open/longest", limit] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<LongestOpenResponse> => {
      const body = await apiFetch<unknown>(`/analytics/problems/open/longest?limit=${limit}`, {
        signal,
      });
      return validateLongestOpen(body);
    },
  });
}

/**
 * The records behind one chart value.
 *
 * The drill-down. Enabled only once a dimension has been chosen, so opening
 * the page does not fetch a list nobody asked to see.
 */
export interface RecordSelection {
  state: Narrowing;
  team: Narrowing;
  service: Narrowing;
}

/**
 * One dimension as request parameters.
 *
 * The NULL bucket sends a flag rather than omitting the value, because
 * omitting it is how the caller says "do not filter on this at all" - and
 * conflating the two is the whole of CV-16-001.
 *
 * The two parameter names are passed in rather than derived from one another:
 * the API spells the value `team_id` and the flag `team_null`, and a rule that
 * appended `_null` to the value name would ask for `team_id_null`, which the
 * endpoint does not declare and therefore silently ignores - leaving the
 * request unfiltered, which is the exact bug this is here to prevent.
 */
function narrowingParams(
  valueName: string,
  nullName: string,
  chosen: Narrowing,
): Record<string, string> {
  if (chosen.kind === "any") return {};
  if (chosen.kind === "null") return { [nullName]: "true" };
  return { [valueName]: chosen.value };
}

export function useProblemRecords(
  range: ResolvedTimeRange | null,
  selection: RecordSelection | null,
  limit = 10,
) {
  const chosen = selection ?? { state: ANY_VALUE, team: ANY_VALUE, service: ANY_VALUE };
  const extra: Record<string, string> = {
    limit: String(limit),
    ...narrowingParams("state", "state_null", chosen.state),
    ...narrowingParams("team_id", "team_null", chosen.team),
    ...narrowingParams("service_id", "service_null", chosen.service),
  };

  const query = rangeQuery<ProblemRecordsResponse>("records", range, validateProblemRecords, extra);
  return useQuery({
    ...query,
    // The three states are three different questions, so they are three
    // different cache entries. Without the tokens, opening "no team" after
    // "all teams" would be served the previous answer.
    queryKey: [
      ...query.queryKey,
      narrowingKey(chosen.state),
      narrowingKey(chosen.team),
      narrowingKey(chosen.service),
    ] as const,
    enabled: query.enabled && selection !== null,
  });
}

/** One problem in full, with its correlated WhatsApp messages. */
export function useProblemDetail(sysId: string | null) {
  return useQuery({
    queryKey: [PROBLEM_QUERY_ROOT, "detail", sysId] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<ProblemDetailResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/problems/${encodeURIComponent(sysId as string)}`,
        { signal },
      );
      return validateProblemDetail(body);
    },
    enabled: sysId !== null,
  });
}
