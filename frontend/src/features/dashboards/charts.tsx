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

import { chartMotion } from "@/features/analytics/motion";
import type { NatureTeam, NatureValue } from "@/types/dashboards";
import { resolveTeamLabel } from "@/features/teams/identity";

import { niceAxis } from "./axis";
import { NATURE_COLOURS } from "./constants";

/**
 * The three pages' charts.
 *
 * Every plot is left-to-right inside an RTL page, as in the references: the category axis is on the
 * left and every bar grows away from it. The charting library positions ticks and value labels from
 * the container's direction, and inheriting RTL drew both on top of the bars they belong to. The
 * Hebrew caption below the plot stays RTL.
 *
 * The exact value is written beside each bar, in the page's own wording, so the axis gives a
 * magnitude and the label gives the number. Bars are drawn in the product's chart blue; a colour
 * means something or nothing, and the only chart here that uses several (the nature of a problem)
 * keys each colour to its category, never to its position in the data.
 */

const GRID = "#e4ecf7";

/** The chart blue the three references draw their bars in. */
export const BAR_BLUE = "#1677f2";

export interface BarDatum {
  label: string;
  value: number;
  /** What is written at the end of the bar. Defaults to the value. */
  text?: string;
}

/**
 * The exact numbers behind a chart, as a real table a screen reader can read.
 *
 * A bar encodes a value as a length, and reading it back needs eyes and an estimate. The table is
 * visually hidden rather than disclosed: the references draw no "show data" control, and the
 * people who need it do not need a control to find it.
 */
function ChartData({
  caption,
  columns,
  rows,
}: {
  caption: string;
  columns: readonly string[];
  rows: readonly (readonly (string | number)[])[];
}) {
  return (
    <table className="visually-hidden">
      <caption>{caption}</caption>
      <thead>
        <tr>
          {columns.map((column) => (
            <th key={column} scope="col">
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={`${row[0]}-${index}`}>
            {row.map((cell, cellIndex) =>
              cellIndex === 0 ? (
                <th key={cellIndex} scope="row">
                  {cell}
                </th>
              ) : (
                <td key={cellIndex}>{cell}</td>
              ),
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function HorizontalBars({
  bars,
  caption,
  name,
  colour = BAR_BLUE,
  barSize = 28,
  rowHeight = 52,
  labelWidth = 110,
  decimals = false,
  tickFormat,
}: {
  bars: BarDatum[];
  /** What the numeric axis is measured in, said in words under the plot. */
  caption: string;
  /** The series' name, for the tooltip. */
  name: string;
  colour?: string;
  barSize?: number;
  /** The height of one category's row, bar and gap together. */
  rowHeight?: number;
  /** Wide enough for a real label; the chart grows rather than truncating it. */
  labelWidth?: number;
  /** Whether the axis may show fractions - for a scale of 0-3 hours it must. */
  decimals?: boolean;
  tickFormat?: (value: number) => string;
}) {
  const data = bars.map((bar) => ({ ...bar, text: bar.text ?? String(bar.value) }));
  const axis = niceAxis(Math.max(...data.map((bar) => bar.value), 0));
  return (
    <div className="chart ops-chart">
      <div className="chart__plot" style={{ height: data.length * rowHeight + 44 }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={data}
            layout="vertical"
            margin={{ top: 4, right: 64, bottom: 2, left: 4 }}
          >
            <CartesianGrid horizontal={false} stroke={GRID} />
            <XAxis
              type="number"
              allowDecimals={decimals}
              domain={[0, axis.max]}
              ticks={axis.ticks}
              tickLine={false}
              axisLine={{ stroke: GRID }}
              tickFormatter={tickFormat}
            />
            <YAxis
              type="category"
              dataKey="label"
              tickLine={false}
              axisLine={{ stroke: GRID }}
              width={labelWidth}
              interval={0}
            />
            <Tooltip
              cursor={{ fill: "rgba(22, 104, 220, 0.06)" }}
              formatter={(_value, _name, item) => (item?.payload as { text?: string })?.text}
            />
            <Bar {...chartMotion()} dataKey="value" name={name} fill={colour} barSize={barSize}>
              {data.map((bar, index) => (
                <Cell key={`${bar.label}-${index}`} fill={colour} />
              ))}
              <LabelList dataKey="text" position="right" className="chart__value" />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <p className="chart__caption">{caption}</p>
      <ChartData
        caption={name}
        columns={["קטגוריה", "ערך"]}
        rows={data.map((bar) => [bar.label, bar.text])}
      />
    </div>
  );
}

/**
 * The nature of the problems, by team: one stacked bar per team, one colour per nature.
 *
 * Only the natures that appear are drawn and listed, in the vocabulary's own order, and a nature
 * keeps its colour whichever teams have it. The legend is a list a screen reader can read - the
 * bars are not the only place the categories are named.
 */
export function NatureStack({ teams, natures }: { teams: NatureTeam[]; natures: NatureValue[] }) {
  const rows = teams.map((team) => ({
    label: resolveTeamLabel(team),
    ...Object.fromEntries(team.natures.map((nature) => [nature.key, nature.count])),
  }));
  const stackAxis = niceAxis(Math.max(...teams.map((team) => team.total), 1));

  return (
    <div className="ops-nature">
      <ul
        className="ops-nature__legend"
        aria-label="מקרא מהות התקלה"
        style={{ gridTemplateRows: `repeat(${Math.ceil(natures.length / 2)}, auto)` }}
      >
        {natures.map((nature) => (
          <li key={nature.key} className="ops-nature__item">
            <span
              className="ops-nature__swatch"
              style={{ backgroundColor: NATURE_COLOURS[nature.key] ?? NATURE_COLOURS.other }}
              aria-hidden="true"
            />
            {nature.label}
          </li>
        ))}
      </ul>

      <div className="chart ops-chart ops-nature__chart">
        <div className="chart__plot" style={{ height: rows.length * 30 + 52 }}>
          <ResponsiveContainer width="100%" height="100%">
            <BarChart
              data={rows}
              layout="vertical"
              margin={{ top: 4, right: 24, bottom: 2, left: 4 }}
            >
              <CartesianGrid horizontal={false} stroke={GRID} />
              <XAxis
                type="number"
                allowDecimals={false}
                domain={[0, stackAxis.max]}
                ticks={stackAxis.ticks}
                tickLine={false}
                axisLine={{ stroke: GRID }}
              />
              <YAxis
                type="category"
                dataKey="label"
                tickLine={false}
                axisLine={{ stroke: GRID }}
                width={110}
                interval={0}
              />
              <Tooltip cursor={{ fill: "rgba(22, 104, 220, 0.06)" }} />
              {natures.map((nature) => (
                <Bar
                  {...chartMotion()}
                  key={nature.key}
                  dataKey={nature.key}
                  name={nature.label}
                  stackId="nature"
                  fill={NATURE_COLOURS[nature.key] ?? NATURE_COLOURS.other}
                  barSize={16}
                />
              ))}
            </BarChart>
          </ResponsiveContainer>
        </div>
        <p className="chart__caption">מספר תקלות</p>
        <ChartData
          caption="מהות התקלות לפי צוות"
          columns={["צוות", ...natures.map((nature) => nature.label)]}
          rows={teams.map((team) => [
            resolveTeamLabel(team),
            ...natures.map(
              (nature) => team.natures.find((value) => value.key === nature.key)?.count ?? 0,
            ),
          ])}
        />
      </div>
    </div>
  );
}
