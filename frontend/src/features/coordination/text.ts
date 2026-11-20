/**
 * How coordination values are written for a person - kept out of the
 * component files so the components stay components.
 */

import type { CoordinationActivity, FieldValue } from "@/types/coordination";

import { fullDateTime } from "./calendar";
import { NO_TEAM_LABEL } from "./teamPalette";

/**
 * What an approval is called, wherever it is shown - the card's name, the
 * stamp's tooltip, the record's chip and bar. One word for one state, so the
 * same approval is never "approved" in one place and something else in another.
 * An approval has only that one state: it does not depend on the schedule.
 */
export const APPROVED_LABEL = "מאושר";

/**
 * What a card says to a screen reader: what the colour and the position say to
 * a sighted reader - the team, the full interval, and whether it runs past the
 * edge of what is shown - and what its stamp says: that the coordination
 * meeting approved it.
 */
export function accessibleName(
  activity: CoordinationActivity,
  timeZone: string,
  continuesBefore = false,
  continuesAfter = false,
): string {
  const start = Date.parse(activity.planned_start);
  const end = Date.parse(activity.planned_end);
  const parts = [
    activity.title ?? activity.number ?? "פעילות",
    `צוות ${activity.team ?? NO_TEAM_LABEL}`,
    `${fullDateTime(start, timeZone)} עד ${fullDateTime(end, timeZone)}`,
  ];
  if (continuesBefore) parts.push("התחילה לפני הטווח המוצג");
  if (continuesAfter) parts.push("נמשכת אחרי הטווח המוצג");
  if (activity.approval) parts.push(APPROVED_LABEL);
  return parts.join(", ");
}

/** A duration in seconds as Hebrew. Zero is a measured zero, never blank. */
export function formatDuration(seconds: number): string {
  if (seconds <= 0) return "0 דק׳";
  const days = Math.floor(seconds / 86_400);
  const hours = Math.floor((seconds % 86_400) / 3_600);
  const minutes = Math.round((seconds % 3_600) / 60);
  const parts: string[] = [];
  if (days) parts.push(`${days} ${days === 1 ? "יום" : "ימים"}`);
  if (hours) parts.push(`${hours} ש׳`);
  // A day or more is said in days and hours: the minutes no longer matter.
  if (days === 0 && (minutes || parts.length === 0)) parts.push(`${minutes} דק׳`);
  return parts.join(" ");
}

export function formatInstant(value: string | null, timeZone: string): string | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? value : fullDateTime(parsed, timeZone);
}

const plural = (count: number, one: string, two: string, many: string): string =>
  count === 1 ? one : count === 2 ? two : `${count} ${many}`;

/**
 * A length of time in words, for the places there is room for them: "3 שעות",
 * "5 ימים ו-10 שעות". Zero is "0 דקות" - a measured zero, never blank.
 */
export function formatDurationLong(seconds: number): string {
  const total = Math.max(0, Math.round(seconds / 60));
  const days = Math.floor(total / 1_440);
  const hours = Math.floor((total % 1_440) / 60);
  const minutes = total % 60;
  const parts: string[] = [];
  if (days) parts.push(plural(days, "יום אחד", "יומיים", "ימים"));
  // Whole hours and thirty minutes are said as Hebrew says them: "שעה וחצי",
  // "שעתיים וחצי", "3 וחצי שעות".
  // From a day up it is days and hours only, as everywhere else.
  const andAHalf = days === 0 && hours > 0 && minutes === 30;
  if (andAHalf) {
    parts.push(hours === 1 ? "שעה וחצי" : hours === 2 ? "שעתיים וחצי" : `${hours} וחצי שעות`);
  } else if (hours) {
    parts.push(plural(hours, "שעה אחת", "שעתיים", "שעות"));
  }
  if (!andAHalf && days === 0 && (minutes || parts.length === 0)) {
    parts.push(plural(minutes, "דקה אחת", "שתי דקות", "דקות"));
  }
  return parts.length > 2
    ? `${parts.slice(0, -1).join(", ")} ו-${parts[parts.length - 1]}`
    : parts.join(" ו-");
}

/** The biggest whole unit of a gap, in words: "3 ימים", "5 שעות", "12 דקות". */
export function formatGap(milliseconds: number): string {
  const minutes = Math.max(1, Math.round(Math.abs(milliseconds) / 60_000));
  if (minutes >= 2 * 1_440) return plural(Math.floor(minutes / 1_440), "יום", "יומיים", "ימים");
  if (minutes >= 60) return plural(Math.floor(minutes / 60), "שעה", "שעתיים", "שעות");
  return plural(minutes, "דקה", "שתי דקות", "דקות");
}

/** A file's size as a person reads it: "850 B", "1.5 KB", "12 MB". */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const shown =
    value >= 10 || Number.isInteger(value) ? String(Math.round(value)) : value.toFixed(1);
  return `${shown} ${units[unit]}`;
}

/** One source value as a person reads it, or null when the source holds none. */
export function displayValue(field: FieldValue, timeZone: string): string | null {
  if (field.value === null && field.display === null) return null;
  if (field.kind === "datetime") return formatInstant(field.value, timeZone) ?? field.display;
  if (field.kind === "duration") {
    const seconds = field.value === null ? NaN : Number(field.value);
    return Number.isFinite(seconds) ? formatDuration(seconds) : field.display;
  }
  return field.display ?? field.value;
}
