/**
 * How coordination values are written for a person - kept out of the
 * component files so the components stay components.
 */

import type { CoordinationActivity, FieldValue } from "@/types/coordination";

import { fullDateTime } from "./calendar";
import { NO_TEAM_LABEL } from "./teamPalette";

/**
 * What a card says to a screen reader: what the colour and the position say to
 * a sighted reader - the team, the full interval, and whether it runs past the
 * edge of what is shown.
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
  if (minutes || parts.length === 0) parts.push(`${minutes} דק׳`);
  return parts.join(" ");
}

export function formatInstant(value: string | null, timeZone: string): string | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? value : fullDateTime(parsed, timeZone);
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
