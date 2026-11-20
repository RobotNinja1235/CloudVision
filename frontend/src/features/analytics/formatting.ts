import type { MetricAverage, TeamBucket } from "@/types/analytics";

/**
 * Turning API numbers into Hebrew text.
 *
 * The API sends durations as seconds and percentages at full precision on
 * purpose: charts need numeric axes, and rounding is a presentation decision
 * that the backend should not pre-empt. This module is where that decision is
 * made, once.
 */

/** Seconds as something a person reads. Rounded to the minute. */
export function formatDuration(seconds: number): string {
  const total = Math.round(Math.abs(seconds));
  const days = Math.floor(total / 86_400);
  const hours = Math.floor((total % 86_400) / 3_600);
  const minutes = Math.floor((total % 3_600) / 60);

  const parts: string[] = [];
  if (days) parts.push(`${days} ימים`);
  if (hours) parts.push(`${hours} שעות`);
  if (days === 0 && (minutes || parts.length === 0)) parts.push(`${minutes} דקות`);
  return parts.join(" ו-");
}

export function formatPercent(value: number): string {
  return `${value.toFixed(2)}%`;
}

export function formatRatio(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

/**
 * An average as text, or an explicit "no data".
 *
 * A `null` average renders as words, never as `0`. A zero-height bar and a
 * missing measurement look identical on a chart, and only one of them is a
 * statement about the world.
 */
export function formatAverage(metric: MetricAverage | undefined): string {
  if (!metric || metric.average === null) {
    return "אין נתונים";
  }
  switch (metric.unit) {
    case "seconds":
      return formatDuration(metric.average);
    case "percent":
      return formatPercent(metric.average);
    case "ratio":
      return formatRatio(metric.average);
    default:
      return String(metric.average);
  }
}

/**
 * How much of a group actually carried the metric.
 *
 * Shown beside every average, because "12%" over two of forty records is a
 * different claim from "12%" over all forty, and nothing else on the page
 * would reveal the difference.
 */
export function formatCoverage(metric: MetricAverage | undefined): string {
  if (!metric) {
    return "";
  }
  return `${metric.contributing_count} מתוך ${metric.qualifying_count} רשומות`;
}

/** A bucket start as a short Hebrew date label. */
export function formatBucket(iso: string, timeZone: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleDateString("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
  });
}

/**
 * How many groups had no value for a metric.
 *
 * Reported beside the chart rather than plotted: a group the database declined
 * to give a number for is not a group with a value of zero, and a zero-height
 * bar says otherwise.
 */
export function withoutValue(
  teams: TeamBucket[],
  pick: (team: TeamBucket) => MetricAverage,
): number {
  return teams.filter((team) => pick(team).average === null).length;
}
