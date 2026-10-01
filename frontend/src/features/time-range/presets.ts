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
  instantOfWallTime,
  parseZonedDate,
  parseZonedDateTime,
  startOfZonedDay,
  zonedDateAt,
} from "./zonedTime";

/** Thrown when a custom range cannot be resolved as the user described it. */
export class InvalidRangeError extends Error {}

/** One day as a duration. Rolling windows are measured in these. */
const DAY_MS = 24 * 60 * 60 * 1000;

/** One hour, for the presets the DCI page adds. */
const HOUR_MS = 60 * 60 * 1000;

/**
 * A window between two instants, with no day alignment.
 *
 * `last_week` and `last_month` are durations ending at the moment the question
 * is asked, not calendar shapes. Snapping them to midnights did two wrong
 * things: it started the window at the top of a day the caller did not ask
 * about, and it ended at *tomorrow's* midnight - hours that have not happened,
 * which no source can hold rows in.
 *
 * A duration is also immune to daylight saving. A local day containing a
 * transition is 23 or 25 hours, which is exactly right for `today`; "the last
 * seven days" is 168 hours whatever the clocks did in the middle of it.
 */
function instants(
  from: number,
  to: number,
  timeZone: string,
  preset: TimePreset,
  label: string,
): ResolvedTimeRange {
  return {
    from: new Date(from).toISOString(),
    to: new Date(to).toISOString(),
    timezone: timeZone,
    preset,
    label,
  };
}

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
    // Rolling, like the week and the month: the hours ending at `now`. An hour
    // is an hour whatever the clocks did, so there is no zone arithmetic here.
    case "last_hour":
      return instants(now - HOUR_MS, now, timeZone, preset, label);

    case "last_3_hours":
      return instants(now - 3 * HOUR_MS, now, timeZone, preset, label);

    case "last_12_hours":
      return instants(now - 12 * HOUR_MS, now, timeZone, preset, label);

    case "today":
      return range(today, tomorrow, timeZone, preset, label);

    case "yesterday":
      return range(addDays(today, -1), today, timeZone, preset, label);

    // Rolling durations ending at `now`, not calendar periods and not
    // day-aligned. Stability between renders is the provider's job - it holds
    // one clock snapshot and refreshes it only when the selection changes -
    // rather than something bought here by rounding the boundary to a
    // midnight the caller did not ask for.
    case "last_week":
      return instants(now - 7 * DAY_MS, now, timeZone, preset, label);

    case "last_month":
      return instants(now - 30 * DAY_MS, now, timeZone, preset, label);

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

/**
 * Resolve a custom range picked to the minute.
 *
 * Unlike the dates above these are not inclusive: "until 15:00" is the instant
 * 15:00, and the half-open bracket makes the observations at 15:00:00 and after
 * belong to the next range. The end has to come after the start - a reader who
 * picked the same minute twice has asked for nothing, which is a mistake to say,
 * not an empty answer to return.
 */
export function resolveCustomDateTimeRange(
  custom: CustomDateRange,
  timeZone: string,
): ResolvedTimeRange {
  const start = parseZonedDateTime(custom.start);
  const end = parseZonedDateTime(custom.end);
  if (!start || !end) {
    throw new InvalidRangeError("both moments must be a valid date and time");
  }
  const from = instantOfWallTime(start, start.hour, start.minute, timeZone);
  const to = instantOfWallTime(end, end.hour, end.minute, timeZone);
  if (to <= from) {
    throw new InvalidRangeError("the end must fall after the start");
  }
  return {
    from: new Date(from).toISOString(),
    to: new Date(to).toISOString(),
    timezone: timeZone,
    preset: "custom",
    label: `${custom.start.replace("T", " ")} עד ${custom.end.replace("T", " ")}`,
  };
}

/** Resolve whatever the selector currently holds. */
export function resolveSelection(
  preset: TimePreset,
  custom: CustomDateRange,
  timeZone: string,
  now: number,
  /** Whether a custom range holds days or days and times. Only DCI holds times. */
  customInput: "date" | "datetime-local" = "date",
): ResolvedTimeRange {
  if (preset !== "custom") return resolvePreset(preset, timeZone, now);
  return customInput === "datetime-local"
    ? resolveCustomDateTimeRange(custom, timeZone)
    : resolveCustomRange(custom, timeZone);
}
