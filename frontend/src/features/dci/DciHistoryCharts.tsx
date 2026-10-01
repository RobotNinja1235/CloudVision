import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { DataTable } from "@/features/analytics/DataTable";
import { chartMotion } from "@/features/analytics/motion";

import type { DciChartPoint } from "./history";

/**
 * The DCI history charts - what the configured source can actually support.
 *
 * The source reports up/down status and nothing else, so the history is about
 * status: how many circuits were seen down in each period, and how many new
 * outages began. Throughput, utilisation and latency have no chart because the
 * source has no such series, and a chart with an invented series is worse than
 * none.
 *
 * **No evidence is not zero.** A period with no observation at all is `null`
 * in the data and is drawn as a full-height grey bar named "no observations",
 * where a real zero draws nothing above the floor. The two used to be told apart
 * by a coverage line on the same axis, which squeezed the bars that matter to a
 * few pixels against it.
 *
 * Laid out for RTL like the other trend charts: time runs right to left and the
 * numeric axis sits on the right.
 */

// The state palette's own hues: a line down is the outage red, a start the
// at-risk orange, and no evidence the neutral grey - so a bar here is the colour
// the same fact has on the map above.
const DOWN_COLOUR = "#c4121f";
const STARTS_COLOUR = "#d9650f";
const GAP_COLOUR = "#e3e8f0";
const GRID_COLOUR = "#e6ebf3";
const TICK = { fill: "#5b6679", fontSize: 12 } as const;
const NO_OBSERVATIONS = "אין תצפיות";

type Measured = "linesDown" | "starts";

function tooltipLabelOf(_label: unknown, payload: readonly { payload?: DciChartPoint }[]): string {
  const point = payload[0]?.payload;
  if (!point) return "";
  return point.linesObserved === null ? `${point.fullLabel} · ${NO_OBSERVATIONS}` : point.fullLabel;
}

function StatusBars({
  points,
  dataKey,
  name,
  colour,
}: {
  points: DciChartPoint[];
  dataKey: Measured;
  name: string;
  colour: string;
}) {
  const peak = Math.max(1, ...points.map((point) => point[dataKey] ?? 0));
  const data = points.map((point) => ({ ...point, gap: point[dataKey] === null ? peak : null }));
  return (
    <ResponsiveContainer width="100%" height={260}>
      <BarChart data={data} margin={{ top: 10, right: 6, bottom: 4, left: 6 }} barCategoryGap="18%">
        <CartesianGrid stroke={GRID_COLOUR} strokeDasharray="2 5" vertical={false} />
        <XAxis
          dataKey="label"
          reversed
          minTickGap={18}
          tick={TICK}
          tickLine={false}
          axisLine={{ stroke: GRID_COLOUR }}
        />
        <YAxis
          allowDecimals={false}
          orientation="right"
          width={34}
          domain={[0, peak]}
          tick={TICK}
          tickLine={false}
          axisLine={false}
        />
        <Tooltip
          labelFormatter={tooltipLabelOf}
          cursor={{ fill: "rgba(47, 111, 214, 0.07)" }}
          contentStyle={{
            borderRadius: 10,
            borderColor: GRID_COLOUR,
            boxShadow: "0 6px 20px rgba(20, 40, 90, 0.12)",
          }}
        />
        <Legend iconType="circle" iconSize={9} wrapperStyle={{ paddingTop: 6, fontSize: 12.5 }} />
        <Bar
          {...chartMotion()}
          dataKey={dataKey}
          stackId="bucket"
          name={name}
          fill={colour}
          radius={[5, 5, 0, 0]}
          maxBarSize={26}
        />
        <Bar
          {...chartMotion()}
          dataKey="gap"
          stackId="bucket"
          name={NO_OBSERVATIONS}
          fill={GAP_COLOUR}
          radius={[5, 5, 0, 0]}
          maxBarSize={26}
          tooltipType="none"
        />
      </BarChart>
    </ResponsiveContainer>
  );
}

export function DciLinesDownChart({
  points,
  caption,
}: {
  points: DciChartPoint[];
  caption: string;
}) {
  return (
    <>
      <StatusBars
        points={points}
        dataKey="linesDown"
        name="קווים שנצפו למטה"
        colour={DOWN_COLOUR}
      />
      <DataTable
        caption={caption}
        columns={["פרק זמן", "קווים שנצפו", "מתוכם נצפו למטה"]}
        rows={points.map((point) => [
          point.fullLabel,
          point.linesObserved ?? NO_OBSERVATIONS,
          point.linesDown ?? "—",
        ])}
      />
    </>
  );
}

export function DciOutageStartsChart({
  points,
  caption,
}: {
  points: DciChartPoint[];
  caption: string;
}) {
  return (
    <>
      <StatusBars points={points} dataKey="starts" name="נפילות שהתחילו" colour={STARTS_COLOUR} />
      <DataTable
        caption={caption}
        columns={["פרק זמן", "נפילות שהתחילו"]}
        rows={points.map((point) => [point.fullLabel, point.starts ?? NO_OBSERVATIONS])}
      />
    </>
  );
}
