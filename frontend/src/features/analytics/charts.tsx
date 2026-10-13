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

import type {
  MappingStatus,
  MetricAverage,
  TeamBucket,
  TrendPoint,
  TypeBucket,
  VolumeBucket,
} from "@/types/analytics";
import { teamLabel } from "@/types/analytics";

import { DataTable } from "./DataTable";
import { formatBucket, formatDuration, formatPercent } from "./formatting";
import { chartMotion } from "@/features/analytics/motion";

/**
 * The dashboard's charts.
 *
 * Three rules shared by all of them.
 *
 * **A missing average is not plotted as zero.** Groups whose metric is `null`
 * are filtered out of the series and reported in the panel's caption instead.
 * Plotting them at zero would put a bar on the chart asserting something the
 * database explicitly declined to say.
 *
 * **Charts are laid out for RTL.** The category axis sits on the right and the
 * numeric axis reads left to right, which is how these are read in the rest of
 * the product.
 *
 * **Every chart carries its exact numbers.** An SVG is a picture of the data,
 * not the data - unreadable to a screen reader and approximate to everyone
 * else. Each chart is followed by the same values as a real table.
 */

const BAR_COLOUR = "#12356b";
const UNRESOLVED_COLOUR = "#8a6100";
const SERIES_COLOURS = [
  "#12356b",
  "#1a7f47",
  "#8a6100",
  "#a32020",
  "#5a647a",
  "#2f6f9f",
  "#6b3fa0",
];

interface TeamPoint {
  label: string;
  value: number;
  resolved: boolean;
}

/**
 * Whether a bucket's team label can be taken at face value.
 *
 * Only a `mapped` group has a name CloudVision stands behind. Unmapped,
 * ambiguous and unassigned buckets are all real work with no trustworthy
 * name, and they are coloured apart rather than hidden.
 */
function isResolved(bucket: { mapping_status?: MappingStatus }): boolean {
  return bucket.mapping_status === "mapped";
}

/** Groups with a value, in the order the API returned them. */
function teamSeries(teams: TeamBucket[], pick: (team: TeamBucket) => MetricAverage): TeamPoint[] {
  return teams
    .filter((team) => pick(team).average !== null)
    .map((team) => ({
      label: teamLabel(team),
      value: pick(team).average as number,
      resolved: isResolved(team),
    }));
}

export function TeamAverageChart({
  teams,
  pick,
  unit,
  caption,
}: {
  teams: TeamBucket[];
  pick: (team: TeamBucket) => MetricAverage;
  unit: "percent" | "seconds";
  caption: string;
}) {
  const data = teamSeries(teams, pick);
  const format = (value: number) =>
    unit === "percent" ? formatPercent(value) : formatDuration(value);

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          <XAxis type="number" tickFormatter={format} />
          {/* The category axis on the right, matching the page's direction. */}
          <YAxis type="category" dataKey="label" width={140} orientation="right" />
          <Tooltip formatter={(value) => format(Number(value))} />
          <Bar {...chartMotion()} dataKey="value" name="ממוצע" radius={[0, 4, 4, 0]}>
            {data.map((point) => (
              <Cell
                key={point.label}
                // A group whose name is unresolved is coloured differently
                // rather than hidden: it is real work CloudVision cannot name.
                fill={point.resolved ? BAR_COLOUR : UNRESOLVED_COLOUR}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["צוות", "ממוצע", "רשומות עם נתון", "רשומות בקבוצה"]}
        rows={teams
          .filter((team) => pick(team).average !== null)
          .map((team) => [
            teamLabel(team),
            format(pick(team).average as number),
            pick(team).contributing_count,
            pick(team).qualifying_count,
          ])}
      />
    </>
  );
}

export function TypeCountChart({ types, caption }: { types: TypeBucket[]; caption: string }) {
  const data = types.map((type) => ({ label: type.label, value: type.count }));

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
            name="פעילויות"
            fill={BAR_COLOUR}
            radius={[0, 4, 4, 0]}
          />
        </BarChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["מהות הפעילות", "מספר פעילויות"]}
        rows={types.map((type) => [type.label, type.count])}
      />
    </>
  );
}

export function VolumeChart({ teams, caption }: { teams: VolumeBucket[]; caption: string }) {
  const data = teams.map((team) => ({
    label: teamLabel(team),
    value: team.count,
    resolved: isResolved(team),
  }));

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          <XAxis type="number" allowDecimals={false} />
          <YAxis type="category" dataKey="label" width={140} orientation="right" />
          <Tooltip />
          <Bar {...chartMotion()} dataKey="value" name="פעילויות" radius={[0, 4, 4, 0]}>
            {data.map((point) => (
              <Cell key={point.label} fill={point.resolved ? BAR_COLOUR : UNRESOLVED_COLOUR} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["צוות", "מספר פעילויות"]}
        rows={teams.map((team) => [teamLabel(team), team.count])}
      />
    </>
  );
}

export function TypeTrendChart({
  points,
  types,
  timezone,
  caption,
}: {
  points: TrendPoint[];
  types: TypeBucket[];
  timezone: string;
  caption: string;
}) {
  // The backend already emits every bucket, including the empty ones, in
  // chronological order. Nothing here re-sorts or fills gaps: a quiet period
  // is a real zero, and inventing points would smooth over it.
  const data = points.map((point) => ({
    label: formatBucket(point.bucket_start, timezone),
    ...point.counts,
  }));

  return (
    <>
      <ResponsiveContainer width="100%" height={320}>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" />
          <XAxis dataKey="label" reversed />
          <YAxis allowDecimals={false} orientation="right" />
          <Tooltip />
          <Legend />
          {types.map((type, index) => (
            <Line
              {...chartMotion()}
              key={type.type_key}
              type="monotone"
              dataKey={type.type_key}
              name={type.label}
              stroke={SERIES_COLOURS[index % SERIES_COLOURS.length]}
              strokeWidth={2}
              dot={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["תקופה", ...types.map((type) => type.label), "סך הכול"]}
        rows={points.map((point) => [
          formatBucket(point.bucket_start, timezone),
          ...types.map((type) => point.counts[type.type_key] ?? 0),
          point.total,
        ])}
      />
    </>
  );
}
