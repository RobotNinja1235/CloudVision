import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { DataTable } from "@/features/analytics/DataTable";
import type {
  ProblemServiceBucket,
  ProblemTeamBucket,
  StateBucket,
  TrendPoint,
} from "@/types/problems";
import { problemServiceLabel, problemTeamLabel } from "@/types/problems";

import { formatBucket } from "./formatting";
import { chartMotion } from "@/features/analytics/motion";

/**
 * The Problem dashboard's charts.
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
 * **No bucket is invented and none is dropped.** A team CloudVision cannot
 * name still appears with its identity; a state the instance added still
 * appears as its number; a quiet trend bucket is a visible zero.
 *
 * **Colour carries meaning or it carries nothing.** Amber marks a label that
 * cannot be trusted, and red marks a state that is still unresolved. Neither
 * is ever the only signal: the label beside it says the same thing in words.
 */

/** Structural navy, the product's chart default. */
const BAR_COLOUR = "#12356b";
/** A label CloudVision cannot vouch for. Warning, not severity. */
const UNRESOLVED_COLOUR = "#8a6100";
/** Still open. Red means unresolved here and nowhere else on this page. */
const OPEN_COLOUR = "#a32020";
/** Finished. */
const CLOSED_COLOUR = "#1a7f47";

/** The lifecycle states whose meaning is "the work is finished". */
const FINISHED_STATES = new Set([106, 107]);

/**
 * The numeric axis maximum: the largest bar, plus room to breathe.
 *
 * Recharts picks a "nice" upper bound that often already clears the labels -
 * fifteen becomes sixteen - but a maximum that is already round, like four or
 * twenty, becomes itself, and that bar then reaches the category text sitting
 * at the end of the plot area.
 */
function headroom(dataMax: number): number {
  return Math.max(1, Math.ceil(dataMax * 1.2));
}

/**
 * Whether a bucket's team label can be taken at face value.
 *
 * Only a `mapped` group has a name CloudVision stands behind. Unmapped,
 * ambiguous and unassigned buckets are all real work with no trustworthy name,
 * and they are coloured apart rather than hidden.
 */
function isNamed(bucket: { mapping_status?: string }): boolean {
  return bucket.mapping_status === "mapped";
}

export function ProblemTrendChart({
  points,
  timezone,
  caption,
}: {
  points: TrendPoint[];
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
      <ResponsiveContainer width="100%" height={300}>
        <AreaChart data={data} margin={{ top: 8, right: 16, bottom: 8, left: 16 }}>
          <defs>
            <linearGradient id="problem-volume" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={BAR_COLOUR} stopOpacity={0.35} />
              <stop offset="100%" stopColor={BAR_COLOUR} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid strokeDasharray="3 3" />
          {/* Reversed, so time reads right to left with the rest of the page. */}
          <XAxis dataKey="label" reversed />
          <YAxis allowDecimals={false} orientation="right" />
          <Tooltip />
          {/* Linear, not a spline. A monotone curve through daily counts
              that are mostly zero draws a smooth three-day rise over a
              one-day event - it puts values on the chart that no day
              reported. Straight segments between real points say only what
              was measured. */}
          <Area
            {...chartMotion()}
            type="linear"
            dataKey="opened"
            name="בעיות שנפתחו"
            stroke={BAR_COLOUR}
            strokeWidth={2}
            fill="url(#problem-volume)"
            dot={{ r: 2, fill: BAR_COLOUR }}
          />
        </AreaChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["תקופה", "בעיות שנפתחו"]}
        rows={data.map((point) => [point.label, point.opened])}
      />
    </>
  );
}

export function ProblemStateChart({
  states,
  caption,
  onSelect,
}: {
  states: StateBucket[];
  caption: string;
  onSelect?: (bucket: StateBucket) => void;
}) {
  const data = states.map((bucket) => ({
    label: bucket.label,
    value: bucket.count,
    // Unresolved is a real operational fact and the one thing colour is doing
    // here. A state CloudVision cannot name is neither, and stays neutral.
    finished: bucket.state !== null && FINISHED_STATES.has(bucket.state),
    known: bucket.state !== null && bucket.display_value !== null,
    bucket,
  }));

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 24, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          {/* Headroom above the largest value, because the category labels
              render inside the plot area on the right. Without it a bar at
              the domain maximum runs the full width and slides underneath
              its own label - which is what the longest team bar did. */}
          <XAxis type="number" allowDecimals={false} domain={[0, headroom]} />
          <YAxis type="category" dataKey="label" width={140} orientation="right" />
          <Tooltip />
          <Bar {...chartMotion()} dataKey="value" name="בעיות" radius={[0, 4, 4, 0]}>
            {data.map((point) => (
              <Cell
                key={point.label}
                fill={
                  !point.known ? UNRESOLVED_COLOUR : point.finished ? CLOSED_COLOUR : OPEN_COLOUR
                }
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["מצב", "ערך מקור", "מספר בעיות"]}
        rows={states.map((bucket) => [bucket.label, bucket.display_value ?? "—", bucket.count])}
      />
      {onSelect ? <SelectList items={states} onSelect={onSelect} label={(b) => b.label} /> : null}
    </>
  );
}

export function ProblemTeamChart({
  teams,
  caption,
  onSelect,
}: {
  teams: ProblemTeamBucket[];
  caption: string;
  onSelect?: (bucket: ProblemTeamBucket) => void;
}) {
  const data = teams.map((team) => ({
    label: problemTeamLabel(team),
    value: team.count,
    named: isNamed(team),
  }));

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 24, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          {/* Headroom above the largest value, because the category labels
              render inside the plot area on the right. Without it a bar at
              the domain maximum runs the full width and slides underneath
              its own label - which is what the longest team bar did. */}
          <XAxis type="number" allowDecimals={false} domain={[0, headroom]} />
          <YAxis type="category" dataKey="label" width={210} orientation="right" />
          <Tooltip />
          <Bar {...chartMotion()} dataKey="value" name="בעיות" radius={[0, 4, 4, 0]}>
            {data.map((point, index) => (
              <Cell
                key={`${point.label}-${index}`}
                fill={point.named ? BAR_COLOUR : UNRESOLVED_COLOUR}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["צוות", "מספר בעיות"]}
        rows={teams.map((team) => [problemTeamLabel(team), team.count])}
      />
      {onSelect ? <SelectList items={teams} onSelect={onSelect} label={problemTeamLabel} /> : null}
    </>
  );
}

export function ProblemServiceChart({
  services,
  caption,
  onSelect,
}: {
  services: ProblemServiceBucket[];
  caption: string;
  onSelect?: (bucket: ProblemServiceBucket) => void;
}) {
  const data = services.map((service) => ({
    label: problemServiceLabel(service),
    value: service.count,
    named: isNamed(service),
  }));

  return (
    <>
      <ResponsiveContainer width="100%" height={40 + data.length * 44}>
        <BarChart data={data} layout="vertical" margin={{ top: 8, right: 24, bottom: 8, left: 16 }}>
          <CartesianGrid strokeDasharray="3 3" horizontal={false} />
          {/* Headroom above the largest value, because the category labels
              render inside the plot area on the right. Without it a bar at
              the domain maximum runs the full width and slides underneath
              its own label - which is what the longest team bar did. */}
          <XAxis type="number" allowDecimals={false} domain={[0, headroom]} />
          <YAxis type="category" dataKey="label" width={210} orientation="right" />
          <Tooltip />
          <Bar {...chartMotion()} dataKey="value" name="בעיות" radius={[0, 4, 4, 0]}>
            {data.map((point, index) => (
              <Cell
                key={`${point.label}-${index}`}
                fill={point.named ? BAR_COLOUR : UNRESOLVED_COLOUR}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["שירות", "מספר בעיות"]}
        rows={services.map((service) => [problemServiceLabel(service), service.count])}
      />
      {onSelect ? (
        <SelectList items={services} onSelect={onSelect} label={problemServiceLabel} />
      ) : null}
    </>
  );
}

/**
 * The keyboard path into a chart's drill-down.
 *
 * An SVG bar is not focusable and a click handler on one is unreachable
 * without a pointer. This renders the same categories as real buttons, so
 * every value a mouse can open is also reachable by tab and Enter — and the
 * accessible name is the category, not "bar 3".
 */
function SelectList<T>({
  items,
  onSelect,
  label,
}: {
  items: T[];
  onSelect: (item: T) => void;
  label: (item: T) => string;
}) {
  if (items.length === 0) return null;
  return (
    <ul className="drill-list" aria-label="פירוט לפי קטגוריה">
      {items.map((item, index) => (
        <li key={index}>
          <button type="button" className="drill-list__button" onClick={() => onSelect(item)}>
            {`הצג בעיות: ${label(item)}`}
          </button>
        </li>
      ))}
    </ul>
  );
}
