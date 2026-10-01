import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { DataTable } from "@/features/analytics/DataTable";
import type {
  IncidentTeamBucket,
  PriorityBucket,
  StateBucket,
  TrendPoint,
  TrendSeries,
} from "@/types/incidents";
import { incidentTeamLabel } from "@/types/incidents";

import { formatBucket } from "./formatting";
import { chartMotion } from "@/features/analytics/motion";
import { BarsChart, UNRESOLVED_COLOUR } from "@/features/statistics/BarsChart";
import { isNamedTeam } from "@/features/teams/identity";

/**
 * The incident dashboard's charts.
 *
 * Three rules shared by all of them.
 *
 * **Charts are laid out as the Change dashboard's are.** One bar per category,
 * the exact value written beside it, drawn by the shared `BarsChart` - so a
 * team, a priority and a state read as the same picture on every dashboard.
 *
 * **Every chart carries its exact numbers.** An SVG is a picture of the data,
 * not the data — unreadable to a screen reader and approximate to everyone
 * else. Each chart is followed by the same values as a real table.
 *
 * **No bucket is invented and none is dropped.** A priority CloudVision cannot
 * name still appears with its number; a state the instance added still
 * appears; a quiet trend bucket is a visible zero. A team whose name cannot be
 * vouched for is coloured apart, and its label says why in words.
 */

const OPENED_COLOUR = "#a32020";
const RESOLVED_COLOUR = "#1a7f47";

export function IncidentTeamChart({
  teams,
  caption,
}: {
  teams: IncidentTeamBucket[];
  caption: string;
}) {
  return (
    <>
      <BarsChart
        name="פניות"
        caption="פניות שנפתחו בטווח"
        // Wide enough for "צוות לא ממופה · 1a2b3c4d": the chart grows rather
        // than truncating the label that identifies the bar.
        labelWidth={190}
        bars={teams.map((team) => ({
          label: incidentTeamLabel(team),
          value: team.count,
          colour: isNamedTeam(team) ? undefined : UNRESOLVED_COLOUR,
        }))}
      />
      <DataTable
        caption={caption}
        columns={["צוות", "מספר פניות"]}
        rows={teams.map((team) => [incidentTeamLabel(team), team.count])}
      />
    </>
  );
}

export function IncidentPriorityChart({
  priorities,
  caption,
}: {
  priorities: PriorityBucket[];
  caption: string;
}) {
  return (
    <>
      <BarsChart
        name="פניות"
        caption="פניות שנפתחו בטווח"
        bars={priorities.map((bucket) => ({ label: bucket.label, value: bucket.count }))}
      />
      <DataTable
        caption={caption}
        columns={["עדיפות", "מספר פניות"]}
        rows={priorities.map((bucket) => [bucket.label, bucket.count])}
      />
    </>
  );
}

export function IncidentStateChart({
  states,
  caption,
}: {
  states: StateBucket[];
  caption: string;
}) {
  return (
    <>
      <BarsChart
        name="פניות"
        caption="פניות פתוחות כעת"
        bars={states.map((bucket) => ({ label: bucket.label, value: bucket.count }))}
      />
      <DataTable
        caption={caption}
        columns={["מצב", "מספר פניות"]}
        rows={states.map((bucket) => [bucket.label, bucket.count])}
      />
    </>
  );
}

export function IncidentTrendChart({
  points,
  series,
  timezone,
  caption,
}: {
  points: TrendPoint[];
  series: TrendSeries[];
  timezone: string;
  caption: string;
}) {
  // The backend emits every bucket, including empty ones, in chronological
  // order. Nothing here re-sorts or fills gaps: a quiet period is a real zero,
  // and inventing points would smooth over it.
  const data = points.map((point) => ({
    label: formatBucket(point.bucket_start, timezone),
    opened: point.opened,
    resolved: point.resolved,
  }));

  const openedLabel = series.find((item) => item.key === "opened")?.label ?? "נפתחו";
  const resolvedLabel = series.find((item) => item.key === "resolved")?.label ?? "טופלו";

  return (
    <>
      <ResponsiveContainer width="100%" height={320}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="label" reversed />
          <YAxis allowDecimals={false} orientation="right" />
          <Tooltip />
          <Legend />
          <Line
            {...chartMotion()}
            type="monotone"
            dataKey="opened"
            name={openedLabel}
            stroke={OPENED_COLOUR}
            strokeWidth={2}
            dot={false}
          />
          <Line
            {...chartMotion()}
            type="monotone"
            dataKey="resolved"
            name={resolvedLabel}
            stroke={RESOLVED_COLOUR}
            strokeWidth={2}
            dot={false}
          />
        </LineChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["תקופה", openedLabel, resolvedLabel]}
        rows={points.map((point) => [
          formatBucket(point.bucket_start, timezone),
          point.opened,
          point.resolved,
        ])}
      />
    </>
  );
}
