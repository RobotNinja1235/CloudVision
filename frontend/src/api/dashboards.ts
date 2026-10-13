import { useQuery } from "@tanstack/react-query";

import type {
  BoardResponse,
  DurationResponse,
  NatureResponse,
  ResourceKey,
  ResourceResponse,
} from "@/types/dashboards";
import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";

import { apiFetch } from "./client";
import {
  validateBoard,
  validateDuration,
  validateNature,
  validateResource,
} from "./dashboardValidate";

/**
 * The Tickets, Requests and Problems dashboards' queries.
 *
 * One request per panel, so the page loads panel by panel: a slow query cannot hold up the rest
 * and a failure blanks one card, not the page.
 *
 * Every query carries the range, the team and the Impact selection in its **cache key**, for the
 * reason the range is there: "all teams" and one team are different questions, so an answer to one
 * can never be committed as the answer to the other, and a response still in flight for the old
 * filter cannot land as the new filter's data. A page with no Impact filter passes an empty
 * selection, which is also what "every level" is - an absent parameter, not a sentinel.
 *
 * Freshness is the application default in `queryClient.ts`; none of these polls.
 */

export const DASHBOARD_QUERY_ROOT = "dashboards";

export type DashboardPage = "incidents" | "requests" | "problems";

type Team = string | null | undefined;

function search(
  range: ResolvedTimeRange,
  team: Team,
  impacts: readonly string[],
  extra: Record<string, string>,
): string {
  const query = toQuery(range);
  const params = new URLSearchParams({
    from: query.from,
    to: query.to,
    timezone: query.timezone,
    ...(team ? { team } : {}),
    ...extra,
  });
  for (const impact of impacts) params.append("impact", impact);
  return params.toString();
}

function panel<TResponse>(
  page: DashboardPage,
  path: string,
  validate: (value: unknown) => TResponse,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[],
  extra: Record<string, string> = {},
) {
  return {
    queryKey: [
      DASHBOARD_QUERY_ROOT,
      page,
      path,
      range ? toQuery(range) : null,
      team ?? "",
      [...impacts],
      extra,
    ] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TResponse> => {
      const body = await apiFetch<unknown>(
        `/analytics/${page}/${path}?${search(range as ResolvedTimeRange, team, impacts, extra)}`,
        { signal },
      );
      // Throwing here fails this query and only this query.
      return validate(body);
    },
    // An invalid custom selection resolves to no range; the page does not ask about a window
    // the user has not described.
    enabled: range !== null,
  };
}

export function useBoard(
  page: DashboardPage,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[] = [],
) {
  return useQuery(panel<BoardResponse>(page, "board", validateBoard, range, team, impacts));
}

export type TicketDurationPanel = "first-response" | "handling-duration";

export function useTicketDuration(
  panelName: TicketDurationPanel,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[],
) {
  return useQuery(
    panel<DurationResponse>("incidents", panelName, validateDuration, range, team, impacts),
  );
}

export type ProblemDurationPanel = "resolution-duration" | "investigation-duration";

export function useProblemDuration(
  panelName: ProblemDurationPanel,
  range: ResolvedTimeRange | null,
  team: Team,
) {
  return useQuery(
    panel<DurationResponse>("problems", panelName, validateDuration, range, team, []),
  );
}

export function useRequestResource(
  resource: ResourceKey,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[],
) {
  return useQuery(
    panel<ResourceResponse>(
      "requests",
      `resources/${resource}`,
      validateResource,
      range,
      team,
      impacts,
    ),
  );
}

export function useProblemNature(range: ResolvedTimeRange | null, team: Team) {
  return useQuery(panel<NatureResponse>("problems", "nature", validateNature, range, team, []));
}
