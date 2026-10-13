import {
  addDays,
  startOfZonedDay,
  zonedDateAt,
  type ZonedDate,
} from "@/features/time-range/zonedTime";

import { shortDate } from "./calendar";
import { formatGap } from "./text";

/**
 * The geometry and the words of an activity's schedule: where it sits on a ruler of
 * the days it touches, and how it stands against the clock.
 *
 * Positions are by *elapsed* time, as the day view's are, so a 23- or 25-hour day is
 * drawn at its true length. Everything is in the application's zone.
 */

/** More days than this and a per-day ruler is a comb, not a ruler. */
export const MAX_RULER_DAYS = 14;

export interface RulerDay {
  key: string;
  /** "6/9". */
  label: string;
  /** Its share of the ruler, 0-100. */
  weight: number;
}

export interface Ribbon {
  /** The days the ruler is made of, in order; empty when there are too many. */
  days: RulerDay[];
  /** Where the activity starts and how wide it is, as a percentage of the ruler. */
  startPct: number;
  widthPct: number;
  /** Where the clock stands on the ruler, when it is inside it. */
  nowPct: number | null;
  /** Whether the activity begins and ends on one local date. */
  sameDay: boolean;
}

const pct = (value: number, from: number, to: number) => ((value - from) / (to - from)) * 100;

const sameDate = (a: ZonedDate, b: ZonedDate) =>
  a.year === b.year && a.month === b.month && a.day === b.day;

/** The ruler for an interval, or null when it has no length. */
export function buildRibbon(
  start: number,
  end: number,
  now: number,
  timeZone: string,
): Ribbon | null {
  if (!(end > start)) return null;
  const first = zonedDateAt(start, timeZone);
  const last = zonedDateAt(end - 1, timeZone);
  const sameDay = sameDate(first, last);

  const dates: ZonedDate[] = [first];
  while (!sameDate(dates[dates.length - 1]!, last) && dates.length <= MAX_RULER_DAYS) {
    dates.push(addDays(dates[dates.length - 1]!, 1));
  }

  // Too long for a day-by-day ruler: the ruler is the interval itself.
  if (dates.length > MAX_RULER_DAYS) {
    return {
      days: [],
      startPct: 0,
      widthPct: 100,
      nowPct: now >= start && now < end ? pct(now, start, end) : null,
      sameDay,
    };
  }

  const bounds = dates.map((date) => startOfZonedDay(date, timeZone));
  bounds.push(startOfZonedDay(addDays(last, 1), timeZone));
  const from = bounds[0]!;
  const to = bounds[bounds.length - 1]!;
  return {
    days: dates.map((date, index) => ({
      key: `${date.year}-${date.month}-${date.day}`,
      label: shortDate(date),
      weight: ((bounds[index + 1]! - bounds[index]!) / (to - from)) * 100,
    })),
    startPct: pct(start, from, to),
    widthPct: ((end - start) / (to - from)) * 100,
    nowPct: now >= from && now < to ? pct(now, from, to) : null,
    sameDay,
  };
}

export interface ScheduleStanding {
  /**
   * How the sentence is drawn: `upcoming` (blue) for what has yet to happen, `late` (warm) for
   * what should have happened by now, `running` (green, with a live dot), `done` (quiet).
   */
  kind: "upcoming" | "late" | "running" | "done";
  text: string;
}

/**
 * The company's Change statuses, by their `u_state` value. The server's labels are what the
 * page shows for the status itself; these only say which sentence the status calls for.
 */
export const STATE_NEW = -5;
export const STATE_AWAITING_APPROVAL = -2;
export const STATE_AWAITING_EXECUTION = -3;
export const STATE_IMPLEMENT = -1;
export const STATE_CLOSED = 3;
export const STATE_CANCELED = 4;

export interface StandingInput {
  /** The activity's status (`u_state`). */
  state: number | null;
  /** The planned start, as stored in the database. */
  start: number | null;
  now: number;
  /** The application zone: yesterday is a calendar day there, not 24 hours. */
  timeZone: string;
  /**
   * When the activity entered its status, as CloudVision observed it; null when that moment was
   * never seen. The sentence then says what is known and leaves the time out - it is never
   * guessed from some other date.
   */
  stateSince: number | null;
}

/** Whole calendar days from `from` to `to` on the clock in `timeZone`: 0 for the same date. */
function calendarDays(from: number, to: number, timeZone: string): number {
  return Math.round(
    (startOfZonedDay(zonedDateAt(to, timeZone), timeZone) -
      startOfZonedDay(zonedDateAt(from, timeZone), timeZone)) /
      86_400_000,
  );
}

/**
 * How long ago a moment was, as people say it: by the calendar, not by counting hours. Today it is
 * the time that has passed; once midnight has been crossed it is "אתמול", then "לפני יומיים", then
 * "לפני N ימים". On a Thursday, 22 hours ago is yesterday and 34 hours ago is two days ago.
 */
export function ago(now: number, moment: number, timeZone: string): string {
  const days = calendarDays(moment, now, timeZone);
  if (days <= 0) return `לפני ${formatGap(Math.max(0, now - moment))}`;
  if (days === 1) return "אתמול";
  if (days === 2) return "לפני יומיים";
  return `לפני ${days} ימים`;
}

/** How far ahead a moment is, by the calendar: today in hours, then tomorrow, the day after, N days. */
export function inTime(now: number, moment: number, timeZone: string): string {
  const days = calendarDays(now, moment, timeZone);
  if (days <= 0) return `בעוד ${formatGap(Math.max(0, moment - now))}`;
  if (days === 1) return "מחר";
  if (days === 2) return "מחרתיים";
  return `בעוד ${days} ימים`;
}

/**
 * Where the activity stands, in words, from its **status** and its planned start - the dates
 * alone say nothing about whether an activity happened. The difference of time is always
 * between now and a stored moment: the planned start, or when the status was entered.
 *
 * - opened or awaiting approval: has no approval yet, and should start / was to start at ...;
 * - awaiting execution: was approved (and when), has not started - and, when its start has
 *   passed, that it was to start by now;
 * - in execution: only that it is;
 * - closed or cancelled: that it is, and how long ago it became so.
 *
 * No sentence for a status this page does not know.
 */
export function standing({
  state,
  start,
  now,
  timeZone,
  stateSince,
}: StandingInput): ScheduleStanding | null {
  switch (state) {
    case STATE_NEW:
    case STATE_AWAITING_APPROVAL: {
      const base = "הפעילות עדיין לא קיבלה אישור";
      if (start === null) return { kind: "upcoming", text: base };
      if (start < now) {
        return { kind: "late", text: `${base} והייתה אמורה להתחיל ${ago(now, start, timeZone)}` };
      }
      return { kind: "upcoming", text: `${base} ואמורה להתחיל ${inTime(now, start, timeZone)}` };
    }
    case STATE_AWAITING_EXECUTION: {
      const base = "הפעילות אושרה";
      if (start === null) return { kind: "upcoming", text: base };
      if (start < now) {
        return { kind: "late", text: `${base} והייתה אמורה להתחיל ${ago(now, start, timeZone)}` };
      }
      return { kind: "upcoming", text: `${base} ואמורה להתחיל ${inTime(now, start, timeZone)}` };
    }
    case STATE_IMPLEMENT:
      return { kind: "running", text: "הסטטוס של הפעילות הוא בביצוע" };
    case STATE_CLOSED:
      return {
        kind: "done",
        text:
          stateSince === null
            ? "הפעילות הסתיימה"
            : `הפעילות הסתיימה ${ago(now, stateSince, timeZone)}`,
      };
    case STATE_CANCELED:
      return {
        kind: "done",
        text:
          stateSince === null ? "הפעילות בוטלה" : `הפעילות בוטלה ${ago(now, stateSince, timeZone)}`,
      };
    default:
      return null;
  }
}

/**
 * Whether the stated duration disagrees with the gap between the two dates. They
 * are one fact written three ways, so a disagreement is a data fault worth a quiet
 * mention - never a reason to hide either value.
 */
export function durationDisagrees(start: number, end: number, durationSeconds: number): boolean {
  return Math.abs((end - start) / 1000 - durationSeconds) > 60;
}
