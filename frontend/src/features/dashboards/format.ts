/**
 * How the three dashboards write a duration, a date and a share.
 *
 * Every number on these pages was computed by the database; this module only decides how it is
 * written. Two rules run through it. A duration is written in the unit a reader would think in -
 * minutes for something quick, hours for a working day, days beyond - and the *chart* picks one
 * unit for all its bars, because bars drawn in different units cannot be compared. And a date is
 * written in the application's own timezone, passed in, never the browser's: "9 in the morning"
 * has to mean the same thing on the reader's laptop and on the server.
 */

import { formatDuration } from "@/features/changes/formatting";

const MINUTE = 60;
const HOUR = 3600;
const DAY = 86400;

export type DurationUnit = "minutes" | "hours" | "days";

/** The unit a chart draws all its bars in, from its longest bar. */
export function pickUnit(maxSeconds: number): DurationUnit {
  if (maxSeconds < 3 * HOUR) return "minutes";
  if (maxSeconds < 3 * DAY) return "hours";
  return "days";
}

const UNIT_SECONDS: Record<DurationUnit, number> = { minutes: MINUTE, hours: HOUR, days: DAY };

/** What the numeric axis is measured in, said in words under the plot. */
export const UNIT_AXIS: Record<DurationUnit, string> = {
  minutes: "דקות",
  hours: "שעות",
  days: "ימים",
};

/** The unit written after a value at the end of a bar. */
const UNIT_SUFFIX: Record<DurationUnit, string> = { minutes: "דק'", hours: "שעות", days: "ימים" };

/**
 * The same, short, for every duration chart: `12.4 ש׳`. The abbreviation mark is the Hebrew geresh
 * (U+05F3), as the Activities charts write it, and not an ASCII apostrophe: the geresh belongs to
 * the Hebrew letters, so inside the left-to-right plot it stays on the word instead of landing on
 * the wrong side of it.
 */
const UNIT_SHORT: Record<DurationUnit, string> = { minutes: "דק׳", hours: "ש׳", days: "ימ׳" };

export function inUnit(seconds: number, unit: DurationUnit): number {
  return seconds / UNIT_SECONDS[unit];
}

function plain(value: number, digits = 1): string {
  const rounded = Number(value.toFixed(digits));
  return rounded.toLocaleString("en-US", { maximumFractionDigits: digits });
}

/**
 * `110 דק'`, `42 שעות`, `3.5 ימים` - a bar's value, in the chart's unit; `12.4 ש׳` when `short`, the
 * way every duration chart writes it.
 */
export function formatBarDuration(seconds: number, unit: DurationUnit, short = false): string {
  // The word first, then the number: written at the end of a bar inside a left-to-right plot, a
  // Hebrew label then reads the Hebrew way - the number on the reader's right, the unit after it.
  return `${(short ? UNIT_SHORT : UNIT_SUFFIX)[unit]} ${plain(inUnit(seconds, unit))}`;
}

/**
 * The ranked figure of a Problems table, short: `52.6 ש'`, and in days - `26.2 ימ'` - once it is
 * long enough that hours stop being a number anyone can picture.
 */
export function formatChipDuration(seconds: number): string {
  return seconds < 3 * DAY ? `${plain(seconds / HOUR)} ש'` : `${plain(seconds / DAY)} ימ'`;
}

/**
 * A duration as every table in the product writes it - the Activities tables' own way: `5 ימים 5 ש׳`,
 * `4 ש׳ 32 דק׳`, `57 דק׳`. There is no "less than an hour": a first answer that took twenty minutes
 * says twenty minutes.
 */
export function formatTableDuration(seconds: number): string {
  return formatDuration(seconds);
}

/** `27%` or `67.0%` - a share of the classified records. */
export function formatShare(share: number | null, digits = 0): string {
  if (share === null) return "—";
  return `${(share * 100).toFixed(digits)}%`;
}

const PARTS = (timezone: string, withTime: boolean) =>
  new Intl.DateTimeFormat("en-GB", {
    timeZone: timezone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    ...(withTime ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23" as const } : {}),
  });

/** `10/05/2024 08:14`, in the application's timezone. */
export function formatStamp(iso: string | null, timezone: string): string {
  if (!iso) return "—";
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return "—";
  return PARTS(timezone, true).format(moment).replace(",", "");
}

const SHORT_PARTS = (timezone: string) =>
  new Intl.DateTimeFormat("en-GB", {
    timeZone: timezone,
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });

/**
 * `10/05 08:14` - the day, the month and the time, without the year, in the application's
 * timezone. For the tight tables where the year is the same on every row and costs a column.
 */
export function formatShortStamp(iso: string | null, timezone: string): string {
  if (!iso) return "—";
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return "—";
  return SHORT_PARTS(timezone).format(moment).replace(",", "");
}

/** `12/06/2024` from an ISO instant or a plain `YYYY-MM-DD` date. */
export function formatDate(value: string | null, timezone: string): string {
  if (!value) return "—";
  // A plain date has no zone to convert from: it is already the day it names.
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [year, month, day] = value.split("-");
    return `${day}/${month}/${year}`;
  }
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime())) return "—";
  return PARTS(timezone, false).format(moment);
}

/** A quantity with its unit: `1,280 GB`, `10 TB`. */
export function formatQuantity(value: number, unit: string): string {
  return `${plain(value, 1)} ${unit}`;
}

const HEBREW = /[\u0590-\u05ff]/;

/**
 * A value written at the end of a bar, in the order a Hebrew reader reads it.
 *
 * The plot is left to right, and the bidirectional algorithm puts a number that follows a Hebrew
 * word on the *left* of it - the word on the right, the number on the left, which reads backwards
 * for a Hebrew reader. Each word and each number is wrapped in its own left-to-right isolate, so
 * the pieces keep the order they were written in (`ימ׳ 7.3`: the unit on the left, the number on
 * the right - read right to left, the number first). A label with no Hebrew in it (`152 TB`,
 * `17.4%`) is left exactly as it was.
 */
export function readableLabel(text: unknown): string {
  const label = String(text ?? "");
  if (!HEBREW.test(label)) return label;
  return label
    .split(" ")
    .map((part) => (part ? `\u2066${part}\u2069` : part))
    .join(" ");
}
