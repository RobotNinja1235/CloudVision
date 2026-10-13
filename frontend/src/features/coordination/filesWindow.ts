import type { FilesWindow } from "@/types/coordination";

import { clockTime, fullDateTime } from "./calendar";

/**
 * Where the files of the activities on the board stand - one quiet line, and nothing to press.
 *
 * The files are not something a person asks for, and not something the page asks for either: the
 * synchronisation lists the files of the activities from last week to next month in one request
 * every cycle and keeps PostgreSQL current, so using the filters, opening a record or a file only
 * reads what is already there. This line says how current that is - when the files were last
 * refreshed, that the last refresh did not complete, or that the dates on the board are outside
 * the ones kept up to date - in plain words, with no table, no count of requests and no technical
 * reason. When there is nothing to say it is not there.
 */

export interface DisplayedRange {
  /** First local date shown, `YYYY-MM-DD`. */
  startDate: string;
  /** First local date after the last one shown. */
  endDateExclusive: string;
}

export interface FilesWindowMessage {
  text: string;
  /** Worth the reader's eye: the last refresh did not complete. */
  problem: boolean;
}

const DAY_MS = 86_400_000;

/** `"2026-11-15"` -> `"14.11"`: the last date *inside* an exclusive end, as day and month. */
function lastInside(endDateExclusive: string): string {
  const [year, month, day] = endDateExclusive.split("-").map(Number) as [number, number, number];
  const last = new Date(Date.UTC(year, month - 1, day) - DAY_MS);
  return `${String(last.getUTCDate()).padStart(2, "0")}.${String(last.getUTCMonth() + 1).padStart(2, "0")}`;
}

/** `"2026-09-27"` -> `"27.09"`. */
function dayAndMonth(date: string): string {
  const [, month, day] = date.split("-");
  return `${day}.${month}`;
}

/** A moment as people say it: the time when it is today, the date and the time otherwise. */
function when(instant: string, now: number, timeZone: string): string {
  const moment = Date.parse(instant);
  if (Number.isNaN(moment)) return instant;
  const sameDay =
    fullDateTime(moment, timeZone).split(" ")[0] === fullDateTime(now, timeZone).split(" ")[0];
  return sameDay ? clockTime(moment, timeZone) : fullDateTime(moment, timeZone);
}

/** Whether every date on the board is one whose files are kept up to date. */
export function isInsideWindow(window: FilesWindow, range: DisplayedRange): boolean {
  return (
    range.startDate >= window.start_date && range.endDateExclusive <= window.end_date_exclusive
  );
}

export function filesWindowMessage(
  window: FilesWindow | undefined,
  range: DisplayedRange | null,
  timeZone: string,
  now: number = Date.now(),
): FilesWindowMessage | null {
  if (!window || window.state === "disabled") return null;

  if (range && !isInsideWindow(window, range)) {
    return {
      text: `קבצי הפעילויות מתעדכנים רק לפעילויות בין ${dayAndMonth(window.start_date)} ל-${lastInside(window.end_date_exclusive)}`,
      problem: false,
    };
  }
  if (window.state === "never") {
    return { text: "הקבצים יתעדכנו בסנכרון הקרוב", problem: false };
  }
  if (window.state === "failed") {
    return {
      text: window.refreshed_at
        ? `עדכון הקבצים האחרון נכשל; מוצגים הקבצים מ-${when(window.refreshed_at, now, timeZone)}`
        : "עדכון הקבצים נכשל",
      problem: true,
    };
  }
  return window.refreshed_at
    ? { text: `הקבצים עודכנו ב-${when(window.refreshed_at, now, timeZone)}`, problem: false }
    : null;
}
