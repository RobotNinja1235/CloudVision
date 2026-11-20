import type { ReactNode } from "react";

import { BidiText } from "@/components/BidiText";
import { useBoard, useRequestResource, type Requester } from "@/api/dashboards";
import { useUiConfig } from "@/api/uiConfig";
import { HorizontalBars } from "@/features/dashboards/charts";
import { ChartTableCard } from "@/features/dashboards/ChartTableCard";
import { REQUEST_IMPACT_LEVELS, REQUEST_IMPACT_OPTIONS } from "@/features/dashboards/constants";
import { DashboardHeader } from "@/features/dashboards/DashboardHeader";
import { useDashboardUrl } from "@/features/dashboards/useDashboardUrl";
import { useClusterParam } from "@/features/dashboards/useClusterParam";
import { useRangeParam } from "@/features/dashboards/useRangeParam";
import { formatQuantity, formatShortStamp } from "@/features/dashboards/format";
import {
  BlockStorageIcon,
  CpuIcon,
  MemoryIcon,
  ObjectStorageIcon,
} from "@/features/dashboards/icons";
import { ImpactPill } from "@/features/dashboards/Pills";
import { OpenRecordDialog } from "@/features/dashboards/OpenRecordDialog";
import { BarRecordsDialog, StatusRecordsDialog } from "@/features/dashboards/RecordsDialogs";
import { REQUEST_STAGE_DIALOG } from "@/features/dashboards/recordsDialogParams";
import { useOpenRecord } from "@/features/dashboards/useOpenRecord";
import { useRecordsDialog } from "@/features/dashboards/useRecordsDialog";
import { useUrlRecordsDialog } from "@/features/dashboards/useUrlRecordsDialog";
import { RankingTable, type RankingColumn } from "@/features/dashboards/RankingTable";
import { StatusRail } from "@/features/dashboards/StatusRail";
import { useImpactParam } from "@/features/dashboards/useImpactParam";
import { useRequesterParam } from "@/features/dashboards/useRequesterParam";
import { RecordNumber } from "@/features/statistics/panels";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import type { ResourceKey, ResourceRequest, ResourceResponse, StageKey } from "@/types/dashboards";
import type { ResolvedTimeRange } from "@/types/timeRange";

/**
 * The Requests dashboard.
 *
 * A status rail across the top and four cards - Object Storage, Block Storage, Memory, CPU - each a
 * chart of the projects that asked for the most of one resource over the requests behind it. One
 * population for all of them: the request items *opened* in the range, narrowed by team and
 * Impact.
 *
 * Built to `visual-references/dashboard-requests.png`. What the references call Impact is the
 * catalogue variable `is_an_urgent_production_issue` (true is Urgent, false is Normal; a form
 * without an answer is unclassified), and the rail is the instance's `state`.
 *
 * The four cards are about the **closed** requests only (the owner, 2026-10-27): what was asked for
 * and delivered. Each says so in its top corner - "נסגרו", in the green the rail's closed circle is -
 * and says in its bottom corner how much the chart rests on, all of it and not only the bars drawn.
 * The rail above them still counts every request by the stage it is in, which is why the tables have
 * no status column: it would say the same word on every row.
 *
 * A request that did not ask for a resource is in neither the chart nor the table - it is never
 * counted as an allocation of zero - and each card says how many of the period's closed requests
 * asked. Quantities are in one unit per resource - TB for storage, GB for memory and for the
 * owner's CPU figure - and unlike units are never added.
 *
 * The header adds a type of requester - everyone, the customers' teams, or the supporters' - and a
 * cluster (the request's catalogue variable `cluster`), both kept in the address, and every shape of
 * the rail opens the list of the requests it counts.
 */

const TITLE_ID = "requests-title";

interface Resource {
  key: ResourceKey;
  /** The resource as the card names it: in the title and in the empty message. */
  name: string;
  title: string;
  subtitle: string;
  tableTitle: string;
  /** The column's heading and the axis caption. */
  quantity: string;
  axis: string;
  /** What the card is about, drawn beside its title. */
  Icon: (props: { className?: string }) => ReactNode;
}

const RESOURCES: Record<ResourceKey, Resource> = {
  object_storage: {
    key: "object_storage",
    name: "Object Storage",
    title: "הפרויקטים עם הביקוש Object Storage הגבוה ביותר",
    subtitle: "סך נפח הObject Storage שהתבקש לפי פרויקט.",
    tableTitle: "הבקשות הגדולות ביותר להגדלת הObject Storage",
    quantity: "נפח מבוקש",
    axis: "נפח מבוקש (TB)",
    Icon: ObjectStorageIcon,
  },
  block_storage: {
    key: "block_storage",
    name: "Block Storage",
    title: "הפרויקטים עם הביקוש Block Storage הגבוה ביותר",
    subtitle: "סך נפח הBlock Storage שהתבקש לפי פרויקט.",
    tableTitle: "הבקשות הגדולות ביותר להגדלת הBlock Storage",
    quantity: "נפח מבוקש",
    axis: "נפח מבוקש (TB)",
    Icon: BlockStorageIcon,
  },
  memory: {
    key: "memory",
    name: "Memory",
    title: "הפרויקטים עם הביקוש Memory הגבוהה ביותר",
    subtitle: "סך כמות הMemory שהתבקשה לפי פרויקט.",
    tableTitle: "הבקשות הגדולות ביותר להגדלת הMemory",
    quantity: "כמות מבוקשת",
    axis: "כמות מבוקשת (GB)",
    Icon: MemoryIcon,
  },
  cpu: {
    key: "cpu",
    name: "CPU",
    title: "הפרויקטים עם הביקוש CPU הגבוהה ביותר",
    subtitle: "סך כמות הCPU שהתבקשה לפי פרויקט.",
    tableTitle: "הבקשות הגדולות ביותר להגדלת הCPU",
    quantity: "כמות מבוקשת",
    axis: "כמות מבוקשת (GB)",
    Icon: CpuIcon,
  },
};

/** The order they sit in the document: the right-hand card of each row first, on an RTL page. */
const ORDER: ResourceKey[] = ["block_storage", "object_storage", "cpu", "memory"];

export function RequestsPage() {
  const rangeState = useRangeParam();
  const { range, error: rangeError } = rangeState;
  const { team, setTeam } = useTeamParam();
  const impact = useImpactParam(REQUEST_IMPACT_LEVELS);
  const { requester, setRequester } = useRequesterParam();
  const { cluster, setCluster } = useClusterParam();
  useDashboardUrl({ impactLevels: REQUEST_IMPACT_LEVELS, requester: true, cluster: true });
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const dialog = useUrlRecordsDialog<StageKey>(REQUEST_STAGE_DIALOG);

  const board = useBoard("requests", range, team, impact.query, requester, cluster);
  const barDialog = useRecordsDialog<BarSelection>();
  // A row opens the request in full, and the address becomes the request's: `?request=<sys_id>`.
  const openRecord = useOpenRecord();

  return (
    <main className="page all-dashboards-and-big-project ops-dashboard" aria-labelledby={TITLE_ID}>
      <DashboardHeader
        titleId={TITLE_ID}
        title="בקשות"
        lead="ניתוח ומעקב אחר בקשות למשאבי הענן"
        source="requests"
        rangeState={rangeState}
        teamSource="requests"
        team={team}
        onTeam={setTeam}
        baseUrl={baseUrl}
        impact={{
          options: REQUEST_IMPACT_OPTIONS,
          selected: impact.selected,
          onChange: impact.setSelected,
        }}
        requester={{ value: requester, onChange: setRequester }}
        cluster={{ value: cluster, onChange: setCluster }}
      />

      {rangeError ? null : (
        <>
          <StatusRail
            kind="requests"
            board={board.data}
            isPending={board.isPending}
            isError={board.isError}
            onRetry={() => void board.refetch()}
            onSelect={dialog.open}
          />

          <p className="ops-rail-note">
            כל הגרפים הבאים פועלים רק על הבקשות &quot;Increase Your Budget&quot; שנסגרו
          </p>

          <div className="ops-grid">
            {ORDER.map((key) => (
              <ResourceCard
                key={key}
                resource={RESOURCES[key]}
                range={range}
                team={team}
                impacts={impact.query}
                requester={requester}
                cluster={cluster}
                baseUrl={baseUrl}
                timezone={range?.timezone ?? ""}
                onBar={barDialog.open}
                onRow={(request) =>
                  openRecord.open("request", request.sys_id, {
                    number: request.number,
                    title: request.short_description,
                  })
                }
              />
            ))}
          </div>

          {dialog.selected ? (
            <StatusRecordsDialog
              page="requests"
              stage={dialog.selected}
              board={board.data}
              offset={dialog.offset}
              onOffset={dialog.setOffset}
              onClose={dialog.close}
              range={range}
              team={team}
              impacts={impact.query}
              requester={requester}
              cluster={cluster}
              baseUrl={baseUrl}
              showImpact
              noun="בקשות"
            />
          ) : null}

          {barDialog.selected ? (
            <BarRecordsDialog
              page="requests"
              params={barDialog.selected.params}
              title={barDialog.selected.title}
              noun="בקשות"
              measureHeader={barDialog.selected.header}
              offset={barDialog.offset}
              onOffset={barDialog.setOffset}
              onClose={barDialog.close}
              range={range}
              team={team}
              impacts={impact.query}
              requester={requester}
              cluster={cluster}
              baseUrl={baseUrl}
              showImpact
            />
          ) : null}
        </>
      )}

      {/* The request the address names, whatever the range: a link to a request opens it. */}
      <OpenRecordDialog kinds={["request"]} />
    </main>
  );
}

/** What a clicked bar opens: the resource and the project, in the endpoint's words. */
interface BarSelection {
  params: Record<string, string>;
  title: string;
  header: string;
}

function ResourceCard({
  resource,
  range,
  team,
  impacts,
  requester,
  cluster,
  baseUrl,
  timezone,
  onBar,
  onRow,
}: {
  resource: Resource;
  range: ResolvedTimeRange | null;
  team: string | null;
  impacts: readonly string[];
  requester: Requester;
  cluster: string | null;
  baseUrl: string | null;
  timezone: string;
  onBar: (selection: BarSelection) => void;
  onRow: (request: ResourceRequest) => void;
}) {
  const query = useRequestResource(resource.key, range, team, impacts, requester, cluster);
  const data = query.data;

  const columns: RankingColumn<ResourceRequest>[] = [
    {
      key: "number",
      header: "מספר",
      width: "13%",
      cell: (request) => (
        <RecordNumber
          number={request.number ?? request.sys_id}
          href={buildStatisticsRecordUrl(baseUrl, "requests", request.sys_id)}
        />
      ),
    },
    {
      key: "impact",
      header: "SLA",
      width: "11%",
      cell: (request) => <ImpactPill impact={request.impact} label={request.impact_label} />,
    },
    {
      key: "project",
      header: "פרויקט",
      width: "13%",
      cell: (request) => <BidiText className="ops-clip">{request.project ?? "—"}</BidiText>,
      title: (request) => request.project,
    },
    {
      key: "cluster",
      header: "קלאסטר",
      width: "12%",
      cell: (request) => <BidiText className="ops-clip">{request.cluster ?? "—"}</BidiText>,
      title: (request) => request.cluster,
    },
    {
      key: "quantity",
      header: resource.quantity,
      width: "10%",
      cell: (request) => <bdi>{formatQuantity(request.quantity, data?.unit ?? "")}</bdi>,
    },
    {
      key: "opened",
      header: "נפתחה בתאריך",
      width: "12%",
      cell: (request) => <bdi>{formatShortStamp(request.opened_at, timezone)}</bdi>,
    },
  ];

  return (
    <ChartTableCard
      title={resource.title}
      subtitle={resource.subtitle}
      icon={<resource.Icon className="panel__mark" />}
      status={{ label: "נסגרו", tone: "green" }}
      // The whole quantity the closed requests asked for, with its unit; not said when the server
      // did not say it (an answer from before it existed).
      total={
        data && data.total_quantity !== null
          ? { value: formatQuantity(data.total_quantity, data.unit) }
          : undefined
      }
      isPending={query.isPending}
      isError={query.isError}
      onRetry={() => void query.refetch()}
      isEmpty={(data?.measured_count ?? 0) === 0}
      emptyMessage={emptyMessage(data, resource)}
      chart={
        data ? (
          <ResourceChart
            data={data}
            resource={resource}
            onSelect={(index) => {
              const project = data.projects[index];
              if (!project) return;
              const name = project.project ?? "ללא פרויקט";
              onBar({
                params: { resource: resource.key, project: project.project_id ?? "none" },
                title: `${resource.name} · ${name}`,
                header: resource.name,
              });
            }}
          />
        ) : null
      }
      tableTitle={resource.tableTitle}
      table={
        <RankingTable
          rows={data?.requests ?? []}
          columns={columns}
          caption={resource.tableTitle}
          onRowClick={onRow}
          stepping={{
            kind: "request",
            describe: (request) => ({ number: request.number, title: request.short_description }),
          }}
        />
      }
    />
  );
}

function ResourceChart({
  data,
  resource,
  onSelect,
}: {
  data: ResourceResponse;
  resource: Resource;
  onSelect: (index: number) => void;
}) {
  return (
    <>
      <HorizontalBars
        bars={data.projects.map((project) => ({
          label: project.project ?? "ללא פרויקט",
          value: project.total,
          text: formatQuantity(project.total, data.unit),
        }))}
        name={resource.axis}
        caption={resource.axis}
        decimals
        onSelect={onSelect}
      />
      <p className="ops-coverage">{`${data.measured_count} מתוך ${data.population_count} בקשות שנסגרו ביקשו ${resource.name}`}</p>
    </>
  );
}

function emptyMessage(data: ResourceResponse | undefined, resource: Resource): string {
  // The cards are about the closed requests of the period; a period with none says so.
  if (!data || data.population_count === 0) return "לא קיימות בקשות בטווח שנבחר.";
  // One request is "the only request", not "none of 1".
  if (data.population_count === 1) {
    return `הבקשה היחידה שנסגרה מבין אלה שנפתחו בטווח לא ביקשה ${resource.name}.`;
  }
  return `אף אחת מ${data.population_count} הבקשות שנסגרו לא ביקשה ${resource.name}.`;
}
