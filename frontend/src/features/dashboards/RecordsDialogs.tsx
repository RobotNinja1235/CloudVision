import {
  useBarRecords,
  useChangeBarRecords,
  useFalseUrgentRecords,
  useLifecycleRecords,
  useStatusRecords,
  type DashboardPage,
  type Requester,
} from "@/api/dashboards";
import type { StatisticsSource } from "@/features/statistics/serviceNowTables";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type { BoardResponse, StageKey } from "@/types/dashboards";
import type { ResolvedTimeRange } from "@/types/timeRange";

import { ACTIVITY_SHAPE_COLOURS, SHAPE_COLOURS } from "./constants";
import { RecordsDialog } from "./RecordsDialog";

/**
 * The dialogs the pages mount, one for each kind of number that can be clicked.
 *
 * Each is mounted only while open, so nothing is asked of the server until somebody clicks, and
 * each hands the page's own filters - the range, the team, the Impact, the requester - to the
 * query that lists the records, because the number that was clicked was counted with exactly
 * those.
 */

const SOURCE_OF: Record<DashboardPage, StatisticsSource> = {
  incidents: "tickets",
  requests: "requests",
  problems: "problems",
};

/** The records in one stage of a Tickets, Requests or Problems rail. */
export function StatusRecordsDialog({
  page,
  stage,
  board,
  offset,
  onOffset,
  onClose,
  range,
  team,
  impacts = [],
  requester,
  baseUrl,
  showImpact = false,
  noun,
}: {
  page: DashboardPage;
  stage: StageKey;
  /** The rail's own response, for the stage's name. */
  board: BoardResponse | undefined;
  offset: number;
  onOffset: (offset: number) => void;
  onClose: () => void;
  range: ResolvedTimeRange | null;
  team: string | null;
  impacts?: readonly string[];
  requester?: Requester;
  baseUrl: string | null;
  showImpact?: boolean;
  noun: string;
}) {
  const query = useStatusRecords(page, stage, offset, range, team, impacts, requester);
  const label = board?.stages.find((item) => item.key === stage)?.label ?? stage;
  return (
    <RecordsDialog
      title={label}
      colour={SHAPE_COLOURS[stage].fill}
      ink={SHAPE_COLOURS[stage].ink}
      query={query}
      offset={offset}
      onOffset={onOffset}
      onClose={onClose}
      recordUrl={(sysId) => buildStatisticsRecordUrl(baseUrl, SOURCE_OF[page], sysId)}
      timezone={range?.timezone ?? ""}
      showImpact={showImpact}
      noun={noun}
      detailPage={page}
      impactHeader={page === "incidents" ? "SLA" : "Impact"}
    />
  );
}

/**
 * The records behind one bar - or one segment of a stacked bar - of a chart on Tickets, Requests
 * or Problems. `params` names the bar; the page's own range, team, Impact and requester narrow it,
 * because the bar was counted with exactly those.
 */
export function BarRecordsDialog({
  page,
  params,
  title,
  noun,
  measureHeader,
  offset,
  onOffset,
  onClose,
  range,
  team,
  impacts = [],
  requester,
  baseUrl,
  showImpact = false,
  colour,
  ink,
}: {
  page: DashboardPage;
  /** The badge's fill and ink, when the list belongs to a coloured shape. */
  colour?: string;
  ink?: string;
  params: Record<string, string>;
  title: string;
  noun: string;
  measureHeader?: string;
  offset: number;
  onOffset: (offset: number) => void;
  onClose: () => void;
  range: ResolvedTimeRange | null;
  team: string | null;
  impacts?: readonly string[];
  requester?: Requester;
  baseUrl: string | null;
  showImpact?: boolean;
}) {
  const query = useBarRecords(page, params, offset, range, team, impacts, requester);
  return (
    <RecordsDialog
      title={title}
      query={query}
      offset={offset}
      onOffset={onOffset}
      onClose={onClose}
      recordUrl={(sysId) => buildStatisticsRecordUrl(baseUrl, SOURCE_OF[page], sysId)}
      timezone={range?.timezone ?? ""}
      showImpact={showImpact}
      noun={noun}
      detailPage={page}
      measureHeader={measureHeader}
      colour={colour}
      ink={ink}
      impactHeader={page === "incidents" ? "SLA" : "Impact"}
    />
  );
}

/** The completed activities behind one bar of the Activities delay, overrun or type chart. */
export function ChangeBarRecordsDialog({
  params,
  title,
  measureHeader,
  colour,
  ink,
  offset,
  onOffset,
  onClose,
  range,
  team,
  baseUrl,
}: {
  params: Record<string, string>;
  title: string;
  measureHeader?: string;
  /** The badge's fill and ink: a type's own colour when the list was opened from its segment. */
  colour?: string;
  ink?: string;
  offset: number;
  onOffset: (offset: number) => void;
  onClose: () => void;
  range: ResolvedTimeRange | null;
  team: string | null;
  baseUrl: string | null;
}) {
  const query = useChangeBarRecords(params, offset, range, team);
  return (
    <RecordsDialog
      title={title}
      colour={colour}
      ink={ink}
      query={query}
      offset={offset}
      onOffset={onOffset}
      onClose={onClose}
      recordUrl={(sysId) => buildServiceNowRecordUrl(baseUrl, sysId)}
      timezone={range?.timezone ?? ""}
      noun="פעילויות"
      measureHeader={measureHeader}
      activity={{ timeZone: range?.timezone ?? "", baseUrl }}
    />
  );
}

/** The tickets behind the False Urgent card - one team's bar, or all of them. */
export function FalseUrgentRecordsDialog({
  group,
  teamName,
  offset,
  onOffset,
  onClose,
  range,
  team,
  impacts,
  baseUrl,
}: {
  /** One bar's assignment group (`none` for no group), or null for every bar. */
  group: string | null;
  teamName: string | null;
  offset: number;
  onOffset: (offset: number) => void;
  onClose: () => void;
  range: ResolvedTimeRange | null;
  team: string | null;
  impacts: readonly string[];
  baseUrl: string | null;
}) {
  const query = useFalseUrgentRecords(group, true, offset, range, team, impacts);
  return (
    <RecordsDialog
      title={teamName ? `False Urgent · ${teamName}` : "False Urgent"}
      colour={SHAPE_COLOURS.new.fill}
      ink={SHAPE_COLOURS.new.ink}
      query={query}
      offset={offset}
      onOffset={onOffset}
      onClose={onClose}
      recordUrl={(sysId) => buildStatisticsRecordUrl(baseUrl, "tickets", sysId)}
      timezone={range?.timezone ?? ""}
      showImpact
      noun="טיקטים"
      detailPage="incidents"
      impactHeader="SLA"
    />
  );
}

/** The activities in one status of the Activities lifecycle strip. */
export function LifecycleRecordsDialog({
  uState,
  label,
  offset,
  onOffset,
  onClose,
  range,
  team,
  baseUrl,
}: {
  uState: number;
  label: string;
  offset: number;
  onOffset: (offset: number) => void;
  onClose: () => void;
  range: ResolvedTimeRange | null;
  team: string | null;
  baseUrl: string | null;
}) {
  const query = useLifecycleRecords(uState, offset, range, team);
  return (
    <RecordsDialog
      title={label}
      colour={ACTIVITY_SHAPE_COLOURS[uState]?.fill}
      ink={ACTIVITY_SHAPE_COLOURS[uState]?.ink}
      query={query}
      offset={offset}
      onOffset={onOffset}
      onClose={onClose}
      recordUrl={(sysId) => buildServiceNowRecordUrl(baseUrl, sysId)}
      timezone={range?.timezone ?? ""}
      noun="פעילויות"
      activity={{ timeZone: range?.timezone ?? "", baseUrl }}
    />
  );
}
