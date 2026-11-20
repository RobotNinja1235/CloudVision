import { BidiText } from "@/components/BidiText";
import { AiMark } from "@/features/coordination/AiMark";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  DefaultTooltipContent,
  XAxis,
  YAxis,
} from "recharts";

import {
  useDelayByTeam,
  useOverrunByTeam,
  useTopDelay,
  useTopOverrun,
  useTypesByTeam,
  type TopActivity,
} from "@/api/changeDashboard";
import { useUiConfig } from "@/api/uiConfig";
import { ChangeBarRecordsDialog } from "@/features/dashboards/RecordsDialogs";
import type { RowStepping } from "@/features/dashboards/recordSequence";
import { useOpenRecord } from "@/features/dashboards/useOpenRecord";
import { useRecordsDialog } from "@/features/dashboards/useRecordsDialog";

import {
  ACTIVITY_NAME_HEADER,
  DELAY_SUBTITLE,
  DELAY_TITLE,
  OVERRUN_SUBTITLE,
  OVERRUN_TITLE,
  TOP_DELAY_TITLE,
  TOP_OVERRUN_TITLE,
  TYPES_SUBTITLE,
  TYPES_TITLE,
  formatDateTime,
  formatDayMonthTime,
  formatDuration,
  formatPercent,
  emptyTimingMessage,
  teamsWithBar,
} from "./formatting";
import { BarsIcon, ClockIcon } from "./icons";
import { colourForType } from "./palette";
import { buildServiceNowRecordUrl } from "./serviceNowLinks";
import type { ChangeFilters } from "./useChangeFilters";
import { chartMotion } from "@/features/analytics/motion";
import { readableInk } from "@/features/dashboards/constants";
import {
  UNIT_AXIS,
  formatBarDuration,
  inUnit,
  pickUnit,
  readableLabel,
} from "@/features/dashboards/format";
import {
  BAR_SIZE,
  ROW_HEIGHT,
  useAxisTick,
  useBarShape,
  useSegmentShapes,
} from "@/features/dashboards/barButtons";
import {
  ChartPanel,
  Description,
  RecordNumber,
  TopPanel,
  TopSection,
  type PanelStatus,
} from "@/features/statistics/panels";

/**
 * The three completed-activity panels, and the two Top tables inside two of
 * them.
 *
 * Every one of these reads an endpoint that filters `u_state = 3` in SQL. None
 * of them filters here: a chart that removed unfinished rows in React would
 * disagree with its own API, and the disagreement would only be visible to
 * whoever thought to compare them.
 *
 * Horizontal bars throughout, and left-to-right inside an RTL page - as in the
 * reference. Team names are the axis, they are long, and a vertical axis gives
 * them room to be read rather than rotated; the value grows away from them in
 * the direction the numeric axis increases.
 */

const GRID_COLOUR = "#e4ecf7";
const BAR_COLOUR = "#1877e8";

/**
 * A date and time, isolated from the direction of the cell around it.
 *
 * `<bdi>` and not a `<span dir="ltr">`: the element exists precisely to stop a
 * run of neutral characters inside it from being reordered by the surrounding
 * paragraph, which is what turns `04/09/2026 15:17` into `15:17 04/09/2026`.
 *
 * Written without the year, so the activity's name gets the width; the full
 * stamp is the element's title.
 */
function Stamp({ iso, timezone }: { iso: string | null; timezone: string }) {
  return <bdi title={formatDateTime(iso, timezone)}>{formatDayMonthTime(iso, timezone)}</bdi>;
}

/**
 * Every chart here describes the activities that have finished (`u_state = 3`) - the endpoints
 * filter it in SQL - and says so in its top corner, in the grey the lifecycle strip draws "הסתיים".
 */
const FINISHED_STATUS: PanelStatus = { label: "הסתיימו", tone: "gray" };

/** What the Top tables say when their own request fails or returns nothing. */
const TOP_ERROR = "לא ניתן לטעון את רשימת הפעילויות.";
/** The tables list only what really was late or over, so an empty one is good news, said as such. */
const TOP_DELAY_EMPTY = "אין פעילויות עם איחור בטווח שנבחר.";
const TOP_OVERRUN_EMPTY = "אין פעילויות עם חריגה בטווח שנבחר.";

/** The activity's number, as a link into its ServiceNow form. */
function ActivityNumber({ row, baseUrl }: { row: TopActivity; baseUrl: string | null }) {
  return <RecordNumber number={row.number} href={buildServiceNowRecordUrl(baseUrl, row.sys_id)} />;
}

/**
 * A row of a Top table opens the activity in full: the coordination page's own record dialog - the
 * same fields, files and related lists - without the meeting's approval, which is decided there
 * and not here. The address becomes the activity's (`?activity=<sys_id>`), so it has a link.
 */
function openActivity(openRecord: ReturnType<typeof useOpenRecord>, row: TopActivity): void {
  openRecord.open("activity", row.sys_id, { title: row.short_description });
}

/** The rows of a Top table, as a list the opened activity can be stepped through. */
const ACTIVITY_STEPPING: RowStepping<TopActivity> = {
  kind: "activity",
  describe: (row) => ({ number: row.number, title: row.short_description }),
};

/** One bar per team, drawn from values a caller has already put in axis units. */
interface TeamBar {
  team: string;
  /** The plotted magnitude, in whatever unit the caption names. */
  axis: number | null;
  /** What is written at the end of the bar, in the project's own formatting. */
  label: string;
}

function TeamBarChart({
  data,
  caption,
  tickFormat,
  onSelect,
}: {
  data: TeamBar[];
  caption: string;
  tickFormat: (value: number) => string;
  /** Makes every bar a button that opens the activities behind it. */
  onSelect?: (index: number) => void;
}) {
  const barShape = useBarShape(
    data.map((bar) => ({ label: bar.team, text: bar.label })),
    onSelect,
  );
  const axisTick = useAxisTick(onSelect);
  return (
    <div className="chart">
      <div className="chart__plot" style={{ height: data.length * ROW_HEIGHT + 46 }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={data}
            layout="vertical"
            margin={{ top: 6, right: 58, bottom: 4, left: 4 }}
          >
            <CartesianGrid horizontal={false} stroke={GRID_COLOUR} />
            <XAxis
              type="number"
              tickFormatter={(value) => tickFormat(Number(value))}
              tickLine={false}
              axisLine={{ stroke: GRID_COLOUR }}
            />
            <YAxis
              type="category"
              dataKey="team"
              tickLine={false}
              axisLine={{ stroke: GRID_COLOUR }}
              // Wide enough for a real team name; the chart grows rather than
              // truncating the label that identifies the bar.
              width={104}
              tick={axisTick}
            />
            <Tooltip
              cursor={{ fill: "rgba(22, 104, 220, 0.06)" }}
              formatter={(_value, _name, item) => (item?.payload as TeamBar | undefined)?.label}
            />
            <Bar
              {...chartMotion()}
              dataKey="axis"
              fill={BAR_COLOUR}
              barSize={BAR_SIZE}
              shape={barShape}
            >
              {/* The exact value, beside the bar. The axis gives a magnitude;
                  this gives the number, in the units the rest of the page
                  writes them in. */}
              <LabelList
                dataKey="label"
                position="right"
                className="chart__value"
                formatter={readableLabel}
              />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <p className="chart__caption">{caption}</p>
    </div>
  );
}

export function AverageOverrunChart({ filters }: { filters: ChangeFilters }) {
  const query = useOverrunByTeam(filters.range, filters.team);
  const top = useTopOverrun(filters.range, filters.team);
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const all = query.data?.teams ?? [];
  const teams = teamsWithBar(all);
  const dialog = useRecordsDialog<BarSelection>();
  const openRecord = useOpenRecord();

  return (
    <ChartPanel
      title={OVERRUN_TITLE}
      subtitle={OVERRUN_SUBTITLE}
      icon={<ClockIcon className="panel__mark" />}
      status={FINISHED_STATUS}
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={teams.length === 0}
      emptyMessage={emptyTimingMessage(all, "חריגה")}
      footer={
        <TopPanel title={TOP_OVERRUN_TITLE}>
          <TopSection
            variant="overrun"
            onRowClick={(row) => openActivity(openRecord, row)}
            stepping={ACTIVITY_STEPPING}
            isPending={top.isPending}
            isError={top.isError}
            errorMessage={TOP_ERROR}
            emptyMessage={TOP_OVERRUN_EMPTY}
            rows={top.data?.activities ?? []}
            columns={[
              { header: "מספר", cell: (row) => <ActivityNumber row={row} baseUrl={baseUrl} /> },
              {
                header: ACTIVITY_NAME_HEADER,
                cell: (row) => <Description text={row.short_description} />,
              },
              {
                header: "צוות",
                cell: (row) => <BidiText className="ops-clip">{row.team}</BidiText>,
              },
              {
                header: "משך מתוכנן",
                cell: (row) => formatDuration(row.planned_duration_seconds),
              },
              { header: "משך בפועל", cell: (row) => formatDuration(row.actual_duration_seconds) },
              { header: "חריגה", cell: (row) => formatPercent(row.percents_exceeded), flag: true },
            ]}
          />
        </TopPanel>
      }
    >
      <TeamBarChart
        data={teams.map((team) => ({
          team: team.team,
          axis: team.value,
          label: formatPercent(team.value),
        }))}
        caption="חריגה מהמתוכנן (%)"
        tickFormat={(value) => `${Math.round(value)}%`}
        onSelect={(index) => {
          const team = teams[index];
          if (team) {
            dialog.open({
              params: { measure: "overrun", group: team.team },
              title: `חריגה · ${team.team}`,
              header: "חריגה",
            });
          }
        }}
      />
      <BarDialog dialog={dialog} filters={filters} baseUrl={baseUrl} />
    </ChartPanel>
  );
}

export function AverageDelayChart({ filters }: { filters: ChangeFilters }) {
  const query = useDelayByTeam(filters.range, filters.team);
  const top = useTopDelay(filters.range, filters.team);
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const all = query.data?.teams ?? [];
  const teams = teamsWithBar(all);
  const delayUnit = pickUnit(Math.max(0, ...teams.map((team) => team.value ?? 0)));
  const dialog = useRecordsDialog<BarSelection>();
  const openRecord = useOpenRecord();

  return (
    <ChartPanel
      title={DELAY_TITLE}
      subtitle={DELAY_SUBTITLE}
      icon={<ClockIcon className="panel__mark" />}
      status={FINISHED_STATUS}
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={teams.length === 0}
      emptyMessage={emptyTimingMessage(all, "איחור")}
      footer={
        <TopPanel title={TOP_DELAY_TITLE}>
          <TopSection
            variant="delay"
            onRowClick={(row) => openActivity(openRecord, row)}
            stepping={ACTIVITY_STEPPING}
            isPending={top.isPending}
            isError={top.isError}
            errorMessage={TOP_ERROR}
            emptyMessage={TOP_DELAY_EMPTY}
            rows={top.data?.activities ?? []}
            columns={[
              { header: "מספר", cell: (row) => <ActivityNumber row={row} baseUrl={baseUrl} /> },
              {
                header: ACTIVITY_NAME_HEADER,
                cell: (row) => <Description text={row.short_description} />,
              },
              {
                header: "צוות",
                cell: (row) => <BidiText className="ops-clip">{row.team}</BidiText>,
              },
              {
                header: "סיום מתוכנן",
                cell: (row) => <Stamp iso={row.planned_end} timezone={filters.timezone} />,
              },
              {
                header: "סיום בפועל",
                cell: (row) => <Stamp iso={row.actual_end} timezone={filters.timezone} />,
              },
              { header: "איחור", cell: (row) => formatDuration(row.delay_seconds), flag: true },
            ]}
          />
        </TopPanel>
      }
    >
      {/* Plotted in hours, as the caption says, because a numeric axis carries
          one unit and a delay measured in seconds would put every real value in
          the first pixel. The label beside each bar is in that same unit: the
          project's mixed duration form - "3 ש׳ 48 דק׳" - is three tokens long,
          which does not fit beside a bar and disagrees with the scale it is
          written against. The exact value in the project's own formatting is in
          the table directly below. */}
      <TeamBarChart
        data={teams.map((team) => ({
          team: team.team,
          axis: team.value === null ? null : inUnit(team.value, delayUnit),
          // Each bar in its own unit, as on every other page: 16.3 days, not 391.5 hours.
          label:
            team.value === null ? "—" : formatBarDuration(team.value, pickUnit(team.value), true),
        }))}
        caption={`איחור ממוצע (${UNIT_AXIS[delayUnit]})`}
        tickFormat={(value) => String(Math.round(value * 10) / 10)}
        onSelect={(index) => {
          const team = teams[index];
          if (team) {
            dialog.open({
              params: { measure: "delay", group: team.team },
              title: `איחור · ${team.team}`,
              header: "איחור",
            });
          }
        }}
      />
      <BarDialog dialog={dialog} filters={filters} baseUrl={baseUrl} />
    </ChartPanel>
  );
}

export function ChangeTypeByTeamChart({ filters }: { filters: ChangeFilters }) {
  const query = useTypesByTeam(filters.range, filters.team);
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const dialog = useRecordsDialog<BarSelection>();
  const onSelectTeam = (teamIndex: number) => {
    const team = query.data?.teams[teamIndex];
    if (team) {
      dialog.open({
        params: { measure: "nature", group: team.team },
        title: team.team,
        header: "סוג",
      });
    }
  };
  const onSelect = (teamIndex: number, label: string) => {
    const team = query.data?.teams[teamIndex];
    if (team) {
      dialog.open({
        params: { measure: "nature", group: team.team, change_type: label },
        title: `${label} · ${team.team}`,
        header: "סוג",
        colour: colourForType(label),
      });
    }
  };
  const labels = query.data?.labels ?? [];
  const rows = (query.data?.teams ?? []).map((team) => ({
    team: team.team,
    ...team.counts,
  }));
  const axisTick = useAxisTick((teamIndex: number) => onSelectTeam(teamIndex));
  const segmentShapes = useSegmentShapes(
    rows.map((row) => row.team),
    labels.map((label) => ({ key: label, label })),
    (teamIndex, label) => onSelect(teamIndex, label),
  );

  return (
    <ChartPanel
      title={TYPES_TITLE}
      titleMark={<AiMark />}
      subtitle={TYPES_SUBTITLE}
      icon={<BarsIcon className="panel__mark" />}
      status={FINISHED_STATUS}
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={rows.length === 0}
    >
      <div className="type-chart">
        {/* Before the chart in the source, so it lands on the leading side in
            RTL - and so a screen reader hears the categories before the bars
            that stack them.

            Recharts draws its own legend into SVG, which a screen reader
            announces as nothing and which disappears at small sizes. This one
            is text, and it names exactly the categories the API returned -
            every one of them a real category, because the effective change
            type has no unclassified value to return. */}
        <ul className="type-legend">
          {labels.map((label) => (
            <li key={label} className="type-legend__item">
              {label}
              <span
                className="type-legend__swatch"
                style={{ backgroundColor: colourForType(label) }}
                aria-hidden="true"
              />
            </li>
          ))}
        </ul>
        <div className="chart chart--stacked">
          <div className="chart__plot" style={{ height: rows.length * ROW_HEIGHT + 50 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={rows}
                layout="vertical"
                margin={{ top: 6, right: 16, bottom: 4, left: 4 }}
              >
                <CartesianGrid horizontal={false} stroke={GRID_COLOUR} />
                <XAxis
                  type="number"
                  allowDecimals={false}
                  tickLine={false}
                  axisLine={{ stroke: GRID_COLOUR }}
                />
                <YAxis
                  type="category"
                  dataKey="team"
                  tickLine={false}
                  axisLine={{ stroke: GRID_COLOUR }}
                  width={104}
                  tick={axisTick}
                />
                <Tooltip
                  cursor={{ fill: "rgba(22, 104, 220, 0.06)" }}
                  content={(props) => {
                    // Only the natures this team has: a row that says 0 says nothing.
                    const payload = (props.payload ?? []).filter(
                      (entry) => Number(entry.value) > 0,
                    );
                    return payload.length === 0 ? null : (
                      <DefaultTooltipContent {...props} payload={payload} />
                    );
                  }}
                />
                {labels.map((label) => (
                  <Bar
                    {...chartMotion()}
                    key={label}
                    dataKey={label}
                    stackId="types"
                    name={label}
                    barSize={BAR_SIZE}
                    fill={colourForType(label)}
                    shape={segmentShapes[label]}
                  >
                    {rows.map((row) => (
                      <Cell key={`${label}-${row.team}`} />
                    ))}
                  </Bar>
                ))}
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>
      <BarDialog dialog={dialog} filters={filters} baseUrl={baseUrl} />
    </ChartPanel>
  );
}

/** What a clicked bar (or segment) opens: the measure and the team, in the endpoint's words. */
interface BarSelection {
  params: Record<string, string>;
  title: string;
  header: string;
  /** A type's own colour, for the badge of the list its segment opens. */
  colour?: string;
}

function BarDialog({
  dialog,
  filters,
  baseUrl,
}: {
  dialog: ReturnType<typeof useRecordsDialog<BarSelection>>;
  filters: ChangeFilters;
  baseUrl: string | null;
}) {
  if (!dialog.selected) return null;
  return (
    <ChangeBarRecordsDialog
      params={dialog.selected.params}
      title={dialog.selected.title}
      measureHeader={dialog.selected.header}
      colour={dialog.selected.colour}
      ink={dialog.selected.colour ? readableInk(dialog.selected.colour) : undefined}
      offset={dialog.offset}
      onOffset={dialog.setOffset}
      onClose={dialog.close}
      range={filters.range}
      team={filters.team}
      baseUrl={baseUrl}
      natureColour={colourForType}
    />
  );
}
