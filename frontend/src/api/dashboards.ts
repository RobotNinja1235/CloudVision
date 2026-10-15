import { keepPreviousData, useQuery } from "@tanstack/react-query";

import type {
  BoardResponse,
  DurationResponse,
  FalseUrgentResponse,
  NatureResponse,
  RecordDetail,
  ResourceKey,
  ResourceResponse,
  StatusRecordsResponse,
} from "@/types/dashboards";
import type { ResolvedTimeRange } from "@/types/timeRange";
import { toQuery } from "@/types/timeRange";

import { apiFetch } from "./client";
import {
  validateBoard,
  validateDuration,
  validateFalseUrgent,
  validateNature,
  validateRecordDetail,
  validateResource,
  validateStatusRecords,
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

/** What Requests narrows by: all of them, the customers' only, or the supporters' only. */
export type Requester = "all" | "customers" | "supporters";

/** `requester=all` is the absence of the parameter, as "every impact" is. */
function requesterExtra(requester: Requester | undefined): Record<string, string> {
  return requester && requester !== "all" ? { requester } : {};
}

export function useBoard(
  page: DashboardPage,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[] = [],
  requester?: Requester,
) {
  return useQuery(
    panel<BoardResponse>(
      page,
      "board",
      validateBoard,
      range,
      team,
      impacts,
      requesterExtra(requester),
    ),
  );
}

/**
 * One page of the records behind a shape of a page's rail - the dialog's rows.
 *
 * The same range, team, Impact and requester the rail was counted with, and the stage's stored
 * value; `offset` is the page, a multiple of ten. The page being left stays on screen while the
 * next one loads (`keepPreviousData`), so the dialog does not collapse and jump on every arrow.
 */
export function useStatusRecords(
  page: DashboardPage,
  status: string | null,
  offset: number,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[] = [],
  requester?: Requester,
) {
  const base = panel<StatusRecordsResponse>(
    page,
    "status-records",
    validateStatusRecords,
    range,
    team,
    impacts,
    {
      status: status ?? "",
      offset: String(offset),
      limit: String(RECORDS_PAGE),
      ...requesterExtra(requester),
    },
  );
  return useQuery({
    ...base,
    enabled: base.enabled && status !== null,
    placeholderData: keepPreviousData,
  });
}

/** Ten to a page, as the assistant's record tables page. */
export const RECORDS_PAGE = 10;

export function useFalseUrgent(
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[],
) {
  return useQuery(
    panel<FalseUrgentResponse>(
      "incidents",
      "false-urgent",
      validateFalseUrgent,
      range,
      team,
      impacts,
    ),
  );
}

/** The tickets behind the False Urgent card: all of them, or one team's bar (`group`). */
export function useFalseUrgentRecords(
  group: string | null | undefined,
  open: boolean,
  offset: number,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[],
) {
  const base = panel<StatusRecordsResponse>(
    "incidents",
    "false-urgent/records",
    validateStatusRecords,
    range,
    team,
    impacts,
    { ...(group ? { group } : {}), offset: String(offset), limit: String(RECORDS_PAGE) },
  );
  return useQuery({
    ...base,
    enabled: base.enabled && open,
    placeholderData: keepPreviousData,
  });
}

/**
 * The records behind one bar of a chart - or one segment of a stacked bar.
 *
 * `params` names the bar (a team's id, a project's id, a nature) and the panel; the range, team,
 * Impact and requester are the page's own, because the bar was counted with exactly those.
 */
export function useBarRecords(
  page: DashboardPage,
  params: Record<string, string> | null,
  offset: number,
  range: ResolvedTimeRange | null,
  team: Team,
  impacts: readonly string[] = [],
  requester?: Requester,
) {
  const base = panel<StatusRecordsResponse>(
    page,
    "bar-records",
    validateStatusRecords,
    range,
    team,
    impacts,
    {
      ...(params ?? {}),
      offset: String(offset),
      limit: String(RECORDS_PAGE),
      ...requesterExtra(requester),
    },
  );
  return useQuery({
    ...base,
    enabled: base.enabled && params !== null,
    placeholderData: keepPreviousData,
  });
}

/** The completed activities behind one bar of the Activities delay, overrun or type chart. */
export function useChangeBarRecords(
  params: Record<string, string> | null,
  offset: number,
  range: ResolvedTimeRange | null,
  team: Team,
) {
  return useQuery({
    queryKey: [
      DASHBOARD_QUERY_ROOT,
      "changes",
      "completed/bar-records",
      range ? toQuery(range) : null,
      team ?? "",
      params,
      offset,
    ] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<StatusRecordsResponse> => {
      const query = toQuery(range as ResolvedTimeRange);
      const search = new URLSearchParams({
        from: query.from,
        to: query.to,
        timezone: query.timezone,
        offset: String(offset),
        limit: String(RECORDS_PAGE),
        ...(team ? { team } : {}),
        ...(params ?? {}),
      });
      const body = await apiFetch<unknown>(`/analytics/changes/completed/bar-records?${search}`, {
        signal,
      });
      return validateStatusRecords(body);
    },
    enabled: range !== null && params !== null,
    placeholderData: keepPreviousData,
  });
}

/** One ticket, request or problem in full. Not narrowed by any filter: it is one record. */
export function useRecordDetail(page: DashboardPage, sysId: string | null) {
  return useQuery({
    queryKey: [DASHBOARD_QUERY_ROOT, page, "record", sysId] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<RecordDetail> => {
      const body = await apiFetch<unknown>(
        `/analytics/${page}/record/${encodeURIComponent(sysId ?? "")}`,
        { signal },
      );
      return validateRecordDetail(body);
    },
    enabled: sysId !== null,
  });
}

/** The activities behind a shape of the Activities lifecycle strip. */
export function useLifecycleRecords(
  uState: number | null,
  offset: number,
  range: ResolvedTimeRange | null,
  team: Team,
) {
  return useQuery({
    queryKey: [
      DASHBOARD_QUERY_ROOT,
      "changes",
      "lifecycle/records",
      range ? toQuery(range) : null,
      team ?? "",
      uState,
      offset,
    ] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<StatusRecordsResponse> => {
      const query = toQuery(range as ResolvedTimeRange);
      const params = new URLSearchParams({
        from: query.from,
        to: query.to,
        timezone: query.timezone,
        u_state: String(uState),
        offset: String(offset),
        limit: String(RECORDS_PAGE),
        ...(team ? { team } : {}),
      });
      const body = await apiFetch<unknown>(`/analytics/changes/lifecycle/records?${params}`, {
        signal,
      });
      return validateStatusRecords(body);
    },
    enabled: range !== null && uState !== null,
    placeholderData: keepPreviousData,
  });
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
  requester?: Requester,
) {
  return useQuery(
    panel<ResourceResponse>(
      "requests",
      `resources/${resource}`,
      validateResource,
      range,
      team,
      impacts,
      requesterExtra(requester),
    ),
  );
}

export function useProblemNature(range: ResolvedTimeRange | null, team: Team) {
  return useQuery(panel<NatureResponse>("problems", "nature", validateNature, range, team, []));
}
