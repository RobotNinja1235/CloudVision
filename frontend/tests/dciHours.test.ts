/**
 * The DCI page asks about hours, and the shared time-range stack grew to answer.
 *
 * Pure functions over an explicit clock and an explicit zone, like the rest of
 * that stack: nothing here reads `Date.now()` or the host's timezone, so every
 * case is a fixed instant and a reader can check it by hand.
 *
 * The cases worth the most are the two clock changes. An hour is an hour whatever
 * the wall clock did around it, and a custom range picked on a clock has to mean
 * the instants that clock names - on the night the hour repeats and on the night
 * it is skipped.
 */

import { describe, expect, it } from "vitest";

import {
  InvalidRangeError,
  resolveCustomDateTimeRange,
  resolvePreset,
  resolveSelection,
} from "@/features/time-range/presets";
import {
  formatZonedDateTime,
  instantOfWallTime,
  parseZonedDateTime,
} from "@/features/time-range/zonedTime";
import {
  DCI_TIME_PRESETS,
  HOUR_PRESETS,
  TIME_PRESETS,
  TIME_PRESET_LABELS,
} from "@/types/timeRange";

const ZONE = "Asia/Jerusalem";
const HOUR = 3_600_000;
const NOW = Date.parse("2026-09-30T12:00:00+03:00");

describe("the hour presets", () => {
  it.each([
    ["last_hour", 1, "שעה אחרונה"],
    ["last_3_hours", 3, "3 שעות אחרונות"],
    ["last_12_hours", 12, "12 שעות אחרונות"],
  ] as const)("%s is the %i hours ending now", (preset, hours, label) => {
    const range = resolvePreset(preset, ZONE, NOW);

    expect(Date.parse(range.to)).toBe(NOW);
    expect(Date.parse(range.to) - Date.parse(range.from)).toBe(hours * HOUR);
    expect(range.preset).toBe(preset);
    expect(range.label).toBe(label);
    expect(range.timezone).toBe(ZONE);
  });

  it("are elapsed hours, not a difference on the wall clock, across the autumn change", () => {
    // 02:30 on 25 October 2026 in Jerusalem, after the clocks went back from
    // 02:00 to 01:00: the wall clock reads 02:30 and 00:30 is only two hours
    // earlier on it, but three hours earlier in elapsed time. An hour is an hour
    // whatever the clock did around it.
    const now = Date.parse("2026-10-25T00:30:00Z");

    const range = resolvePreset("last_3_hours", ZONE, now);

    expect(Date.parse(range.to) - Date.parse(range.from)).toBe(3 * HOUR);
    expect(range.from).toBe("2026-10-24T21:30:00.000Z");
  });

  it("belong to the DCI list, first, and to no other", () => {
    expect(DCI_TIME_PRESETS.slice(0, 3)).toEqual([...HOUR_PRESETS]);
    expect(DCI_TIME_PRESETS.slice(3)).toEqual([...TIME_PRESETS]);
    for (const preset of HOUR_PRESETS) {
      // A dashboard of tickets has no way to show an hour it was filtered by.
      expect(TIME_PRESETS).not.toContain(preset);
      expect(TIME_PRESET_LABELS[preset]).toBeTruthy();
    }
  });

  it("leave every other preset exactly as it was", () => {
    const week = resolvePreset("last_week", ZONE, NOW);

    expect(Date.parse(week.to) - Date.parse(week.from)).toBe(7 * 24 * HOUR);
    expect(resolveSelection("last_week", { start: "", end: "" }, ZONE, NOW).from).toBe(week.from);
  });
});

describe("a custom range picked to the minute", () => {
  const custom = { start: "2026-09-30T13:00", end: "2026-09-30T15:30" };

  it("is the instants the clock names, in the application zone", () => {
    const range = resolveCustomDateTimeRange(custom, ZONE);

    // Israel is UTC+3 in September.
    expect(range.from).toBe("2026-09-30T10:00:00.000Z");
    expect(range.to).toBe("2026-09-30T12:30:00.000Z");
    expect(range.preset).toBe("custom");
    expect(range.label).toBe("2026-09-30 13:00 עד 2026-09-30 15:30");
  });

  it("reads the same words in another zone as another instant", () => {
    const range = resolveCustomDateTimeRange(custom, "America/Los_Angeles");

    // UTC-7 in September.
    expect(range.from).toBe("2026-09-30T20:00:00.000Z");
  });

  it("is not inclusive: until 15:30 is the instant 15:30", () => {
    // A date range is inclusive of its last day because a reader means the day;
    // a reader who types a time means that moment.
    const range = resolveCustomDateTimeRange(custom, ZONE);

    expect(Date.parse(range.to) - Date.parse(range.from)).toBe(2.5 * HOUR);
  });

  it.each([
    ["the same minute twice", { start: "2026-09-30T13:00", end: "2026-09-30T13:00" }],
    ["an end before the start", { start: "2026-09-30T15:00", end: "2026-09-30T13:00" }],
    ["an end the day before", { start: "2026-09-30T13:00", end: "2026-09-29T23:00" }],
  ])("refuses %s, and says so rather than answering an empty range", (_name, value) => {
    expect(() => resolveCustomDateTimeRange(value, ZONE)).toThrow(InvalidRangeError);
  });

  it.each([
    ["a date with no time", "2026-09-30"],
    ["a time with no date", "13:00"],
    ["a made-up day", "2026-02-30T10:00"],
    ["hour 24", "2026-09-30T24:00"],
    ["minute 60", "2026-09-30T10:60"],
    ["a space for the T", "2026-09-30 10:00"],
    ["nothing", ""],
  ])("refuses %s", (_name, value) => {
    expect(() =>
      resolveCustomDateTimeRange({ start: value, end: "2026-10-01T00:00" }, ZONE),
    ).toThrow(InvalidRangeError);
  });

  it("counts the hour that repeats when the clocks go back", () => {
    // 00:30 is still summer time (UTC+3); 03:00 is winter time (UTC+2). The two
    // clock readings are 2.5 hours apart and the elapsed time is 3.5.
    const range = resolveCustomDateTimeRange(
      { start: "2026-10-25T00:30", end: "2026-10-25T03:00" },
      ZONE,
    );

    expect(Date.parse(range.to) - Date.parse(range.from)).toBe(3.5 * HOUR);
  });

  it("lands a time that does not exist on the instant after the gap", () => {
    // 02:30 on 27 March 2026 never happens in Jerusalem: the clocks jump from
    // 02:00 to 03:00. The reader picked a time on a clock; the clock has one
    // answer for it, and it is the first moment that is at least that late.
    expect(
      new Date(instantOfWallTime({ year: 2026, month: 3, day: 27 }, 2, 30, ZONE)).toISOString(),
    ).toBe("2026-03-27T00:30:00.000Z");
  });

  it("is what a selection resolves to when the custom fields hold times", () => {
    const viaSelection = resolveSelection("custom", custom, ZONE, NOW, "datetime-local");

    expect(viaSelection.from).toBe(resolveCustomDateTimeRange(custom, ZONE).from);
  });

  it("is still a day range when the fields hold days", () => {
    const days = resolveSelection("custom", { start: "2026-09-01", end: "2026-09-09" }, ZONE, NOW);

    // The ninth is inclusive: the range ends where the tenth begins.
    expect(days.to).toBe("2026-09-09T21:00:00.000Z");
  });
});

describe("a date and a time as one string", () => {
  it("parses what a datetime-local field holds", () => {
    expect(parseZonedDateTime("2026-09-30T13:05")).toEqual({
      year: 2026,
      month: 9,
      day: 30,
      hour: 13,
      minute: 5,
    });
  });

  it("accepts seconds and ignores them", () => {
    expect(parseZonedDateTime("2026-09-30T13:05:42")?.minute).toBe(5);
    expect(parseZonedDateTime("2026-09-30T13:05:42.250")?.minute).toBe(5);
  });

  it("writes an instant back as the clock reads it in a zone", () => {
    expect(formatZonedDateTime(Date.parse("2026-09-30T10:00:00Z"), ZONE)).toBe("2026-09-30T13:00");
    expect(formatZonedDateTime(Date.parse("2026-09-30T10:00:00Z"), "America/Los_Angeles")).toBe(
      "2026-09-30T03:00",
    );
  });

  it("round-trips through the instant", () => {
    const value = "2026-09-30T13:45";
    const parsed = parseZonedDateTime(value);
    if (!parsed) throw new Error("expected a reading");

    const instant = instantOfWallTime(parsed, parsed.hour, parsed.minute, ZONE);

    expect(formatZonedDateTime(instant, ZONE)).toBe(value);
  });
});
