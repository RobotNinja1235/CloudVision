/**
 * Which time window the coordination board shows, and how clicks change it.
 *
 * Two families of control, and a selection belongs to exactly one of them:
 *
 * - **Presets** - relative weeks (`השבוע הנוכחי`, `שבוע הבא`, `שבוע +2`,
 *   `שבוע +3`), selected as one *contiguous* interval of offsets.
 * - **Calendar** - exactly one of day / week / month, around an anchor date.
 *   The anchor moves with the arrows; the buttons light only while it is in
 *   the current day, week or month.
 *
 * A discriminated union rather than a handful of booleans, so a state in which
 * "next week" and "day" are both highlighted cannot be represented at all.
 *
 * The preset interval is stored as its two ends, `[fromWeek, toWeek]`, which
 * makes a gap impossible by construction: there is no way to write down
 * "current week and +3 but not the two between".
 */

import {
  addDays,
  dayOfWeek,
  formatZonedDate,
  parseZonedDate,
} from "@/features/time-range/zonedTime";

export type WeekOffset = 0 | 1 | 2 | 3;
export type CalendarView = "day" | "week" | "month";

export type TimeSelection =
  | { kind: "presets"; fromWeek: WeekOffset; toWeek: WeekOffset }
  | { kind: "calendar"; view: CalendarView; anchorDate: string };

export const WEEK_OFFSETS: readonly WeekOffset[] = [0, 1, 2, 3];
export const CALENDAR_VIEWS: readonly CalendarView[] = ["day", "week", "month"];

/** Next week only: what the coordination meeting normally reviews. */
export const DEFAULT_SELECTION: TimeSelection = { kind: "presets", fromWeek: 1, toWeek: 1 };

export const PRESET_LABELS: Record<WeekOffset, string> = {
  0: "השבוע הנוכחי",
  1: "שבוע הבא",
  2: "שבוע +2",
  3: "שבוע +3",
  // 2: "שבוע הבא 2x",
  // 3: "שבוע הבא 3x",
};

export const VIEW_LABELS: Record<CalendarView, string> = {
  day: "היום",
  week: "השבוע",
  month: "החודש",
};

function single(week: WeekOffset): TimeSelection {
  return { kind: "presets", fromWeek: week, toWeek: week };
}

/**
 * The selection after a preset is clicked.
 *
 * | before  | click | after    | why                                     |
 * |---------|-------|----------|-----------------------------------------|
 * | [1]     | 2     | [1,2]    | adjacent: extend                        |
 * | [2,3]   | 1     | [1,2,3]  | adjacent below: extend                  |
 * | [2,3]   | 0     | [0]      | a gap: replace, never fill it silently  |
 * | [0,1]   | 3     | [3]      | a gap: replace                          |
 * | [1]     | 1     | [1]      | never an empty board                    |
 * | [1,2,3] | 1     | [2,3]    | a selected boundary: shrink             |
 * | [1,2,3] | 2     | [2]      | a selected interior week: reset to it   |
 * | calendar| 2     | [2]      | the other family: switch                |
 */
export function clickPreset(current: TimeSelection, week: WeekOffset): TimeSelection {
  if (current.kind === "calendar") return single(week);
  const { fromWeek: from, toWeek: to } = current;
  if (week === from - 1) return { kind: "presets", fromWeek: week, toWeek: to };
  if (week === to + 1) return { kind: "presets", fromWeek: from, toWeek: week };
  if (week < from - 1 || week > to + 1) return single(week);
  if (from === to) return current;
  if (week === from) return { kind: "presets", fromWeek: (from + 1) as WeekOffset, toWeek: to };
  if (week === to) return { kind: "presets", fromWeek: from, toWeek: (to - 1) as WeekOffset };
  return single(week);
}

/**
 * The selection after `היום`, `השבוע` or `החודש` is clicked.
 *
 * The three buttons name the *current* period - today, this week, this month -
 * so each one goes there, whatever the board was showing before. Clicking the
 * one that is already showing its period changes nothing.
 */
export function clickView(view: CalendarView, today: string): TimeSelection {
  return { kind: "calendar", view, anchorDate: today };
}

/** A week header on the board: that one relative week, alone. */
export function selectWeek(week: WeekOffset): TimeSelection {
  return single(week);
}

/** A date header on the board: that one day. */
export function selectDay(date: string): TimeSelection {
  return { kind: "calendar", view: "day", anchorDate: date };
}

export function isPresetSelected(selection: TimeSelection, week: WeekOffset): boolean {
  return selection.kind === "presets" && week >= selection.fromWeek && week <= selection.toWeek;
}

function sundayOf(date: string): string | null {
  const parsed = parseZonedDate(date);
  return parsed ? formatZonedDate(addDays(parsed, -dayOfWeek(parsed))) : null;
}

/**
 * Whether `היום` / `השבוע` / `החודש` is lit.
 *
 * Only while the board shows exactly that current period. Step to another day,
 * week or month with the arrows and no button is lit, because none of them
 * describes what is on screen; step back and the button lights again. A date
 * picked from the board that is not today lights nothing, for the same reason.
 */
export function isViewSelected(
  selection: TimeSelection,
  view: CalendarView,
  today: string,
): boolean {
  if (selection.kind !== "calendar" || selection.view !== view) return false;
  if (view === "day") return selection.anchorDate === today;
  if (view === "week") return sundayOf(selection.anchorDate) === sundayOf(today);
  return selection.anchorDate.slice(0, 7) === today.slice(0, 7);
}

export function sameSelection(a: TimeSelection, b: TimeSelection): boolean {
  if (a.kind === "presets" && b.kind === "presets") {
    return a.fromWeek === b.fromWeek && a.toWeek === b.toWeek;
  }
  if (a.kind === "calendar" && b.kind === "calendar") {
    return a.view === b.view && a.anchorDate === b.anchorDate;
  }
  return false;
}

// --- URL ---------------------------------------------------------------------

const DATE = /^\d{4}-\d{2}-\d{2}$/;

function validDate(value: string): boolean {
  if (!DATE.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number) as [number, number, number];
  const probe = new Date(Date.UTC(year, month - 1, day));
  return (
    probe.getUTCFullYear() === year &&
    probe.getUTCMonth() === month - 1 &&
    probe.getUTCDate() === day
  );
}

function offset(value: string | null): WeekOffset | null {
  if (value === null || !/^[0-3]$/.test(value)) return null;
  return Number(value) as WeekOffset;
}

/**
 * Read a selection from the address bar.
 *
 * Anything that is not exactly a valid selection - an out-of-range week, a
 * reversed interval, an unknown view, an impossible date - normalises to the
 * default and says so, so the page can put the address right rather than
 * rendering a state nobody chose. Query values are input, never trusted.
 */
export function parseSelection(params: URLSearchParams): {
  selection: TimeSelection;
  valid: boolean;
} {
  const time = params.get("time");
  if (time === null) return { selection: DEFAULT_SELECTION, valid: true };
  if (time === "presets") {
    const from = offset(params.get("from"));
    const to = offset(params.get("to"));
    if (from !== null && to !== null && from <= to) {
      return { selection: { kind: "presets", fromWeek: from, toWeek: to }, valid: true };
    }
  }
  if (time === "calendar") {
    const view = params.get("view");
    const date = params.get("date") ?? "";
    if ((CALENDAR_VIEWS as readonly string[]).includes(view ?? "") && validDate(date)) {
      return {
        selection: { kind: "calendar", view: view as CalendarView, anchorDate: date },
        valid: true,
      };
    }
  }
  return { selection: DEFAULT_SELECTION, valid: false };
}

/** The address-bar form of a selection, merged over any other parameters. */
export function writeSelection(params: URLSearchParams, selection: TimeSelection): URLSearchParams {
  const next = new URLSearchParams(params);
  for (const key of ["time", "from", "to", "view", "date"]) next.delete(key);
  if (selection.kind === "presets") {
    next.set("time", "presets");
    next.set("from", String(selection.fromWeek));
    next.set("to", String(selection.toWeek));
  } else {
    next.set("time", "calendar");
    next.set("view", selection.view);
    next.set("date", selection.anchorDate);
  }
  return next;
}
