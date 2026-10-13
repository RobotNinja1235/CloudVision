import { useBoard, useRequestResource } from "@/api/dashboards";
import { useUiConfig } from "@/api/uiConfig";
import { BarsIcon } from "@/features/changes/icons";
import { HorizontalBars } from "@/features/dashboards/charts";
import { ChartTableCard } from "@/features/dashboards/ChartTableCard";
import { REQUEST_IMPACT_LEVELS, REQUEST_IMPACT_OPTIONS } from "@/features/dashboards/constants";
import { DashboardHeader } from "@/features/dashboards/DashboardHeader";
import { formatDate, formatQuantity } from "@/features/dashboards/format";
import { StatusPill } from "@/features/dashboards/Pills";
import { RankingTable, type RankingColumn } from "@/features/dashboards/RankingTable";
import { StatusRail } from "@/features/dashboards/StatusRail";
import { useImpactParam } from "@/features/dashboards/useImpactParam";
import { RecordNumber } from "@/features/statistics/panels";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import { resolveTeamLabel } from "@/features/teams/identity";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import type { ResourceKey, ResourceRequest, ResourceResponse } from "@/types/dashboards";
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
 * without an answer is unclassified), and the rail is the instance's `u_new_status`.
 *
 * A request that did not ask for a resource is in neither the chart nor the table - it is never
 * counted as an allocation of zero - and each card says how many of the period's requests asked.
 * Quantities are in one unit per resource, TB for storage, GB for memory, vCPU for processors, and
 * unlike units are never added.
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
}

const RESOURCES: Record<ResourceKey, Resource> = {
  object_storage: {
    key: "object_storage",
    name: "Object Storage",
    title: "הפרויקטים עם נפח Object Storage המבוקש הגבוה ביותר",
    subtitle: "סך נפח Object Storage שהתבקש לפי פרויקט.",
    tableTitle: "הבקשות הגדולות ביותר ל-Object Storage",
    quantity: "נפח מבוקש",
    axis: "נפח מבוקש (TB)",
  },
  block_storage: {
    key: "block_storage",
    name: "Block Storage",
    title: "הפרויקטים עם נפח Block Storage המבוקש הגבוה ביותר",
    subtitle: "סך נפח Block Storage שהתבקש לפי פרויקט.",
    tableTitle: "הבקשות הגדולות ביותר ל-Block Storage",
    quantity: "נפח מבוקש",
    axis: "נפח מבוקש (TB)",
  },
  memory: {
    key: "memory",
    name: "זיכרון",
    title: "הפרויקטים עם כמות הזיכרון המבוקשת הגבוהה ביותר",
    subtitle: "סך כמות הזיכרון שהתבקשה לפי פרויקט.",
    tableTitle: "הבקשות עם דרישת הזיכרון הגבוהה ביותר",
    quantity: "כמות מבוקשת",
    axis: "כמות מבוקשת (GB)",
  },
  cpu: {
    key: "cpu",
    name: "vCPU",
    title: "הפרויקטים עם דרישת ה-vCPU הגבוהה ביותר",
    subtitle: "סך ה-vCPU שהתבקשו לפי פרויקט.",
    tableTitle: "הבקשות עם דרישת ה-vCPU הגבוהה ביותר",
    quantity: "כמות מבוקשת",
    axis: "כמות מבוקשת (vCPU)",
  },
};

/** The order they sit in the document: the right-hand card of each row first, on an RTL page. */
const ORDER: ResourceKey[] = ["block_storage", "object_storage", "cpu", "memory"];

export function RequestsPage() {
  const { range, error: rangeError } = useTimeRange();
  const { team, setTeam } = useTeamParam();
  const impact = useImpactParam(REQUEST_IMPACT_LEVELS);
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;

  const board = useBoard("requests", range, team, impact.query);

  return (
    <main className="page all-dashboards-and-big-project ops-dashboard" aria-labelledby={TITLE_ID}>
      <DashboardHeader
        titleId={TITLE_ID}
        title="בקשות"
        lead="מעקב וניתוח בקשות משאבי ענן לפי פרויקטים וצוותים"
        source="requests"
        teamSource="requests"
        team={team}
        onTeam={setTeam}
        baseUrl={baseUrl}
        impact={{
          options: REQUEST_IMPACT_OPTIONS,
          selected: impact.selected,
          onChange: impact.setSelected,
        }}
      />

      {rangeError ? null : (
        <>
          <StatusRail
            kind="requests"
            board={board.data}
            isPending={board.isPending}
            isError={board.isError}
            onRetry={() => void board.refetch()}
          />

          <div className="ops-grid">
            {ORDER.map((key) => (
              <ResourceCard
                key={key}
                resource={RESOURCES[key]}
                range={range}
                team={team}
                impacts={impact.query}
                baseUrl={baseUrl}
                timezone={range?.timezone ?? ""}
              />
            ))}
          </div>
        </>
      )}
    </main>
  );
}

function ResourceCard({
  resource,
  range,
  team,
  impacts,
  baseUrl,
  timezone,
}: {
  resource: Resource;
  range: ResolvedTimeRange | null;
  team: string | null;
  impacts: readonly string[];
  baseUrl: string | null;
  timezone: string;
}) {
  const query = useRequestResource(resource.key, range, team, impacts);
  const data = query.data;

  const columns: RankingColumn<ResourceRequest>[] = [
    {
      key: "number",
      header: "מספר בקשה",
      width: "13%",
      cell: (request) => (
        <RecordNumber
          number={request.number ?? request.sys_id}
          href={buildStatisticsRecordUrl(baseUrl, "requests", request.sys_id)}
        />
      ),
    },
    {
      key: "name",
      header: "שם הבקשה",
      align: "start",
      cell: (request) => (
        <span className="ops-clip ops-clip--two" dir="auto">
          {request.short_description ?? "—"}
        </span>
      ),
      title: (request) => request.short_description,
    },
    {
      key: "team",
      header: "צוות",
      width: "13%",
      cell: (request) => (
        <span className="ops-clip" dir="auto">
          {resolveTeamLabel(request)}
        </span>
      ),
      title: (request) => resolveTeamLabel(request),
    },
    {
      key: "project",
      header: "פרויקט",
      width: "13%",
      cell: (request) => (
        <span className="ops-clip" dir="auto">
          {request.project ?? "—"}
        </span>
      ),
      title: (request) => request.project,
    },
    {
      key: "quantity",
      header: resource.quantity,
      width: "10%",
      cell: (request) => <bdi>{formatQuantity(request.quantity, data?.unit ?? "")}</bdi>,
    },
    {
      key: "planned",
      header: "תאריך מתוכנן",
      width: "12%",
      cell: (request) => <bdi>{formatDate(request.planned_date, timezone)}</bdi>,
    },
    {
      key: "status",
      header: "סטטוס נוכחי",
      width: "12%",
      cell: (request) => (
        <StatusPill
          statusKey={request.status_key}
          label={request.status_label}
          value={request.status_value}
        />
      ),
    },
  ];

  return (
    <ChartTableCard
      title={resource.title}
      subtitle={resource.subtitle}
      icon={<BarsIcon className="panel__mark" />}
      isPending={query.isPending}
      isError={query.isError}
      onRetry={() => void query.refetch()}
      isEmpty={(data?.measured_count ?? 0) === 0}
      emptyMessage={emptyMessage(data, resource)}
      chart={data ? <ResourceChart data={data} resource={resource} /> : null}
      tableTitle={resource.tableTitle}
      table={
        <RankingTable rows={data?.requests ?? []} columns={columns} caption={resource.tableTitle} />
      }
    />
  );
}

function ResourceChart({ data, resource }: { data: ResourceResponse; resource: Resource }) {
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
        barSize={12}
        rowHeight={20}
        labelWidth={104}
        decimals={data.unit !== "vCPU"}
      />
      <p className="ops-coverage">{`${data.measured_count} מתוך ${data.population_count} בקשות שנפתחו בטווח ביקשו ${resource.name}.`}</p>
    </>
  );
}

function emptyMessage(data: ResourceResponse | undefined, resource: Resource): string {
  if (!data || data.population_count === 0) return "לא נפתחו בקשות בטווח שנבחר.";
  return `אף אחת מ-${data.population_count} הבקשות שנפתחו בטווח לא ביקשה ${resource.name}, או שהדרישה אינה מופיעה בטופס הבקשה.`;
}
