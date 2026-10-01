import { useQuery } from "@tanstack/react-query";

import type { DciHistoryResponse, DciPairDetailResponse, DciTopologyResponse } from "@/types/dci";
import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";

import { ApiError, apiFetch } from "./client";
import { validateDciHistory, validateDciPairDetail, validateDciTopology } from "./dciValidate";

/**
 * DCI queries: two about *now* and one about a range.
 *
 * **The current-state keys carry no range.** Topology and pair detail describe
 * the latest accepted publication, and changing the history range must neither
 * refetch nor re-key them - a topology that moved with the date filter would
 * read as a past snapshot, which it is not.
 *
 * **Every key carries what makes its answer different.** The pair id is in the
 * pair-detail key and the range and scope are in the history key, so a response
 * for pair A that lands after the reader has moved to pair B is filed under A
 * and never shown as B. No query here keeps its previous data as a placeholder
 * for the same reason: B's drawer showing A's lines while B loads would be a
 * wrong answer with a right title.
 *
 * **Polling is one timer per query**, owned by the query client. The current
 * state refreshes every minute - the scheduler publishes every five, and a
 * minute is how long a newly stale line can go on looking fresh. History
 * changes only at its trailing edge, so it refreshes every five minutes.
 */

export const DCI_QUERY_ROOT = "dci";
export const DCI_CURRENT_REFRESH_MS = 60_000;
export const DCI_HISTORY_REFRESH_MS = 300_000;

/**
 * The longest history range the API serves, in local calendar days.
 *
 * Mirrors `MAX_HISTORY_DAYS` in `app/services/dci/read.py` for the message the
 * page shows. It is never used to decide anything: the server refuses a longer
 * range with 422, and the page reacts to that refusal.
 */
export const DCI_MAX_HISTORY_DAYS = 93;

export const dciTopologyKey = [DCI_QUERY_ROOT, "topology"] as const;

export function dciPairKey(pairId: string | null) {
  return [DCI_QUERY_ROOT, "pair", pairId] as const;
}

export function dciHistoryKey(range: ResolvedTimeRange | null, pairId: string | null) {
  return [DCI_QUERY_ROOT, "history", range ? toQuery(range) : null, pairId] as const;
}

/**
 * Retry once, and only what might be transient: a 5xx, or a request that never
 * reached the server. A 4xx is an answer - asking again changes nothing - and a
 * response that failed validation is not fixed by being fetched a second later.
 * The next poll asks again either way.
 */
function retryTransient(failureCount: number, error: unknown): boolean {
  const transient =
    (error instanceof ApiError && error.status >= 500) || error instanceof TypeError;
  return transient && failureCount < 1;
}

export function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/** The server refused the range as longer than it serves. */
export function isRangeTooLong(error: unknown): boolean {
  return error instanceof ApiError && error.status === 422;
}

export function useDciTopology() {
  return useQuery({
    queryKey: dciTopologyKey,
    queryFn: async ({ signal }): Promise<DciTopologyResponse> =>
      validateDciTopology(await apiFetch<unknown>("/dci/topology", { signal })),
    refetchInterval: DCI_CURRENT_REFRESH_MS,
    retry: retryTransient,
  });
}

export function useDciPairDetail(pairId: string | null) {
  return useQuery({
    queryKey: dciPairKey(pairId),
    queryFn: async ({ signal }): Promise<DciPairDetailResponse> =>
      validateDciPairDetail(
        await apiFetch<unknown>(`/dci/pairs/${encodeURIComponent(pairId as string)}`, { signal }),
      ),
    enabled: pairId !== null,
    refetchInterval: DCI_CURRENT_REFRESH_MS,
    retry: retryTransient,
  });
}

export function useDciHistory(range: ResolvedTimeRange | null, pairId: string | null) {
  return useQuery({
    queryKey: dciHistoryKey(range, pairId),
    queryFn: async ({ signal }): Promise<DciHistoryResponse> => {
      const query = toQuery(range as ResolvedTimeRange);
      const params = new URLSearchParams({
        from: query.from,
        to: query.to,
        timezone: query.timezone,
      });
      if (pairId !== null) params.set("pair", pairId);
      return validateDciHistory(await apiFetch<unknown>(`/dci/history?${params}`, { signal }));
    },
    // No request for a window the user has not finished describing.
    enabled: range !== null,
    refetchInterval: DCI_HISTORY_REFRESH_MS,
    retry: retryTransient,
  });
}
