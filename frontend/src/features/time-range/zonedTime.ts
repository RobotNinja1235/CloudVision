/**
 * Calendar arithmetic in a named IANA timezone.
 *
 * Dashboards ask questions like "what happened yesterday". Yesterday is a
 * property of a *place*, not of the viewer's laptop, and CloudVision's answer
 * has to be the same whether the operator is in Tel Aviv or on holiday in
 * Denver. So every boundary here is built from calendar parts in the
 * configured application timezone and only then turned into an instant.
 *
 * Two rules this module exists to enforce:
 *
 * **A local day is not 24 hours.** On a DST transition it is 23 or 25. Any
 * arithmetic that adds `86_400_000` to a start-of-day is wrong twice a year,
 * and wrong in a way nobody notices until a daily total is silently short an
 * hour of records.
 *
 * **The browser timezone is never the authority.** Nothing in this file reads
 * the host zone; every function takes the zone explicitly.
 *
 * It uses `Intl`, which is part of the JavaScript engine. That matters for the
 * closed-network deployment: no timezone database is fetched, and no date
 * library is added to the bundle to do what the platform already does.
 */

/** A calendar date in some timezone, with no time and no offset attached. */
export interface ZonedDate {
  year: number;
  month: number; // 1-12, not the 0-based trap
  day: number;
}

const PART_FORMATTERS = new Map<string, Intl.DateTimeFormat>();

function formatterFor(timeZone: string): Intl.DateTimeFormat {
  let formatter = PART_FORMATTERS.get(timeZone);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat("en-US", {
      timeZone,
      hour12: false,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    PART_FORMATTERS.set(timeZone, formatter);
  }
  return formatter;
}

interface WallClock extends ZonedDate {
  hour: number;
  minute: number;
  second: number;
}

/** The wall-clock reading in `timeZone` at a given instant. */
function wallClockAt(instant: number, timeZone: string): WallClock {
  const parts = formatterFor(timeZone).formatToParts(new Date(instant));
  const read = (type: Intl.DateTimeFormatPartTypes): number => {
    const part = parts.find((candidate) => candidate.type === type);
    return part ? Number(part.value) : 0;
  };
  return {
    year: read("year"),
    month: read("month"),
    day: read("day"),
    // Some engines render midnight as hour 24 under hour12:false.
    hour: read("hour") % 24,
    minute: read("minute"),
    second: read("second"),
  };
}

/**
 * The zone's UTC offset, in milliseconds, at a specific instant.
 *
 * Derived by formatting the instant in the zone and reading the result back as
 * though it were UTC. The difference is the offset that applied *then* - which
 * is the only way to get it right across a DST boundary.
 */
export function zoneOffsetMs(instant: number, timeZone: string): number {
  const clock = wallClockAt(instant, timeZone);
  const asIfUtc = Date.UTC(
    clock.year,
    clock.month - 1,
    clock.day,
    clock.hour,
    clock.minute,
    clock.second,
  );
  return asIfUtc - instant;
}

/** Whether a zone identifier is one the platform actually knows. */
export function isValidTimeZone(timeZone: string): boolean {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone });
    return true;
  } catch {
    return false;
  }
}

/** The full wall-clock reading in `timeZone` at a given instant. */
export function zonedClockAt(
  instant: number,
  timeZone: string,
): ZonedDate & { hour: number; minute: number } {
  const { year, month, day, hour, minute } = wallClockAt(instant, timeZone);
  return { year, month, day, hour, minute };
}

/** The calendar date in `timeZone` at a given instant. */
export function zonedDateAt(instant: number, timeZone: string): ZonedDate {
  const { year, month, day } = wallClockAt(instant, timeZone);
  return { year, month, day };
}

/**
 * The instant at which a calendar day begins in `timeZone`.
 *
 * Resolved in two passes. The first guess uses the offset in force at the
 * naive UTC reading of that wall time; applying it can land on the other side
 * of a transition, so the offset is re-read at the candidate instant and
 * applied again if it changed. That second pass is what makes spring-forward
 * and fall-back days come out right.
 */
export function startOfZonedDay(date: ZonedDate, timeZone: string): number {
  return instantOfWallTime(date, 0, 0, timeZone);
}

/**
 * The instant at which a wall-clock reading occurs in `timeZone`.
 *
 * The same two-pass resolution as `startOfZonedDay`, for a reading that is not
 * midnight. A time that does not exist (the hour skipped when the clocks go
 * forward) lands on the instant after the gap; one that occurs twice (the hour
 * repeated when they go back) is the first of the two. Both are what the
 * platform's own date handling does, and neither is a case worth an error: the
 * reader picked a time on a clock, and the clock has one answer for it.
 */
export function instantOfWallTime(
  date: ZonedDate,
  hour: number,
  minute: number,
  timeZone: string,
): number {
  const naive = Date.UTC(date.year, date.month - 1, date.day, hour, minute, 0);
  const firstOffset = zoneOffsetMs(naive, timeZone);
  const candidate = naive - firstOffset;
  const settledOffset = zoneOffsetMs(candidate, timeZone);
  return settledOffset === firstOffset ? candidate : naive - settledOffset;
}

/** Day of week for a calendar date: 0 = Sunday, matching the working week here. */
export function dayOfWeek(date: ZonedDate): number {
  return new Date(Date.UTC(date.year, date.month - 1, date.day)).getUTCDay();
}

/** Shift a calendar date by whole days, rolling months and years correctly. */
export function addDays(date: ZonedDate, days: number): ZonedDate {
  const shifted = new Date(Date.UTC(date.year, date.month - 1, date.day + days));
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
  };
}

/** The number of days in a calendar month. */
export function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

/**
 * Shift a calendar date by whole months, clamping the day.
 *
 * 31 March minus one month is 28 February - or 29 in a leap year. Letting the
 * day overflow into the next month instead would make "the last three months"
 * quietly start on a day the user did not pick.
 */
export function addMonths(date: ZonedDate, months: number): ZonedDate {
  const zeroBased = date.year * 12 + (date.month - 1) + months;
  const year = Math.floor(zeroBased / 12);
  const month = (zeroBased % 12) + 1;
  return { year, month, day: Math.min(date.day, daysInMonth(year, month)) };
}

/** Shift a calendar date by whole years, clamping 29 February. */
export function addYears(date: ZonedDate, years: number): ZonedDate {
  return addMonths(date, years * 12);
}

/** The first day of the calendar month a date falls in. */
export function startOfMonth(date: ZonedDate): ZonedDate {
  return { year: date.year, month: date.month, day: 1 };
}

/** `YYYY-MM-DD`, the form the date inputs and tests use. */
export function formatZonedDate(date: ZonedDate): string {
  const pad = (value: number): string => String(value).padStart(2, "0");
  return `${date.year}-${pad(date.month)}-${pad(date.day)}`;
}

/** A wall-clock reading to the minute: what a `datetime-local` field holds. */
export interface ZonedDateTime extends ZonedDate {
  hour: number;
  minute: number;
}

/** `YYYY-MM-DDTHH:mm`, the form a `datetime-local` input and tests use. */
export function formatZonedDateTime(instant: number, timeZone: string): string {
  const clock = zonedClockAt(instant, timeZone);
  const pad = (value: number): string => String(value).padStart(2, "0");
  return `${formatZonedDate(clock)}T${pad(clock.hour)}:${pad(clock.minute)}`;
}

/**
 * Parse `YYYY-MM-DDTHH:mm` (seconds are accepted and ignored), returning null for
 * anything that is not a real date and a real time.
 */
export function parseZonedDateTime(value: string): ZonedDateTime | null {
  const match = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})(?::\d{2}(?:\.\d+)?)?$/.exec(value.trim());
  if (!match) {
    return null;
  }
  const date = parseZonedDate(match[1] ?? "");
  const hour = Number(match[2]);
  const minute = Number(match[3]);
  if (!date || hour > 23 || minute > 59) {
    return null;
  }
  return { ...date, hour, minute };
}

/** Parse `YYYY-MM-DD`, returning null for anything that is not one. */
export function parseZonedDate(value: string): ZonedDate | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  if (!match) {
    return null;
  }
  const [, year, month, day] = match.map(Number) as [number, number, number, number];
  if (month < 1 || month > 12 || day < 1 || day > daysInMonth(year, month)) {
    return null;
  }
  return { year, month, day };
}
