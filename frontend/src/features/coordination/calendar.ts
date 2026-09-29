/**
 * Dates for the coordination board: which local dates a selection shows, how
 * calendar navigation moves, and how dates and ranges are written.
 *
 * Everything is calendar arithmetic on local dates in the application zone -
 * `addDays` on a `ZonedDate`, never `+ 86_400_000` on an instant - because a
 * local week is not always seven times twenty-four hours.
 *
 * Weeks begin on **Sunday**. Names are written from fixed tables rather than
 * `Intl` month and weekday names, so a title is the same string in every
 * browser and in every test.
 */

import {
  addDays,
  addMonths,
  dayOfWeek,
  daysInMonth,
  formatZonedDate,
  parseZonedDate,
  startOfZonedDay,
  zonedClockAt,
  type ZonedDate,
} from "@/features/time-range/zonedTime";

import type { TimeSelection, WeekOffset } from "./selection";

export const HEBREW_WEEKDAYS = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"] as const;

export const HEBREW_MONTHS = [
  "ינואר",
  "פברואר",
  "מרץ",
  "אפריל",
  "מאי",
  "יוני",
  "יולי",
  "אוגוסט",
  "ספטמבר",
  "אוקטובר",
  "נובמבר",
  "דצמבר",
] as const;

const ENGLISH_MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
] as const;

/** The Sunday that begins the week a date falls in. */
export function startOfWeek(date: ZonedDate): ZonedDate {
  return addDays(date, -dayOfWeek(date));
}

export function isWeekend(date: ZonedDate): boolean {
  const weekday = dayOfWeek(date);
  return weekday === 5 || weekday === 6;
}

function run(start: ZonedDate, count: number): ZonedDate[] {
  return Array.from({ length: count }, (_, index) => addDays(start, index));
}

/** A group of seven consecutive dates and what to call it. */
export interface WeekGroup {
  offset: WeekOffset | null;
  dates: ZonedDate[];
}

export interface VisibleRange {
  /** Every local date shown, in chronological order. */
  dates: ZonedDate[];
  /** `YYYY-MM-DD` of the first date, and of the first date *after* the last. */
  startDate: string;
  endDateExclusive: string;
  /** Seven-date groups - week headers on a multi-week board, rows in a month. */
  weeks: WeekGroup[];
  /** For a month view: the month being shown, so adjacent-month dates can be muted. */
  month: { year: number; month: number } | null;
}

function toRange(
  dates: ZonedDate[],
  offsets: (WeekOffset | null)[],
  month: VisibleRange["month"],
): VisibleRange {
  const weeks: WeekGroup[] = [];
  for (let index = 0; index < dates.length; index += 7) {
    weeks.push({ offset: offsets[index / 7] ?? null, dates: dates.slice(index, index + 7) });
  }
  return {
    dates,
    startDate: formatZonedDate(dates[0]!),
    endDateExclusive: formatZonedDate(addDays(dates[dates.length - 1]!, 1)),
    weeks,
    month,
  };
}

/**
 * The local dates a selection shows, relative to the captured `today`.
 *
 * Presets are always relative to the business-zone "today" captured when the
 * page opened, so a board left open over midnight does not quietly slide.
 */
export function visibleRange(selection: TimeSelection, today: ZonedDate): VisibleRange {
  if (selection.kind === "presets") {
    const first = addDays(startOfWeek(today), 7 * selection.fromWeek);
    const weeks = selection.toWeek - selection.fromWeek + 1;
    const offsets = Array.from({ length: weeks }, (_, i) => (selection.fromWeek + i) as WeekOffset);
    return toRange(run(first, 7 * weeks), offsets, null);
  }
  const anchor = parseZonedDate(selection.anchorDate) ?? today;
  if (selection.view === "day") {
    return toRange([anchor], [null], null);
  }
  if (selection.view === "week") {
    return toRange(run(startOfWeek(anchor), 7), [null], null);
  }
  const first = { year: anchor.year, month: anchor.month, day: 1 };
  const last = {
    year: anchor.year,
    month: anchor.month,
    day: daysInMonth(anchor.year, anchor.month),
  };
  const gridStart = startOfWeek(first);
  const gridEnd = addDays(startOfWeek(last), 6);
  const count =
    Math.round(
      (Date.UTC(gridEnd.year, gridEnd.month - 1, gridEnd.day) -
        Date.UTC(gridStart.year, gridStart.month - 1, gridStart.day)) /
        86_400_000,
    ) + 1;
  const dates = run(gridStart, count);
  return toRange(
    dates,
    dates.filter((_, i) => i % 7 === 0).map(() => null),
    {
      year: anchor.year,
      month: anchor.month,
    },
  );
}

/** Move a calendar selection one period earlier (-1) or later (+1). */
export function stepCalendar(selection: TimeSelection, direction: -1 | 1): TimeSelection {
  if (selection.kind !== "calendar") return selection;
  const anchor = parseZonedDate(selection.anchorDate);
  if (!anchor) return selection;
  const next =
    selection.view === "day"
      ? addDays(anchor, direction)
      : selection.view === "week"
        ? addDays(anchor, 7 * direction)
        : addMonths(anchor, direction);
  return { ...selection, anchorDate: formatZonedDate(next) };
}

/** The instants at which each shown date begins, plus the end of the last. */
export function dayBoundaries(dates: ZonedDate[], timeZone: string): number[] {
  const bounds = dates.map((date) => startOfZonedDay(date, timeZone));
  bounds.push(startOfZonedDay(addDays(dates[dates.length - 1]!, 1), timeZone));
  return bounds;
}

// --- words ---------------------------------------------------------------------

export function englishDate(date: ZonedDate): string {
  return `${ENGLISH_MONTHS[date.month - 1]} ${date.day}, ${date.year}`;
}

/** "6 - 12 בספטמבר 2026", or the long form when the range crosses a month. */
export function hebrewDayRange(first: ZonedDate, last: ZonedDate): string {
  const month = (date: ZonedDate) => `ב${HEBREW_MONTHS[date.month - 1]}`;
  if (first.year !== last.year) {
    return `${first.day} ${month(first)} ${first.year} - ${last.day} ${month(last)} ${last.year}`;
  }
  if (first.month !== last.month) {
    return `${first.day} ${month(first)} - ${last.day} ${month(last)} ${last.year}`;
  }
  return `${first.day} - ${last.day} ${month(last)} ${last.year}`;
}

export function hebrewLongDate(date: ZonedDate): string {
  return `יום ${HEBREW_WEEKDAYS[dayOfWeek(date)]}, ${date.day} ב${HEBREW_MONTHS[date.month - 1]} ${date.year}`;
}

export function shortDate(date: ZonedDate): string {
  return `${date.day}/${date.month}`;
}

export interface BoardTitle {
  title: string;
  /** Whether the title is English dates (LTR) or Hebrew prose (RTL). */
  titleDir: "ltr" | "rtl";
  subtitle: string | null;
}

/**
 * The line under a range title: how many dates the board shows, and nothing
 * else. The highlighted buttons already say which weeks they are.
 */
export function daysSummary(range: VisibleRange): string {
  return `${range.dates.length} ימים`;
}

export function boardTitle(selection: TimeSelection, range: VisibleRange): BoardTitle {
  const first = range.dates[0]!;
  const last = range.dates[range.dates.length - 1]!;
  const span = `${englishDate(first)} – ${englishDate(last)}`;
  if (selection.kind === "presets" || selection.view === "week") {
    return { title: span, titleDir: "ltr", subtitle: daysSummary(range) };
  }
  if (selection.view === "day") {
    return { title: hebrewLongDate(first), titleDir: "rtl", subtitle: null };
  }
  const focus = range.month!;
  return {
    title: `${HEBREW_MONTHS[focus.month - 1]} ${focus.year}`,
    titleDir: "rtl",
    subtitle: null,
  };
}

// --- instants --------------------------------------------------------------------

const pad = (value: number): string => String(value).padStart(2, "0");

/** "07:30" in the application zone. */
export function clockTime(instant: number, timeZone: string): string {
  const clock = zonedClockAt(instant, timeZone);
  return `${pad(clock.hour)}:${pad(clock.minute)}`;
}

/** "8/9 07:30" in the application zone. */
export function dayAndTime(instant: number, timeZone: string): string {
  const clock = zonedClockAt(instant, timeZone);
  return `${clock.day}/${clock.month} ${pad(clock.hour)}:${pad(clock.minute)}`;
}

/** "08.09.2026 07:30", the modal's full form. */
export function fullDateTime(instant: number, timeZone: string): string {
  const clock = zonedClockAt(instant, timeZone);
  return `${pad(clock.day)}.${pad(clock.month)}.${clock.year} ${pad(clock.hour)}:${pad(clock.minute)}`;
}

/**
 * How a card writes its interval: hours alone when it starts and ends on one
 * local date, both dates when it does not.
 *
 * An activity ending at the next midnight is still a same-day activity - it
 * does not occupy the following date - and is written as ending at 24:00 so
 * the label does not claim otherwise.
 */
export function intervalLabel(start: number, end: number, timeZone: string): string {
  const from = zonedClockAt(start, timeZone);
  const to = zonedClockAt(end, timeZone);
  const sameDay = from.year === to.year && from.month === to.month && from.day === to.day;
  if (sameDay) return `${clockTime(start, timeZone)} - ${clockTime(end, timeZone)}`;
  const nextMidnight = startOfZonedDay(
    addDays({ year: from.year, month: from.month, day: from.day }, 1),
    timeZone,
  );
  if (end === nextMidnight) return `${clockTime(start, timeZone)} - 24:00`;
  return `${dayAndTime(start, timeZone)} - ${dayAndTime(end, timeZone)}`;
}
