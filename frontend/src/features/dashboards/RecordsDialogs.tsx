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
import { RecordsDialog, type RecordColumn } from "./RecordsDialog";
import { REQUEST_LIST, TICKET_LIST } from "./recordLists";

/**
 * The lists whose columns the owner named (2026-10-20). Every other list keeps the usual ones.
 * False Urgent: the ticket in full - its status in its colour, team, service, project and SLA.
 * The nature of the problems: the status before the team. The nature of the activities: the status,
 * the team, the service and the planned start and end.
 */
const FALSE_URGENT_COLUMNS: readonly RecordColumn[] = [
  "number",
  "name",
  "status",
  "team",
  "service",
  "project",
  "impact",
  "date",
];
const PROBLEM_NATURE_COLUMNS: readonly RecordColumn[] = [
  "number",
  "name",
  "status",
  "team",
  "date",
];
/**
 * A team's bar of the nature chart opens every nature of that team, so each record says which
 * nature it is (after the team); a nature's own segment already names it in the title.
 */
const withNature = (columns: readonly RecordColumn[]): readonly RecordColumn[] =>
  columns.flatMap((column) => (column === "team" ? [column, "nature" as const] : [column]));
const ACTIVITY_NATURE_COLUMNS: readonly RecordColumn[] = [
  "number",
  "name",
  "activity_status",
  "team",
  "service",
  "planned_start",
  "planned_end",
];

/**
 * The dialogs the pages mount, one for each kind of number that can be clicked.
 *
 * Each is mounted only while open, so nothing is asked of the server until somebody clicks, and
 * each hands the page's own filters - the range, the team, the Impact, the requester, the
 * cluster - to the query that lists the records, because the number that was clicked was counted
 * with exactly those.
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
  cluster,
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
  /** Requests only: the cluster the rail was counted for; null is every cluster. */
  cluster?: string | null;
  baseUrl: string | null;
  showImpact?: boolean;
  noun: string;
}) {
  const query = useStatusRecords(page, stage, offset, range, team, impacts, requester, cluster);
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
      impactHeader="SLA"
      nameHeader={page === "incidents" ? "שם טיקט" : undefined}
      adjust={page === "requests" ? REQUEST_LIST : page === "incidents" ? TICKET_LIST : undefined}
    />
  );
}

/**
 * The records behind one bar - or one segment of a stacked bar - of a chart on Tickets, Requests
 * or Problems. `params` names the bar; the page's own range, team, Impact, requester and cluster
 * narrow it, because the bar was counted with exactly those.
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
  cluster,
  baseUrl,
  showImpact = false,
  colour,
  ink,
  natureColour,
}: {
  page: DashboardPage;
  /** The badge's fill and ink, when the list belongs to a coloured shape. */
  colour?: string;
  ink?: string;
  /** The colour of a nature in its chart, by its label (the dot in the nature column). */
  natureColour?: (label: string) => string | undefined;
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
  /** Requests only: the cluster the bar was counted for; null is every cluster. */
  cluster?: string | null;
  baseUrl: string | null;
  showImpact?: boolean;
}) {
  const query = useBarRecords(page, params, offset, range, team, impacts, requester, cluster);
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
      natureColour={natureColour}
      impactHeader="SLA"
      columns={
        page === "problems" && params.panel === "nature"
          ? params.nature
            ? PROBLEM_NATURE_COLUMNS
            : withNature(PROBLEM_NATURE_COLUMNS)
          : undefined
      }
      nameHeader={page === "incidents" ? "שם טיקט" : undefined}
      adjust={page === "requests" ? REQUEST_LIST : page === "incidents" ? TICKET_LIST : undefined}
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
  natureColour,
}: {
  natureColour?: (label: string) => string | undefined;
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
      columns={
        params.measure === "nature"
          ? params.change_type
            ? ACTIVITY_NATURE_COLUMNS
            : withNature(ACTIVITY_NATURE_COLUMNS)
          : undefined
      }
      nameHeader="שם הפעילות"
      natureColour={natureColour}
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
      columns={FALSE_URGENT_COLUMNS}
      nameHeader="שם טיקט"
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
      nameHeader="שם הפעילות"
    />
  );
}
