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

/** The same, short, for the Problems charts: `12.4 ש'`. */
const UNIT_SHORT: Record<DurationUnit, string> = { minutes: "דק'", hours: "ש'", days: "ימ'" };

export function inUnit(seconds: number, unit: DurationUnit): number {
  return seconds / UNIT_SECONDS[unit];
}

function plain(value: number, digits = 1): string {
  const rounded = Number(value.toFixed(digits));
  return rounded.toLocaleString("en-US", { maximumFractionDigits: digits });
}

/**
 * `110 דק'`, `42 שעות`, `3.5 ימים` - a bar's value, in the chart's unit; `12.4 ש'` when `short`, the
 * way the Problems charts write it.
 */
export function formatBarDuration(seconds: number, unit: DurationUnit, short = false): string {
  return `${plain(inUnit(seconds, unit))} ${(short ? UNIT_SHORT : UNIT_SUFFIX)[unit]}`;
}

/**
 * The ranked figure of a Problems table, short: `52.6 ש'`, and in days - `26.2 ימ'` - once it is
 * long enough that hours stop being a number anyone can picture.
 */
export function formatChipDuration(seconds: number): string {
  return seconds < 3 * DAY ? `${plain(seconds / HOUR)} ש'` : `${plain(seconds / DAY)} ימ'`;
}

/**
 * A duration as a person says it: `4 שעות 32 דק'`, `5 ימים 5 שעות`, `58 דק'`.
 *
 * The two largest units that are not zero, so a row reads at a glance and the cell stays one
 * short line.
 */
export function formatTableDuration(seconds: number): string {
  const total = Math.round(seconds);
  if (total < MINUTE) return total === 0 ? "0 דק'" : "פחות מדקה";
  const days = Math.floor(total / DAY);
  const hours = Math.floor((total % DAY) / HOUR);
  const minutes = Math.floor((total % HOUR) / MINUTE);
  if (days > 0) return hours > 0 ? `${days} ימים ${hours} שעות` : `${days} ימים`;
  if (hours > 0) return minutes > 0 ? `${hours} שעות ${minutes} דק'` : `${hours} שעות`;
  return `${minutes} דק'`;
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

/** A quantity with its unit: `1,280 GB`, `8 vCPU`. */
export function formatQuantity(value: number, unit: string): string {
  return `${plain(value, 1)} ${unit}`;
}
