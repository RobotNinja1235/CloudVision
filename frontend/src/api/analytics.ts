import { useQuery } from "@tanstack/react-query";

import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";
import type {
  LongestDelayedResponse,
  SummaryResponse,
  TeamMetricsResponse,
  TrendResponse,
  TypeCountsResponse,
  VolumeResponse,
} from "@/types/analytics";

import { apiFetch } from "./client";
import {
  validateLongestDelayed,
  validateSummary,
  validateTeamMetrics,
  validateTrend,
  validateTypeCounts,
  validateVolume,
} from "./validate";

/**
 * Change Activity dashboard queries.
 *
 * Every key carries the **normalised range**, not the preset name. That is
 * what makes a range change a different query rather than a refetch of the
 * same one: an in-flight response for the old window can never be committed as
 * the new window's data, because it belongs to a different cache entry.
 *
 * Each query also forwards the `AbortSignal` TanStack Query provides, so a
 * superseded request is actually cancelled rather than merely ignored on
 * arrival.
 *
 * Every response passes a runtime shape check before it is cached. The typed
 * interfaces are erased at build time, so this is the only place a malformed
 * payload can be stopped - and it has to be stopped here, because a shape
 * error discovered during render throws inside React and unmounts the whole
 * page rather than the one panel at fault.
 */

export const ANALYTICS_QUERY_ROOT = "analytics";

function key(panel: string, range: ResolvedTimeRange) {
  return [ANALYTICS_QUERY_ROOT, "changes", panel, toQuery(range)] as const;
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
 * One panel's query.
 *
 * `enabled` is false while the shared filter has no resolved range - an
 * invalid custom selection produces none - so the page never asks the API
 * about a window the user has not actually described.
 */
function panelQuery<TResponse>(
  panel: string,
  range: ResolvedTimeRange | null,
  validate: (value: unknown) => TResponse,
) {
  return {
    queryKey: range ? key(panel, range) : [ANALYTICS_QUERY_ROOT, "changes", panel, null],
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/changes/${panel}?${search(range as ResolvedTimeRange)}`,
        { signal },
      );
      // Throwing here fails this query and only this query: the panel shows
      // its error state and offers a retry, and the rest of the page keeps
      // whatever it successfully loaded.
      return validate(body);
    },
    enabled: range !== null,
  };
}

export function useChangeSummary(range: ResolvedTimeRange | null) {
  return useQuery(panelQuery<SummaryResponse>("summary", range, validateSummary));
}

export function useChangeTeamMetrics(range: ResolvedTimeRange | null) {
  return useQuery(panelQuery<TeamMetricsResponse>("by-team", range, validateTeamMetrics));
}

export function useChangeTypeCounts(range: ResolvedTimeRange | null) {
  return useQuery(panelQuery<TypeCountsResponse>("by-type", range, validateTypeCounts));
}

export function useChangeVolume(range: ResolvedTimeRange | null) {
  return useQuery(panelQuery<VolumeResponse>("volume", range, validateVolume));
}

export function useChangeTrend(range: ResolvedTimeRange | null) {
  return useQuery(panelQuery<TrendResponse>("trend", range, validateTrend));
}

export function useLongestDelayed(range: ResolvedTimeRange | null, limit = 10) {
  return useQuery({
    queryKey: range
      ? ([ANALYTICS_QUERY_ROOT, "changes", "longest-delayed", toQuery(range), limit] as const)
      : ([ANALYTICS_QUERY_ROOT, "changes", "longest-delayed", null, limit] as const),
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<LongestDelayedResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/changes/longest-delayed?${search(range as ResolvedTimeRange, {
          limit: String(limit),
        })}`,
        { signal },
      );
      return validateLongestDelayed(body);
    },
    enabled: range !== null,
  });
}
