import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { DataTable } from "@/features/analytics/DataTable";
import type {
  PriorityBucket,
  RequestTeamBucket,
  StateBucket,
  TrendPoint,
  UrgencyBucket,
} from "@/types/requests";

import { formatBucket, requestTeamLabel } from "./formatting";
import { chartMotion } from "@/features/analytics/motion";
import { BarsChart, UNRESOLVED_COLOUR } from "@/features/statistics/BarsChart";
import { isNamedTeam } from "@/features/teams/identity";

/**
 * The Request dashboard's charts.
 *
 * Four rules shared by all of them.
 *
 * **Charts are laid out as the Change dashboard's are.** One bar per category,
 * the exact value written beside it, drawn by the shared `BarsChart` - so a
 * team, an urgency and a state read as the same picture on every dashboard.
 *
 * **Every chart carries its exact numbers.** An SVG is a picture of the data,
 * not the data — unreadable to a screen reader and approximate to everyone
 * else. Each chart is followed by the same values as a real table.
 *
 * **No bucket is invented and none is dropped.** A state, urgency or priority
 * CloudVision cannot name still appears with its number; a quiet trend bucket
 * is a visible zero.
 *
 * **No colour ramp encodes severity.** Bars are one colour on purpose. Shading
 * urgency 1 red and urgency 5 green would assert a hierarchy the source has not
 * established — and this dashboard reports how work was *marked*, not how
 * serious it was. The one colour that is not the default marks a team label
 * CloudVision cannot vouch for, and the label says so in words as well.
 */

const TREND_COLOUR = "#a32020";

export function RequestTeamChart({
  teams,
  caption,
}: {
  teams: RequestTeamBucket[];
  caption: string;
}) {
  return (
    <>
      <BarsChart
        name="בקשות"
        caption="בקשות שנפתחו בטווח"
        // Wide enough for "צוות לא ממופה · 1a2b3c4d": the chart grows rather
        // than truncating the label that identifies the bar.
        labelWidth={190}
        bars={teams.map((team) => ({
          label: requestTeamLabel(team),
          value: team.count,
          colour: isNamedTeam(team) ? undefined : UNRESOLVED_COLOUR,
        }))}
      />
      <DataTable
        caption={caption}
        columns={["צוות", "מספר בקשות"]}
        rows={teams.map((team) => [requestTeamLabel(team), team.count])}
      />
    </>
  );
}

/**
 * One raw numeric dimension — urgency, priority or state.
 *
 * Shared because the three are the same shape and the same contract: a raw
 * nullable integer, a neutral label the server produced, and a count. The
 * server's ordering is authoritative and nothing here re-sorts.
 */
function RawValueChart({
  buckets,
  caption,
  valueColumn,
  axisCaption,
}: {
  buckets: { label: string; count: number }[];
  caption: string;
  valueColumn: string;
  axisCaption: string;
}) {
  return (
    <>
      <BarsChart
        name="בקשות"
        caption={axisCaption}
        bars={buckets.map((bucket) => ({ label: bucket.label, value: bucket.count }))}
      />
      <DataTable
        caption={caption}
        columns={[valueColumn, "מספר בקשות"]}
        rows={buckets.map((bucket) => [bucket.label, bucket.count])}
      />
    </>
  );
}

export function RequestUrgencyChart({
  urgencies,
  caption,
}: {
  urgencies: UrgencyBucket[];
  caption: string;
}) {
  return (
    <RawValueChart
      buckets={urgencies}
      caption={caption}
      valueColumn="דחיפות"
      axisCaption="בקשות שנפתחו בטווח"
    />
  );
}

export function RequestPriorityChart({
  priorities,
  caption,
}: {
  priorities: PriorityBucket[];
  caption: string;
}) {
  return (
    <RawValueChart
      buckets={priorities}
      caption={caption}
      valueColumn="עדיפות"
      axisCaption="בקשות שנפתחו בטווח"
    />
  );
}

export function RequestStateChart({ states, caption }: { states: StateBucket[]; caption: string }) {
  return (
    <RawValueChart
      buckets={states}
      caption={caption}
      valueColumn="מצב"
      axisCaption="בקשות פתוחות כעת"
    />
  );
}

export function RequestTrendChart({
  points,
  seriesLabel,
  timezone,
  caption,
}: {
  points: TrendPoint[];
  seriesLabel: string;
  timezone: string;
  caption: string;
}) {
  // The backend emits every bucket, including empty ones, in chronological
  // order. Nothing here re-sorts or fills gaps: a quiet period is a real zero,
  // and inventing points would smooth over it.
  const data = points.map((point) => ({
    label: formatBucket(point.bucket_start, timezone),
    opened: point.opened,
  }));

  return (
    <>
      <ResponsiveContainer width="100%" height={320}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="label" reversed />
          <YAxis allowDecimals={false} orientation="right" />
          <Tooltip />
          <Line
            {...chartMotion()}
            type="monotone"
            dataKey="opened"
            name={seriesLabel}
            stroke={TREND_COLOUR}
            strokeWidth={2}
            dot={false}
          />
        </LineChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["תקופה", seriesLabel]}
        rows={points.map((point) => [formatBucket(point.bucket_start, timezone), point.opened])}
      />
    </>
  );
}
