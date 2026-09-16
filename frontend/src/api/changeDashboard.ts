import { useQuery } from "@tanstack/react-query";

import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";

import { apiFetch } from "./client";

/**
 * The redesigned Change dashboard's queries.
 *
 * Every key carries the normalised range **and** the selected team, so
 * changing either is a different cache entry rather than a refetch of the same
 * one. An in-flight response for "all teams" can then never be committed as
 * the answer for "Software".
 *
 * Five of these endpoints are completed-only - `u_state = 3` - and the backend
 * says so in the payload rather than leaving it to a comment here. Nothing in
 * this file filters by lifecycle state: doing it in React would mean the chart
 * and the API disagreed about what they were describing, and only the chart
 * would be wrong.
 */

/**
 * The cache-key namespace for this page's queries - a React Query key root,
 * not a CSS class. It is spelled out here because a project-wide rename of the
 * shared layout class swept it up by accident: nothing visual reads it, but a
 * query namespace named after a stylesheet is a trap for the next reader.
 */
export const CHANGE_DASHBOARD_QUERY_ROOT = "change-dashboard-queries";

export interface LifecycleStatus {
  u_state: number;
  label: string;
  count: number;
}

export interface LifecycleResponse {
  statuses: LifecycleStatus[];
  axis_field: string;
  team: string | null;
}

export interface TeamValueBucket {
  team: string;
  value: number | null;
  contributing_count: number;
}

export interface CompletedTeamAverages {
  teams: TeamValueBucket[];
  unit: string;
  completed_only: boolean;
  completed_u_state: number;
  axis_field: string;
}

export interface TopActivity {
  sys_id: string;
  number: string | null;
  short_description: string | null;
  team: string;
  planned_end: string | null;
  actual_end: string | null;
  delay_seconds: number | null;
  planned_duration_seconds: number | null;
  actual_duration_seconds: number | null;
  percents_exceeded: string | number | null;
}

export interface TopActivitiesResponse {
  activities: TopActivity[];
  completed_only: boolean;
}

export interface TeamTypeCounts {
  team: string;
  counts: Record<string, number>;
  total: number;
}

export interface TypesByTeamResponse {
  labels: string[];
  teams: TeamTypeCounts[];
  completed_only: boolean;
}

function search(range: ResolvedTimeRange, team: string | null): string {
  const params = new URLSearchParams({ ...toQuery(range) } as Record<string, string>);
  // Absent means every team. A `team=all` sentinel would be a second spelling
  // of the default, and the two would eventually disagree.
  if (team) params.set("team", team);
  return params.toString();
}

/**
 * The cache key for one panel's request.
 *
 * `range` is nullable and the key has to say so. A null range means the custom
 * dates do not resolve yet, and while `enabled` correctly stops the request,
 * the key is still built on every render - so reading `from` off null threw,
 * and an invalid date range crashed the dashboard instead of showing the
 * sentence explaining it.
 */
function key(panel: string, range: ResolvedTimeRange | null, team: string | null) {
  return [
    CHANGE_DASHBOARD_QUERY_ROOT,
    panel,
    range ? toQuery(range) : "unresolved",
    team ?? "*",
  ] as const;
}

/**
 * The team names the selector offers.
 *
 * Deliberately not range-scoped, and cached indefinitely by the query key: the
 * selector filters the whole page, so a team whose work all falls outside the
 * current window must still be selectable - otherwise choosing it would be
 * impossible exactly when the user wants to widen the range to find it.
 */
export function useChangeTeams() {
  return useQuery({
    queryKey: [CHANGE_DASHBOARD_QUERY_ROOT, "teams"],
    queryFn: async ({ signal }) => {
      const body = await apiFetch<{ teams: string[] }>("/analytics/changes/teams", { signal });
      return body.teams;
    },
  });
}

function dashboardQuery<T>(panel: string, path: string) {
  return (range: ResolvedTimeRange | null, team: string | null) =>
    useQuery({
      queryKey: key(panel, range, team),
      // A null range means the custom dates are not yet valid. Disabling the
      // query is what keeps an incomplete selection from being sent as a
      // window the user never described.
      enabled: range !== null,
      queryFn: ({ signal }) =>
        apiFetch<T>(`/analytics/changes/${path}?${search(range as ResolvedTimeRange, team)}`, {
          signal,
        }),
    });
}

export const useChangeLifecycle = dashboardQuery<LifecycleResponse>("lifecycle", "lifecycle");

export const useDelayByTeam = dashboardQuery<CompletedTeamAverages>(
  "delay-by-team",
  "completed/delay-by-team",
);

export const useOverrunByTeam = dashboardQuery<CompletedTeamAverages>(
  "overrun-by-team",
  "completed/overrun-by-team",
);

export const useTopDelay = dashboardQuery<TopActivitiesResponse>(
  "top-delay",
  "completed/top-delay",
);

export const useTopOverrun = dashboardQuery<TopActivitiesResponse>(
  "top-overrun",
  "completed/top-overrun",
);

export const useTypesByTeam = dashboardQuery<TypesByTeamResponse>(
  "types-by-team",
  "completed/types-by-team",
);
