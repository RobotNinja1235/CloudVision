/**
 * Turning a preset into two instants.
 *
 * Pure functions over an explicit clock and an explicit timezone. Nothing here
 * reads `Date.now()` or the host zone, which is what lets every case be tested
 * against a fixed instant and makes the results reproducible in review.
 *
 * The semantics are stated once, here, and reused by every future dashboard.
 * A page that redefines "last week" locally is the failure this module exists
 * to prevent: two pages would disagree about the same words, and both would
 * look right.
 *
 * All ranges are half-open - `from <= t < to` - so adjacent windows tile
 * without overlapping and a record on a boundary is counted exactly once.
 */

import type { CustomDateRange, ResolvedTimeRange, TimePreset } from "@/types/timeRange";
import { TIME_PRESET_LABELS } from "@/types/timeRange";

import type { ZonedDate } from "./zonedTime";
import {
  addDays,
  addMonths,
  addYears,
  parseZonedDate,
  startOfZonedDay,
  zonedDateAt,
} from "./zonedTime";

/** Thrown when a custom range cannot be resolved as the user described it. */
export class InvalidRangeError extends Error {}

function range(
  fromDate: ZonedDate,
  toDate: ZonedDate,
  timeZone: string,
  preset: TimePreset,
  label: string,
): ResolvedTimeRange {
  return {
    from: new Date(startOfZonedDay(fromDate, timeZone)).toISOString(),
    to: new Date(startOfZonedDay(toDate, timeZone)).toISOString(),
    timezone: timeZone,
    preset,
    label,
  };
}

/**
 * Resolve a preset against a clock and a timezone.
 *
 * `custom` is not resolvable here - it needs the dates the user picked, so it
 * goes through :func:`resolveCustomRange` instead.
 */
export function resolvePreset(
  preset: Exclude<TimePreset, "custom">,
  timeZone: string,
  now: number,
): ResolvedTimeRange {
  const today = zonedDateAt(now, timeZone);
  const tomorrow = addDays(today, 1);
  const label = TIME_PRESET_LABELS[preset];

  switch (preset) {
    case "today":
      return range(today, tomorrow, timeZone, preset, label);

    case "yesterday":
      return range(addDays(today, -1), today, timeZone, preset, label);

    // Rolling windows ending today, like the longer ones below - not the
    // previous completed calendar week or month, which is what these two used
    // to mean. Seven and thirty days *including* today, so the count matches
    // the label: `addDays(today, -6)` through the start of tomorrow is seven
    // days, and a reader asking for the last week is asking about a week that
    // has today in it.
    //
    // Day-aligned, not `now - 7 * 24h`. Every window in this module is
    // half-open between two local midnights, which is what lets adjacent
    // windows tile and what keeps a resolved range stable between renders -
    // the provider recomputes `Date.now()` on every one, and a boundary
    // carrying the current millisecond would change the query key of every
    // dashboard request each time the page re-rendered.
    case "last_week":
      return range(addDays(today, -6), tomorrow, timeZone, preset, label);

    case "last_month":
      return range(addDays(today, -29), tomorrow, timeZone, preset, label);

    case "last_2_months":
    case "last_3_months":
    case "last_6_months": {
      // Rolling windows, unlike `last_month`: they run up to and including
      // today, because a question about "the last three months" is asking
      // about the period that ends now.
      const months = { last_2_months: 2, last_3_months: 3, last_6_months: 6 }[preset];
      return range(addMonths(today, -months), tomorrow, timeZone, preset, label);
    }

    case "last_year":
      return range(addYears(today, -1), tomorrow, timeZone, preset, label);
  }
}

/**
 * Resolve inclusive user-picked dates into a half-open range.
 *
 * The asymmetry is the point. Someone selecting 10 August to 12 August means
 * all three days, so the upper bound becomes the start of 13 August. Sending
 * the start of the 12th instead would silently drop a day - the most common
 * off-by-one in dashboards, and invisible unless someone counts.
 */
export function resolveCustomRange(custom: CustomDateRange, timeZone: string): ResolvedTimeRange {
  const start = parseZonedDate(custom.start);
  const end = parseZonedDate(custom.end);
  if (!start || !end) {
    throw new InvalidRangeError("both dates must be valid calendar dates");
  }
  const startInstant = startOfZonedDay(start, timeZone);
  const endInstant = startOfZonedDay(end, timeZone);
  if (endInstant < startInstant) {
    throw new InvalidRangeError("the end date cannot fall before the start date");
  }
  return range(start, addDays(end, 1), timeZone, "custom", `${custom.start} עד ${custom.end}`);
}

/** Resolve whatever the selector currently holds. */
export function resolveSelection(
  preset: TimePreset,
  custom: CustomDateRange,
  timeZone: string,
  now: number,
): ResolvedTimeRange {
  return preset === "custom"
    ? resolveCustomRange(custom, timeZone)
    : resolvePreset(preset, timeZone, now);
}
