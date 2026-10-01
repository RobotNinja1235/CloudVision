import {
  Area,
  AreaChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { DataTable } from "@/features/analytics/DataTable";
import { chartMotion } from "@/features/analytics/motion";
import { BarsChart, UNRESOLVED_COLOUR } from "@/features/statistics/BarsChart";
import { isNamedTeam } from "@/features/teams/identity";
import type { ProblemServiceBucket, ProblemTeamBucket, TrendPoint } from "@/types/problems";
import { problemServiceLabel, problemTeamLabel } from "@/types/problems";

import { formatBucket } from "./formatting";

/**
 * The Problem dashboard's charts.
 *
 * Four rules shared by all of them.
 *
 * **Charts are laid out as the Change dashboard's are.** One bar per category,
 * the exact value written beside it, drawn by the shared `BarsChart` - so a team
 * and a service read as the same picture on every dashboard. The lifecycle
 * states are not a chart here: the strip above them is how this page draws
 * them, and it is the control that opens a state's records.
 *
 * **Every chart carries its exact numbers.** An SVG is a picture of the data,
 * not the data — unreadable to a screen reader and approximate to everyone
 * else. Each chart is followed by the same values as a real table.
 *
 * **No bucket is invented and none is dropped.** A team CloudVision cannot name
 * still appears with its identity; a quiet trend bucket is a visible zero.
 *
 * **Colour carries meaning or it carries nothing.** Amber marks a label that
 * cannot be trusted. It is never the only signal: the label beside it says the
 * same thing in words.
 */

/** Structural navy, the product's chart default for the trend. */
const TREND_COLOUR = "#12356b";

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
              <stop offset="0%" stopColor={TREND_COLOUR} stopOpacity={0.35} />
              <stop offset="100%" stopColor={TREND_COLOUR} stopOpacity={0.02} />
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
            name="תקלות שנפתחו"
            stroke={TREND_COLOUR}
            strokeWidth={2}
            fill="url(#problem-volume)"
            dot={{ r: 2, fill: TREND_COLOUR }}
          />
        </AreaChart>
      </ResponsiveContainer>
      <DataTable
        caption={caption}
        columns={["תקופה", "תקלות שנפתחו"]}
        rows={data.map((point) => [point.label, point.opened])}
      />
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
  return (
    <>
      <BarsChart
        name="תקלות"
        caption="תקלות שנפתחו בטווח"
        // Wide enough for "צוות לא ממופה · 1a2b3c4d": the chart grows rather
        // than truncating the label that identifies the bar.
        labelWidth={190}
        bars={teams.map((team) => ({
          label: problemTeamLabel(team),
          value: team.count,
          colour: isNamedTeam(team) ? undefined : UNRESOLVED_COLOUR,
        }))}
      />
      <DataTable
        caption={caption}
        columns={["צוות", "מספר תקלות"]}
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
  return (
    <>
      <BarsChart
        name="תקלות"
        caption="תקלות שנפתחו בטווח"
        labelWidth={190}
        bars={services.map((service) => ({
          label: problemServiceLabel(service),
          value: service.count,
          colour: isNamedTeam(service) ? undefined : UNRESOLVED_COLOUR,
        }))}
      />
      <DataTable
        caption={caption}
        columns={["שירות", "מספר תקלות"]}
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
            {`הצג תקלות: ${label(item)}`}
          </button>
        </li>
      ))}
    </ul>
  );
}
