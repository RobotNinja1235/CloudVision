import type { ProblemRecord, ResolutionDurationMetric } from "@/types/problems";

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
 * **Deliberately does not take an absolute value.** A negative duration — an
 * impossible age, or an inverted interval the server should never have sent —
 * must not arrive on screen as an ordinary positive one. That is repair, and
 * repair is what the runtime validator exists to prevent: an invalid value
 * fails its query and shows an error rather than being made presentable.
 *
 * Values reaching here have already been validated as positive. A negative one
 * is therefore a bug upstream, and rendering the minus sign makes it visible.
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
 * about the world — and here `0` would additionally read as an instant fix,
 * which is worse than uninformative.
 */
export function formatResolutionAverage(metric: ResolutionDurationMetric | undefined): string {
  if (!metric || metric.average_seconds === null) {
    return "אין נתונים";
  }
  return formatDuration(metric.average_seconds);
}

/**
 * How much of the population actually carried a measurable duration.
 *
 * Shown beside the average, because "four hours" over two of forty problems is
 * a different claim from "four hours" over all forty, and nothing else on the
 * page would reveal the difference. The gap is also where impossible intervals
 * — equal or inverted — become visible.
 *
 * When nothing qualified at all the wording says so outright rather than
 * printing "0 מתוך 0", which reads like a rounding artefact instead of the
 * fact that no problem in this period has been resolved.
 */
export function formatCoverage(metric: ResolutionDurationMetric | undefined): string {
  if (!metric) {
    return "";
  }
  if (metric.qualifying_count === 0) {
    return "אף תקלה בטווח לא נסגרה עם מועד טיפול";
  }
  return `${metric.contributing_count} מתוך ${metric.qualifying_count} רשומות`;
}

/**
 * An age or a resolution, from the seconds the database computed.
 *
 * Deliberately takes seconds rather than a timestamp: the authority is the
 * database's own capture clock, and recomputing here from `Date.now()` would
 * substitute the browser's clock for it.
 *
 * A record with no measurement renders as an em dash. There is nothing to say,
 * and a zero would say something false.
 */
export function formatMeasurement(seconds: number | null): string {
  return seconds === null ? "—" : formatDuration(seconds);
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

/** A record timestamp as a date and time, or an em dash when absent. */
export function formatMoment(iso: string | null, timeZone: string): string {
  if (!iso) return "—";
  return formatCapturedAt(iso, timeZone);
}

/**
 * What a record is called in a list.
 *
 * The human number if ServiceNow gave it one, and the identity otherwise —
 * never an empty cell, because a row a reader cannot name is a row they cannot
 * go and look at.
 */
export function recordName(problem: Pick<ProblemRecord, "number" | "sys_id">): string {
  return problem.number ?? problem.sys_id;
}
