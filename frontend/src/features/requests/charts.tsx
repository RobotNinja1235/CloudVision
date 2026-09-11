import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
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

/**
 * The Request dashboard's charts.
 *
 * Four rules shared by all of them.
 *
 * **Charts are laid out for RTL.** The category axis sits on the right and the
 * numeric axis reads left to right, matching the rest of the product.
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
 * serious it was.
 */

const BAR_COLOUR = "#12356b";
const UNRESOLVED_COLOUR = "#8a6100";
const TREND_COLOUR = "#a32020";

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

export function RequestTeamChart({
  teams,
  caption,
}: {
  teams: RequestTeamBucket[];
  caption: string;
}) {
  const data = teams.map((team) => ({
    label: requestTeamLabel(team),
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
          <Bar {...chartMotion()} dataKey="value" name="בקשות" radius={[0, 4, 4, 0]}>
            {data.map((point) => (
              <Cell key={point.label} fill={point.resolved ? BAR_COLOUR : UNRESOLVED_COLOUR} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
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
}: {
  buckets: { label: string; count: number }[];
  caption: string;
  valueColumn: string;
}) {
  const data = buckets.map((bucket) => ({ label: bucket.label, value: bucket.count }));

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
            name="בקשות"
            fill={BAR_COLOUR}
            radius={[0, 4, 4, 0]}
          />
        </BarChart>
      </ResponsiveContainer>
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
  return <RawValueChart buckets={urgencies} caption={caption} valueColumn="דחיפות" />;
}

export function RequestPriorityChart({
  priorities,
  caption,
}: {
  priorities: PriorityBucket[];
  caption: string;
}) {
  return <RawValueChart buckets={priorities} caption={caption} valueColumn="עדיפות" />;
}

export function RequestStateChart({ states, caption }: { states: StateBucket[]; caption: string }) {
  return <RawValueChart buckets={states} caption={caption} valueColumn="מצב" />;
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
