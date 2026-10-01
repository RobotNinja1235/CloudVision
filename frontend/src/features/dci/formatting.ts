import type { DciMeasurement } from "@/types/dci";

/**
 * Turning DCI API values into Hebrew text.
 *
 * Every instant is written in the **application** timezone, passed in
 * explicitly. The monitoring data was bucketed in that zone, and a reader whose
 * workstation sits elsewhere must still see the hour the history was counted
 * in.
 *
 * Every age and duration is computed from two **server** instants - an
 * observation and the response's `as_of` - never from the browser's clock. The
 * backend already decided whether a sample is fresh; the page only says how
 * old it was when the server answered.
 */

function parts(iso: string, timeZone: string, options: Intl.DateTimeFormatOptions) {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return null;
  const formatted = new Intl.DateTimeFormat("he-IL", {
    timeZone,
    hour12: false,
    ...options,
  }).formatToParts(parsed);
  return (type: Intl.DateTimeFormatPartTypes): string =>
    formatted.find((part) => part.type === type)?.value ?? "";
}

/** `14:05`. */
export function formatClock(iso: string | null, timeZone: string): string {
  if (!iso) return "—";
  const read = parts(iso, timeZone, { hour: "2-digit", minute: "2-digit" });
  return read ? `${read("hour")}:${read("minute")}` : "—";
}

/** `14:05:09`, for a publication instant where the minute is not enough. */
export function formatClockSeconds(iso: string | null, timeZone: string): string {
  if (!iso) return "—";
  const read = parts(iso, timeZone, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return read ? `${read("hour")}:${read("minute")}:${read("second")}` : "—";
}

/**
 * `08/09 14:05`. Assembled from parts, and joined with a space rather than the
 * locale's comma: a comma between two runs of digits is bidi-neutral, and in an
 * RTL cell it lets the time jump in front of the date.
 */
export function formatDayTime(iso: string | null, timeZone: string): string {
  if (!iso) return "—";
  const read = parts(iso, timeZone, {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
  return read ? `${read("day")}/${read("month")} ${read("hour")}:${read("minute")}` : "—";
}

/** `08/09/2026 14:05:09`, for a title attribute that must be exact. */
export function formatFullDateTime(iso: string | null, timeZone: string): string {
  if (!iso) return "—";
  const read = parts(iso, timeZone, {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
  if (!read) return "—";
  return `${read("day")}/${read("month")}/${read("year")} ${read("hour")}:${read("minute")}:${read("second")}`;
}

/** `08/09`. */
export function formatDay(iso: string, timeZone: string): string {
  const read = parts(iso, timeZone, { day: "2-digit", month: "2-digit" });
  return read ? `${read("day")}/${read("month")}` : iso;
}

/** A span of seconds as Hebrew, to the minute. Zero is a measured zero. */
export function formatSpan(seconds: number): string {
  const total = Math.max(0, Math.round(seconds));
  if (total < 60) return `${total} שנ׳`;
  const days = Math.floor(total / 86_400);
  const hours = Math.floor((total % 86_400) / 3_600);
  const minutes = Math.floor((total % 3_600) / 60);
  const out: string[] = [];
  if (days) out.push(`${days} ${days === 1 ? "יום" : "ימים"}`);
  if (hours) out.push(`${hours} ש׳`);
  if (minutes && days === 0) out.push(`${minutes} דק׳`);
  return out.join(" ");
}

/** How long before `asOf` an instant was - both server clocks. */
export function formatAgo(iso: string | null, asOf: string): string {
  if (!iso) return "—";
  const seconds = (Date.parse(asOf) - Date.parse(iso)) / 1000;
  if (!Number.isFinite(seconds)) return "—";
  if (seconds < 60) return "לפני פחות מדקה";
  return `לפני ${formatSpan(seconds)}`;
}

/**
 * A duration known only to lie between two bounds, as the bounds.
 *
 * The truth is between the observations that bracket each end, so one number
 * would claim a precision the evidence does not have.
 */
export function formatDurationBounds(least: number, most: number): string {
  if (formatSpan(least) === formatSpan(most)) return formatSpan(most);
  return `בין ${formatSpan(least)} ל-${formatSpan(most)}`;
}

const BIT_RATE_STEPS: [number, string][] = [
  [1e12, "Tbps"],
  [1e9, "Gbps"],
  [1e6, "Mbps"],
  [1e3, "Kbps"],
];

/**
 * A source measurement with its unit, or an explicit "unavailable".
 *
 * `null` never becomes `0`: a zero is something the source said, and a missing
 * value is something it did not. Units are scaled only when they are known bit
 * rates; anything else is shown exactly as the source named it rather than
 * converted on a guess.
 */
export function formatMeasurement(measurement: DciMeasurement | null): string {
  if (measurement === null) return "לא זמין";
  const { value, unit } = measurement;
  if (unit === "bps") {
    for (const [step, label] of BIT_RATE_STEPS) {
      if (Math.abs(value) >= step) return `${trim(value / step)} ${label}`;
    }
    return `${trim(value)} bps`;
  }
  if (unit === "percent" || unit === "%") return `${trim(value)}%`;
  return `${trim(value)} ${unit}`;
}

function trim(value: number): string {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}
