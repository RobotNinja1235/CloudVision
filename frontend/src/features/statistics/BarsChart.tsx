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

/**
 * One horizontal bar per category, as every card in the statistics family draws it.
 *
 * The Change dashboard's team chart, generalised: the other three dashboards
 * plot a team, a priority, an urgency, a state or a service, and each of those
 * is the same picture - a name, a bar, the exact value beside it. One component
 * is what keeps four dashboards reading as one product.
 *
 * Left-to-right inside an RTL page, as in the reference: the category axis is on
 * the left and every bar grows away from it, because the charting library
 * positions ticks and value labels from the container's direction and inheriting
 * RTL drew both on top of the bars they belong to.
 *
 * The value is written beside each bar, in the page's own wording, so the axis
 * gives a magnitude and the label gives the number. Colour carries meaning or
 * nothing: a bar is amber when its name cannot be vouched for, and the label
 * beside it says so in words as well.
 */

const GRID_COLOUR = "#e4ecf7";

/** The product's chart blue. */
export const BAR_COLOUR = "#1877e8";

/** A name CloudVision cannot vouch for. A warning about the label, never a severity. */
export const UNRESOLVED_COLOUR = "#c28a00";

export interface BarDatum {
  label: string;
  value: number;
  /** What is written at the end of the bar. Defaults to the value. */
  text?: string;
  /** This bar's own colour. Defaults to the chart's. */
  colour?: string;
}

/**
 * The numeric axis maximum: the largest bar, plus room for its label.
 *
 * Recharts picks a "nice" bound that often already clears the label - fifteen
 * becomes sixteen - but a maximum that is already round, like four or twenty,
 * becomes itself, and that bar then runs under the text at the end of the plot.
 */
function headroom(dataMax: number): number {
  return Math.max(1, Math.ceil(dataMax * 1.18));
}

export function BarsChart({
  bars,
  caption,
  name,
  labelWidth = 128,
}: {
  bars: BarDatum[];
  /** What the numeric axis is measured in, said in words under the plot. */
  caption: string;
  /** The series' name, for the tooltip. */
  name: string;
  /** Wide enough for a real label; the chart grows rather than truncating it. */
  labelWidth?: number;
}) {
  const data = bars.map((bar) => ({ ...bar, text: bar.text ?? String(bar.value) }));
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
              allowDecimals={false}
              domain={[0, headroom]}
              tickLine={false}
              axisLine={{ stroke: GRID_COLOUR }}
            />
            <YAxis
              type="category"
              dataKey="label"
              tickLine={false}
              axisLine={{ stroke: GRID_COLOUR }}
              width={labelWidth}
            />
            <Tooltip
              cursor={{ fill: "rgba(22, 104, 220, 0.06)" }}
              formatter={(_value, _name, item) => (item?.payload as { text?: string })?.text}
            />
            <Bar {...chartMotion()} dataKey="value" name={name} fill={BAR_COLOUR} barSize={24}>
              {data.map((bar, index) => (
                <Cell key={`${bar.label}-${index}`} fill={bar.colour ?? BAR_COLOUR} />
              ))}
              <LabelList dataKey="text" position="right" className="chart__value" />
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
      <p className="chart__caption">{caption}</p>
    </div>
  );
}
