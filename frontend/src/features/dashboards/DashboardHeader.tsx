import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import { StatsTeamFilter } from "@/features/statistics/StatsTeamFilter";
import type { StatisticsSource } from "@/features/statistics/serviceNowTables";
import {
  STATISTICS_SOURCE_LABELS,
  buildStatisticsTableUrl,
} from "@/features/statistics/serviceNowTables";
import type { TeamOptionsSource } from "@/api/teamOptions";
import type { TimeRangeState } from "@/features/time-range/timeRangeState";

import { PRESET_LABELS } from "./constants";
import { ImpactFilter, type ImpactOption } from "./ImpactFilter";
import { ClusterFilter } from "./ClusterFilter";
import { RequesterFilter } from "./RequesterFilter";
import type { DashboardPage, Requester } from "@/api/dashboards";

/** The list of records each page is about, which its title opens the search on. */
const SEARCH_PAGE_OF: Partial<Record<StatisticsSource, DashboardPage>> = {
  tickets: "incidents",
  requests: "requests",
  problems: "problems",
};

/**
 * The header of the Tickets, Requests and Problems pages.
 *
 * The shared statistics header - title and its mark on one side, the filter card on the other -
 * made wide enough for three fields, with the Impact filter as the third and the shared range
 * selector saying the rolling month the way the design does. Problems pass no Impact: nothing on a
 * problem says one, and a filter that changed nothing would be decoration.
 *
 * The mark is a link to the whole ServiceNow table the page is a view of, unfiltered, and renders
 * nothing when no instance is configured: a link to nowhere looks like it should work.
 */
export function DashboardHeader({
  titleId,
  title,
  lead,
  source,
  teamSource,
  rangeState,
  team,
  onTeam,
  baseUrl,
  impact,
  requester,
  cluster,
}: {
  titleId: string;
  title: string;
  lead: string;
  source: StatisticsSource;
  teamSource: TeamOptionsSource;
  /** The page's range, which lives in its address. */
  rangeState: TimeRangeState;
  team: string | null;
  onTeam: (team: string | null) => void;
  baseUrl: string | null;
  impact?: {
    options: readonly ImpactOption[];
    selected: readonly string[];
    onChange: (levels: readonly string[]) => void;
  };
  /** Requests only: all of them, the customers', or the supporters'. */
  requester?: { value: Requester; onChange: (kind: Requester) => void };
  /** Requests only: every cluster, or one (the request's catalogue variable `cluster`). */
  cluster?: { value: string | null; onChange: (cluster: string | null) => void };
}) {
  return (
    <StatisticsHeader
      titleId={titleId}
      searchPage={SEARCH_PAGE_OF[source]}
      title={title}
      lead={lead}
      sourceUrl={buildStatisticsTableUrl(baseUrl, source)}
      sourceLabel={STATISTICS_SOURCE_LABELS[source]}
      wide
      rangeState={rangeState}
      presetLabels={PRESET_LABELS}
      team={
        <StatsTeamFilter
          source={teamSource}
          id={`${titleId}-team`}
          value={team}
          onChange={onTeam}
        />
      }
      filters={
        impact || requester || cluster ? (
          <>
            {requester ? (
              <RequesterFilter
                id={`${titleId}-requester`}
                value={requester.value}
                onChange={requester.onChange}
              />
            ) : null}
            {cluster ? (
              <ClusterFilter
                id={`${titleId}-cluster`}
                value={cluster.value}
                onChange={cluster.onChange}
              />
            ) : null}
            {impact ? <ImpactFilter {...impact} /> : null}
          </>
        ) : undefined
      }
    />
  );
}
