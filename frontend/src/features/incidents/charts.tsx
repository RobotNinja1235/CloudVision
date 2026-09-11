import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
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

/**
 * The incident dashboard's charts.
 *
 * Three rules shared by all of them.
 *
 * **Charts are laid out for RTL.** The category axis sits on the right and the
 * numeric axis reads left to right, matching the rest of the product.
 *
 * **Every chart carries its exact numbers.** An SVG is a picture of the data,
 * not the data — unreadable to a screen reader and approximate to everyone
 * else. Each chart is followed by the same values as a real table.
 *
 * **No bucket is invented and none is dropped.** A priority CloudVision cannot
 * name still appears with its number; a state the instance added still
 * appears; a quiet trend bucket is a visible zero.
 */

const BAR_COLOUR = "#12356b";
const UNRESOLVED_COLOUR = "#8a6100";
const OPENED_COLOUR = "#a32020";
const RESOLVED_COLOUR = "#1a7f47";

/**
 * Whether a bucket's team label can be taken at face value.
 *
 * Only a `mapped` group has a name CloudVision stands behind. Unmapped,
 * ambiguous and unassigned buckets are all real work with no trustworthy name,
 * and they are coloured apart rather than hidden.
 */
function isResolved(bucket: { mapping_status?: string }): boolean {
  return bucket.mapping_status === "mapped";
}

export function IncidentTeamChart({
  teams,
  caption,
}: {
  teams: IncidentTeamBucket[];
  caption: string;
}) {
  const data = teams.map((team) => ({
    label: incidentTeamLabel(team),
    value: team.count,
    resolved: isResolved(team),
  }));

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          <XAxis type="number" allowDecimals={false} />
          {/* The category axis on the right, matching the page's direction. */}
          <YAxis type="category" dataKey="label" width={140} orientation="right" />
          <Tooltip />
          <Bar {...chartMotion()} dataKey="value" name="פניות" radius={[0, 4, 4, 0]}>
            {data.map((point) => (
              <Cell key={point.label} fill={point.resolved ? BAR_COLOUR : UNRESOLVED_COLOUR} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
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
  const data = priorities.map((bucket) => ({ label: bucket.label, value: bucket.count }));

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          <XAxis type="number" allowDecimals={false} />
          <YAxis type="category" dataKey="label" width={140} orientation="right" />
          <Tooltip />
          <Bar
            {...chartMotion()}
            dataKey="value"
            name="פניות"
            fill={BAR_COLOUR}
            radius={[0, 4, 4, 0]}
          />
        </BarChart>
      </ResponsiveContainer>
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
  const data = states.map((bucket) => ({ label: bucket.label, value: bucket.count }));

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          <XAxis type="number" allowDecimals={false} />
          <YAxis type="category" dataKey="label" width={140} orientation="right" />
          <Tooltip />
          <Bar
            {...chartMotion()}
            dataKey="value"
            name="פניות"
            fill={BAR_COLOUR}
            radius={[0, 4, 4, 0]}
          />
        </BarChart>
      </ResponsiveContainer>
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
