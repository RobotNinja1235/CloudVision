import type { DciBucket, DciBucketSize, DciHistoryResponse } from "@/types/dci";

import { formatClock, formatDay, formatDayTime } from "./formatting";

/**
 * History buckets as chart points.
 *
 * A bucket with no observation becomes `null` in every series - no bar, a break
 * in the coverage line - because "nothing was seen" and "nothing was down" are
 * different statements, and a zero would make the first look like the second.
 */

export interface DciChartPoint {
  /** The axis label: the hour or the day. */
  label: string;
  /** The same period, unambiguous, for the tooltip and the table. */
  fullLabel: string;
  linesObserved: number | null;
  linesDown: number | null;
  starts: number | null;
}

function bucketLabel(bucket: DciBucket, size: DciBucketSize, multiDay: boolean, zone: string) {
  if (size === "day") return formatDay(bucket.start, zone);
  // Hours and the finer buckets are told apart by the clock, not by the size: a
  // five-minute bucket is labelled `14:05`, an hour `14:00`, and a range that
  // crosses midnight adds the day to both.
  return multiDay ? formatDayTime(bucket.start, zone) : formatClock(bucket.start, zone);
}

function bucketFullLabel(bucket: DciBucket, size: DciBucketSize, zone: string): string {
  if (size === "day") return formatDay(bucket.start, zone);
  return `${formatDayTime(bucket.start, zone)}–${formatClock(bucket.end, zone)}`;
}

export function chartPoints(history: DciHistoryResponse, zone: string): DciChartPoint[] {
  const first = history.series[0];
  const last = history.series[history.series.length - 1];
  const multiDay =
    first !== undefined &&
    last !== undefined &&
    formatDay(first.start, zone) !==
      formatDay(new Date(Date.parse(last.end) - 1).toISOString(), zone);
  return history.series.map((bucket) => {
    const observed = bucket.observations > 0;
    return {
      label: bucketLabel(bucket, history.bucket, multiDay, zone),
      fullLabel: bucketFullLabel(bucket, history.bucket, zone),
      linesObserved: observed ? bucket.lines_observed : null,
      linesDown: observed ? bucket.lines_down : null,
      starts: observed ? bucket.outage_starts : null,
    };
  });
}

/**
 * The numbers a reader wants before the charts: how many lines fell, how bad it
 * got, for how long, and how much of the range anybody was watching.
 *
 * Everything is added up from what the API returned and nothing is invented. A
 * period with no observation is not counted as quiet - it is not counted at all,
 * and `coverage` is how much of the range that leaves. The duration is a floor:
 * only an outage seen to start *and* to end, with no gap between, has one, so the
 * sum is "at least" this much and says so rather than guessing at the rest.
 */
export interface DciHistorySummary {
  /** Outages that began in the range, from the bucket counts - never truncated. */
  starts: number;
  /** The most lines seen down in any one period. */
  peakLinesDown: number;
  /** The most lines observed in any one period: the population the peak is out of. */
  mostObserved: number;
  /** How many periods held at least one observation, and how many there are. */
  observedPeriods: number;
  periods: number;
  /** The sum of the known lower bounds of the listed outages; null when none has one. */
  confirmedSecondsAtLeast: number | null;
  /** How many listed outages contributed to that sum. */
  measuredOutages: number;
  /** Listed outages still down when the range ended. */
  stillDown: number;
}

export function summarizeHistory(history: DciHistoryResponse): DciHistorySummary {
  const observed = history.series.filter((bucket) => bucket.observations > 0);
  const measured = history.outages.filter((outage) => outage.duration_seconds_at_least !== null);
  return {
    starts: history.series.reduce((total, bucket) => total + bucket.outage_starts, 0),
    peakLinesDown: Math.max(0, ...observed.map((bucket) => bucket.lines_down)),
    mostObserved: Math.max(0, ...observed.map((bucket) => bucket.lines_observed)),
    observedPeriods: observed.length,
    periods: history.series.length,
    confirmedSecondsAtLeast:
      measured.length === 0
        ? null
        : measured.reduce((total, outage) => total + (outage.duration_seconds_at_least ?? 0), 0),
    measuredOutages: measured.length,
    stillDown: history.outages.filter((outage) => outage.end === "down_at_range_end").length,
  };
}
