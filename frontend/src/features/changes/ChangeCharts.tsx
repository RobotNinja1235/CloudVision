import { useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  ResponsiveContainer,
  Tooltip,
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
  formatDuration,
  formatHours,
  formatPercent,
} from "./formatting";
import { BarsIcon, ChevronIcon, ClockIcon } from "./icons";
import { buildServiceNowRecordUrl } from "./serviceNowLinks";
import type { ChangeFilters } from "./useChangeFilters";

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
 * The classification palette, in the reference's order.
 *
 * Applied by index into the label list the API returns, which is sorted, so a
 * category keeps its colour between renders and between users.
 *
 * Seven entries for the seven categories of the Phase 15.1 taxonomy, and no
 * eighth. There is no "unclassified" slot because there is no unclassified
 * category: the API groups on the *effective* change type, which falls back to
 * `תחזוקה` for anything a model has not labelled, so every completed activity
 * arrives inside the taxonomy. Whether a given `תחזוקה` was chosen or defaulted
 * is a provenance question, and provenance is not a colour on a bar.
 *
 * An earlier version of this palette carried a grey eighth entry "for
 * `לא סווג`". Nothing sent that label - but reserving a colour for it was an
 * invitation to start.
 */
const TYPE_COLOURS = ["#1877e8", "#1ec8d8", "#8b2fe0", "#f472b6", "#15803d", "#f59e0b", "#be123c"];

/**
 * A card with a title, a muted subtitle, and its own loading/error states.
 *
 * `children` are gated on the chart's query. `footer` is not, and that is the
 * whole point of it: the Top table beneath two of these cards reads a
 * *different* endpoint, and gating it on the chart's query made one request's
 * outcome stand in for the other's. A card is a layout, not a claim that
 * everything inside it came from one call.
 */
function ChartPanel({
  title,
  subtitle,
  icon,
  isLoading,
  isError,
  isEmpty,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  icon: ReactNode;
  isLoading: boolean;
  isError: boolean;
  isEmpty: boolean;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <section className="panel" aria-label={title}>
      <header className="panel__header">
        {/* Before the title, so the mark sits at the leading edge of the
            heading line as it does in the reference. */}
        {icon}
        <h2 className="panel__title">{title}</h2>
        <p className="panel__subtitle">{subtitle}</p>
      </header>
      {isError ? (
        // A failure and an empty result are different states and stay
        // different: turning one into the other hides an outage as a quiet
        // zero.
        <p className="panel__state panel__state--error" role="alert">
          לא הצלחתי לטעון את הנתונים.
        </p>
      ) : isLoading ? (
        <p className="panel__state">טוען…</p>
      ) : isEmpty ? (
        <p className="panel__state">אין נתונים בטווח שנבחר.</p>
      ) : (
        children
      )}
      {footer}
    </section>
  );
}

/**
 * The Top table's own titled section, open by default.
 *
 * Open, because the reference shows the rows: they are half of what each
 * analytics card is for, and a reader who has to click to see them will mostly
 * not. Still collapsible, because the table is long and the two cards are meant
 * to be comparable side by side.
 *
 * The heading is a button rather than a heading with a button in it, so the
 * whole bar is the target and its accessible name is the title a reader sees.
 */
function TopPanel({ title, children }: { title: string; children: ReactNode }) {
  const [open, setOpen] = useState(true);
  return (
    <section className="top-panel">
      <button
        type="button"
        className="top-panel__toggle"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span className="top-panel__title">{title}</span>
        <ChevronIcon className={`top-panel__chevron${open ? "" : " top-panel__chevron--closed"}`} />
      </button>
      {open ? <div className="top-panel__body">{children}</div> : null}
    </section>
  );
}

/**
 * The Top table, answering for its own request.
 *
 * Three states, because they mean different things to whoever is looking: a
 * failure is an outage to chase, no rows is a quiet range, and pending is
 * neither. Previously only "no rows" existed - a failed Top request left
 * `activities` undefined, the table saw an empty array, and the outage was
 * displayed as the sentence "no activities finished in the selected range".
 * That sentence is a claim about the data, and it was being made with no data
 * at all.
 *
 * Deliberately not worded like the card's own error. An operator seeing a
 * chart drawn above and an error below should be able to tell which of the two
 * requests failed.
 */
function TopSection({
  isPending,
  isError,
  rows,
  columns,
  variant,
}: {
  isPending: boolean;
  isError: boolean;
  rows: TopActivity[];
  columns: TopColumn[];
  /** Which of the two tables this is; they size their columns differently. */
  variant: "overrun" | "delay";
}) {
  if (isError) {
    return (
      <p className="panel__state panel__state--error" role="alert">
        לא הצלחתי לטעון את רשימת הפעילויות.
      </p>
    );
  }
  if (isPending) {
    return <p className="panel__state">טוען…</p>;
  }
  return <TopTable rows={rows} columns={columns} variant={variant} />;
}

interface TopColumn {
  header: string;
  cell: (row: TopActivity) => ReactNode;
  /** Marks the column the panel is ranked by; drawn in the alert colour. */
  flag?: boolean;
}

function TopTable({
  rows,
  columns,
  variant,
}: {
  rows: TopActivity[];
  columns: TopColumn[];
  variant: "overrun" | "delay";
}) {
  if (rows.length === 0) {
    return <p className="panel__state">אין פעילויות שהסתיימו בטווח שנבחר.</p>;
  }
  return (
    <div className="table-scroll">
      <table className={`top-table top-table--${variant}`}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.header} scope="col">
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.sys_id}>
              {columns.map((column) => (
                <td key={column.header} className={column.flag ? "top-table__flag" : undefined}>
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * The record number, as a link into the ServiceNow form.
 *
 * Plain text when no instance is configured, for the same reason the lifecycle
 * strip drops its links: a link to nowhere looks like it should work.
 */
function RecordNumber({ row, baseUrl }: { row: TopActivity; baseUrl: string | null }) {
  const href = buildServiceNowRecordUrl(baseUrl, row.sys_id);
  if (!row.number) return <>—</>;
  if (!href) return <>{row.number}</>;
  return (
    <a className="top-table__record" href={href} target="_blank" rel="noopener noreferrer">
      {row.number}
    </a>
  );
}

/**
 * The activity's own name, on one line.
 *
 * Real names are a sentence long and the table is meant to be scanned across
 * two cards at once, so the column takes the largest share of the table and
 * overflows what still does not fit to an ellipsis. The full text stays
 * reachable: it is the element's `title`, and the row's number links to the
 * record that carries it.
 *
 * The value is `short_description`, which is what ServiceNow calls the field
 * and what the API returns. Only the column's name changed - a Change's short
 * description *is* the activity's name to everyone reading this dashboard.
 */
function Description({ row }: { row: TopActivity }) {
  if (!row.short_description) return <>—</>;
  return (
    <span className="top-table__description" title={row.short_description}>
      {row.short_description}
    </span>
  );
}

/**
 * A date and time, isolated from the direction of the cell around it.
 *
 * `<bdi>` and not a `<span dir="ltr">`: the element exists precisely to stop a
 * run of neutral characters inside it from being reordered by the surrounding
 * paragraph, which is what turns `04/09/2026 15:17` into `15:17 04/09/2026`.
 */
function Stamp({ iso, timezone }: { iso: string | null; timezone: string }) {
  return <bdi>{formatDateTime(iso, timezone)}</bdi>;
}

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
}: {
  data: TeamBar[];
  caption: string;
  tickFormat: (value: number) => string;
}) {
  return (
    <div className="chart">
      <div className="chart__plot" style={{ height: data.length * 42 + 46 }}>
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
            />
            <Tooltip
              cursor={{ fill: "rgba(22, 104, 220, 0.06)" }}
              formatter={(_value, _name, item) => (item?.payload as TeamBar | undefined)?.label}
            />
            <Bar dataKey="axis" fill={BAR_COLOUR} barSize={24} isAnimationActive={false}>
              {/* The exact value, beside the bar. The axis gives a magnitude;
                  this gives the number, in the units the rest of the page
                  writes them in. */}
              <LabelList dataKey="label" position="right" className="chart__value" />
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
  const teams = query.data?.teams ?? [];

  return (
    <ChartPanel
      title={OVERRUN_TITLE}
      subtitle={OVERRUN_SUBTITLE}
      icon={<ClockIcon className="panel__mark" />}
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={teams.length === 0}
      footer={
        <TopPanel title={TOP_OVERRUN_TITLE}>
          <TopSection
            variant="overrun"
            isPending={top.isPending}
            isError={top.isError}
            rows={top.data?.activities ?? []}
            columns={[
              { header: "מספר", cell: (row) => <RecordNumber row={row} baseUrl={baseUrl} /> },
              { header: ACTIVITY_NAME_HEADER, cell: (row) => <Description row={row} /> },
              { header: "צוות", cell: (row) => row.team },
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
      />
    </ChartPanel>
  );
}

export function AverageDelayChart({ filters }: { filters: ChangeFilters }) {
  const query = useDelayByTeam(filters.range, filters.team);
  const top = useTopDelay(filters.range, filters.team);
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const teams = query.data?.teams ?? [];

  return (
    <ChartPanel
      title={DELAY_TITLE}
      subtitle={DELAY_SUBTITLE}
      icon={<ClockIcon className="panel__mark" />}
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={teams.length === 0}
      footer={
        <TopPanel title={TOP_DELAY_TITLE}>
          <TopSection
            variant="delay"
            isPending={top.isPending}
            isError={top.isError}
            rows={top.data?.activities ?? []}
            columns={[
              { header: "מספר", cell: (row) => <RecordNumber row={row} baseUrl={baseUrl} /> },
              { header: ACTIVITY_NAME_HEADER, cell: (row) => <Description row={row} /> },
              { header: "צוות", cell: (row) => row.team },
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
          axis: team.value === null ? null : team.value / 3600,
          label: formatHours(team.value),
        }))}
        caption="איחור ממוצע (שעות)"
        tickFormat={(value) => String(Math.round(value * 10) / 10)}
      />
    </ChartPanel>
  );
}

export function ChangeTypeByTeamChart({ filters }: { filters: ChangeFilters }) {
  const query = useTypesByTeam(filters.range, filters.team);
  const labels = query.data?.labels ?? [];
  const rows = (query.data?.teams ?? []).map((team) => ({
    team: team.team,
    ...team.counts,
  }));

  return (
    <ChartPanel
      title={TYPES_TITLE}
      subtitle={TYPES_SUBTITLE}
      icon={<BarsIcon className="panel__mark" />}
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
          {labels.map((label, index) => (
            <li key={label} className="type-legend__item">
              {label}
              <span
                className="type-legend__swatch"
                style={{ backgroundColor: TYPE_COLOURS[index % TYPE_COLOURS.length] }}
                aria-hidden="true"
              />
            </li>
          ))}
        </ul>
        <div className="chart chart--stacked">
          <div className="chart__plot" style={{ height: rows.length * 32 + 50 }}>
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
                />
                <Tooltip cursor={{ fill: "rgba(22, 104, 220, 0.06)" }} />
                {labels.map((label, index) => (
                  <Bar
                    key={label}
                    dataKey={label}
                    stackId="types"
                    name={label}
                    barSize={18}
                    isAnimationActive={false}
                    fill={TYPE_COLOURS[index % TYPE_COLOURS.length]}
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
    </ChartPanel>
  );
}
