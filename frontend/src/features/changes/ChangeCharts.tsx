import { useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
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

import type { ChangeFilters } from "./useChangeFilters";

/**
 * The three completed-activity charts, and the two tables beneath two of them.
 *
 * Every one of these reads an endpoint that filters `u_state = 3` in SQL. None
 * of them filters here: a chart that removed unfinished rows in React would
 * disagree with its own API, and the disagreement would only be visible to
 * whoever thought to compare them.
 *
 * Horizontal bars throughout. Team names are the axis, they are long, and a
 * vertical axis gives them room to be read rather than rotated.
 */

const AXIS_COLOUR = "#64748b";
const BAR_COLOUR = "#2563eb";
const OVERRUN_COLOUR = "#b45309";

/** A palette for the classification stack, reused deterministically. */
const TYPE_COLOURS = [
  "#2563eb",
  "#0891b2",
  "#7c3aed",
  "#b45309",
  "#15803d",
  "#be123c",
  "#a16207",
  "#475569",
];

/** Seconds as a readable duration. The unit adapts; the value never rounds to nothing. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "—";
  const total = Math.round(seconds);
  if (total === 0) return "0 דק׳";
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) return hours > 0 ? `${days} ימים ${hours} ש׳` : `${days} ימים`;
  if (hours > 0) return minutes > 0 ? `${hours} ש׳ ${minutes} דק׳` : `${hours} ש׳`;
  return `${minutes} דק׳`;
}

export function formatPercent(value: string | number | null): string {
  if (value === null) return "—";
  const numeric = typeof value === "string" ? Number(value) : value;
  return Number.isFinite(numeric) ? `${numeric.toFixed(2)}%` : "—";
}

/**
 * A panel with a title, a muted subtitle, and its own loading/error states.
 *
 * `children` are gated on the chart's query. `footer` is not, and that is the
 * whole point of it: the Top-10 disclosure beneath two of these panels reads a
 * *different* endpoint, and gating it on the chart's query made one request's
 * outcome stand in for the other's. A panel is a layout, not a claim that
 * everything inside it came from one call.
 */
function ChartPanel({
  title,
  subtitle,
  isLoading,
  isError,
  isEmpty,
  children,
  footer,
}: {
  title: string;
  subtitle: string;
  isLoading: boolean;
  isError: boolean;
  isEmpty: boolean;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <section className="panel" aria-label={title}>
      <header className="panel__header">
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

/** A disclosure holding a Top-10 table. */
function Expandable({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="panel__disclosure">
      <button
        type="button"
        className="panel__disclosure-toggle"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        {open ? "הסתר נתונים" : "הצג נתונים"}
      </button>
      {open ? <div className="panel__disclosure-body">{children}</div> : null}
    </div>
  );
}

/**
 * The Top-10 table, answering for its own request.
 *
 * Three states, because they mean different things to whoever is looking: a
 * failure is an outage to chase, no rows is a quiet range, and pending is
 * neither. Previously only "no rows" existed - a failed Top request left
 * `activities` undefined, the table saw an empty array, and the outage was
 * displayed as the sentence "no activities finished in the selected range".
 * That sentence is a claim about the data, and it was being made with no data
 * at all.
 *
 * Deliberately not worded like the panel's own error. An operator seeing a
 * chart drawn above and an error below should be able to tell which of the two
 * requests failed.
 */
function TopSection({
  isPending,
  isError,
  rows,
  columns,
}: {
  isPending: boolean;
  isError: boolean;
  rows: TopActivity[];
  columns: { header: string; cell: (row: TopActivity) => ReactNode }[];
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
  return <TopTable rows={rows} columns={columns} />;
}

function TopTable({
  rows,
  columns,
}: {
  rows: TopActivity[];
  columns: { header: string; cell: (row: TopActivity) => ReactNode }[];
}) {
  if (rows.length === 0) {
    return <p className="panel__state">אין פעילויות שהסתיימו בטווח שנבחר.</p>;
  }
  return (
    <div className="table-scroll">
      <table className="data-table">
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
                <td key={column.header}>{column.cell(row)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function TeamBarChart({
  data,
  colour,
  format,
}: {
  data: { team: string; value: number | null }[];
  colour: string;
  format: (value: number | null) => string;
}) {
  return (
    <div className="chart" style={{ height: Math.max(160, data.length * 48 + 40) }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 24, bottom: 8, left: 8 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          <XAxis type="number" stroke={AXIS_COLOUR} tickFormatter={(v) => format(Number(v))} />
          <YAxis
            type="category"
            dataKey="team"
            stroke={AXIS_COLOUR}
            // Wide enough for a real team name; the chart grows rather than
            // truncating the label that identifies the bar.
            width={160}
          />
          <Tooltip formatter={(value) => format(Number(value))} />
          <Bar dataKey="value" fill={colour} radius={[0, 4, 4, 0]} />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function AverageDelayChart({ filters }: { filters: ChangeFilters }) {
  const query = useDelayByTeam(filters.range, filters.team);
  const top = useTopDelay(filters.range, filters.team);
  const teams = query.data?.teams ?? [];

  return (
    <ChartPanel
      title="איחור ממוצע לפי צוות"
      subtitle="הצוותים שסיימו את הפעילויות הכי הרבה זמן אחרי השעה שתוכננה."
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={teams.length === 0}
      footer={
        <Expandable>
          <TopSection
            isPending={top.isPending}
            isError={top.isError}
            rows={top.data?.activities ?? []}
            columns={[
              { header: "מספר", cell: (row) => row.number ?? "—" },
              { header: "תיאור", cell: (row) => row.short_description ?? "—" },
              { header: "צוות", cell: (row) => row.team },
              { header: "סיום מתוכנן", cell: (row) => row.planned_end?.slice(0, 10) ?? "—" },
              { header: "סיום בפועל", cell: (row) => row.actual_end?.slice(0, 10) ?? "—" },
              { header: "איחור", cell: (row) => formatDuration(row.delay_seconds) },
            ]}
          />
        </Expandable>
      }
    >
      <TeamBarChart data={teams} colour={BAR_COLOUR} format={formatDuration} />
    </ChartPanel>
  );
}

export function AverageOverrunChart({ filters }: { filters: ChangeFilters }) {
  const query = useOverrunByTeam(filters.range, filters.team);
  const top = useTopOverrun(filters.range, filters.team);
  const teams = query.data?.teams ?? [];

  return (
    <ChartPanel
      title="חריגה ממוצעת מהזמן לפי צוות"
      subtitle="הצוותים שהפעילויות שלהם נמשכו הכי הרבה מהזמן המתוכנן."
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={teams.length === 0}
      footer={
        <Expandable>
          <TopSection
            isPending={top.isPending}
            isError={top.isError}
            rows={top.data?.activities ?? []}
            columns={[
              { header: "מספר", cell: (row) => row.number ?? "—" },
              { header: "תיאור", cell: (row) => row.short_description ?? "—" },
              { header: "צוות", cell: (row) => row.team },
              {
                header: "משך מתוכנן",
                cell: (row) => formatDuration(row.planned_duration_seconds),
              },
              { header: "משך בפועל", cell: (row) => formatDuration(row.actual_duration_seconds) },
              { header: "חריגה", cell: (row) => formatPercent(row.percents_exceeded) },
            ]}
          />
        </Expandable>
      }
    >
      <TeamBarChart
        data={teams}
        colour={OVERRUN_COLOUR}
        format={(value) => (value === null ? "—" : `${value.toFixed(2)}%`)}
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
      title="סוגי הפעילויות לפי צוות"
      subtitle="סוג הפעילות מחושב באמצעות מודל AI ולא נמצא ב-ServiceNow."
      isLoading={query.isPending}
      isError={query.isError}
      isEmpty={rows.length === 0}
    >
      <div className="chart" style={{ height: Math.max(180, rows.length * 52 + 60) }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} layout="vertical" margin={{ top: 8, right: 24, bottom: 8, left: 8 }}>
            <CartesianGrid strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" stroke={AXIS_COLOUR} allowDecimals={false} />
            <YAxis type="category" dataKey="team" stroke={AXIS_COLOUR} width={160} />
            <Tooltip />
            <Legend />
            {labels.map((label, index) => (
              <Bar
                key={label}
                dataKey={label}
                stackId="types"
                name={label}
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
      {/* A text legend beside the chart's own.

          Recharts draws its legend into SVG, which a screen reader announces
          as nothing and which disappears entirely at small sizes. The
          categories are the point of this chart, so they are also stated as
          text - including "לא סווג", which must be visibly distinct from the
          seven the model can actually produce. */}
      <ul className="type-legend">
        {labels.map((label, index) => (
          <li key={label} className="type-legend__item">
            <span
              className="type-legend__swatch"
              style={{ backgroundColor: TYPE_COLOURS[index % TYPE_COLOURS.length] }}
              aria-hidden="true"
            />
            {label}
          </li>
        ))}
      </ul>
    </ChartPanel>
  );
}
