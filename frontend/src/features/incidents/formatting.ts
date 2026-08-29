import type { ResolutionDurationMetric } from "@/types/incidents";

/**
 * Turning API numbers into Hebrew text.
 *
 * The API sends durations as seconds on purpose: charts need numeric axes, and
 * rounding is a presentation decision the backend should not pre-empt. This
 * module is where that decision is made, once.
 */

/**
 * Seconds as something a person reads. Rounded to the minute.
 *
 * **Deliberately does not take an absolute value.** An earlier version wrapped
 * the input in `Math.abs`, which meant a negative duration — an impossible age
 * or an inverted interval that the server should never have sent — arrived on
 * screen as a perfectly ordinary positive one. That is repair, and repair is
 * exactly what the runtime validator exists to prevent: an invalid value must
 * fail its query and show an error, not be quietly made presentable.
 *
 * Values reaching here have already been validated as non-negative. A negative
 * one is therefore a bug upstream, and rendering it with a minus sign makes
 * that visible instead of hiding it.
 */
export function formatDuration(seconds: number): string {
  const negative = seconds < 0;
  const total = Math.round(Math.abs(seconds));
  const days = Math.floor(total / 86_400);
  const hours = Math.floor((total % 86_400) / 3_600);
  const minutes = Math.floor((total % 3_600) / 60);

  const parts: string[] = [];
  if (days) parts.push(`${days} ימים`);
  if (hours) parts.push(`${hours} שעות`);
  if (minutes || parts.length === 0) parts.push(`${minutes} דקות`);
  const text = parts.join(" ו-");
  return negative ? `−${text}` : text;
}

/**
 * The resolution average as text, or an explicit "no data".
 *
 * A `null` average renders as words, never as `0`. A zero-height bar and a
 * missing measurement look identical, and only one of them is a statement
 * about the world — and here `0` would additionally read as an instant
 * resolution, which is worse than uninformative.
 */
export function formatResolutionAverage(metric: ResolutionDurationMetric | undefined): string {
  if (!metric || metric.average_seconds === null) {
    return "אין נתונים";
  }
  return formatDuration(metric.average_seconds);
}

/**
 * How much of the population actually carried a duration.
 *
 * Shown beside the average, because "four hours" over two of forty tickets is
 * a different claim from "four hours" over all forty, and nothing else on the
 * page would reveal the difference. The gap is also where invalid intervals —
 * equal or inverted — become visible.
 */
export function formatCoverage(metric: ResolutionDurationMetric | undefined): string {
  if (!metric) {
    return "";
  }
  return `${metric.contributing_count} מתוך ${metric.qualifying_count} רשומות`;
}

/**
 * An age, from the seconds the database computed.
 *
 * Deliberately takes seconds rather than a timestamp: the age authority is the
 * database's own capture clock, and recomputing it here from `Date.now()`
 * would substitute the browser's clock for it.
 */
export function formatAge(seconds: number): string {
  return formatDuration(seconds);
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

/** A capture instant, so the reader knows how current a snapshot is. */
export function formatCapturedAt(iso: string, timeZone: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleString("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}
