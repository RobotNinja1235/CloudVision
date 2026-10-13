import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import { StatsTeamFilter } from "@/features/statistics/StatsTeamFilter";
import type { StatisticsSource } from "@/features/statistics/serviceNowTables";
import {
  STATISTICS_SOURCE_LABELS,
  buildStatisticsTableUrl,
} from "@/features/statistics/serviceNowTables";
import type { TeamOptionsSource } from "@/api/teamOptions";

import { PRESET_LABELS } from "./constants";
import { ImpactFilter, type ImpactOption } from "./ImpactFilter";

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
  team,
  onTeam,
  baseUrl,
  impact,
}: {
  titleId: string;
  title: string;
  lead: string;
  source: StatisticsSource;
  teamSource: TeamOptionsSource;
  team: string | null;
  onTeam: (team: string | null) => void;
  baseUrl: string | null;
  impact?: {
    options: readonly ImpactOption[];
    selected: readonly string[];
    onChange: (levels: readonly string[]) => void;
  };
}) {
  return (
    <StatisticsHeader
      titleId={titleId}
      title={title}
      lead={lead}
      sourceUrl={buildStatisticsTableUrl(baseUrl, source)}
      sourceLabel={STATISTICS_SOURCE_LABELS[source]}
      wide
      presetLabels={PRESET_LABELS}
      team={
        <StatsTeamFilter
          source={teamSource}
          id={`${titleId}-team`}
          value={team}
          onChange={onTeam}
        />
      }
      filters={impact ? <ImpactFilter {...impact} /> : undefined}
    />
  );
}
