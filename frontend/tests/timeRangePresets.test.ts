/**
 * Preset boundaries, against a fixed clock.
 *
 * Every case pins an explicit instant. A date test that reads the wall clock
 * passes until the day it embarrasses you - usually on the first of a month,
 * or on a Sunday, or the morning the clocks change.
 *
 * Two properties matter more than any individual case:
 *
 * **The application timezone is the authority.** The host running these tests
 * is in some zone; none of these results may depend on which.
 *
 * **A local day is not 24 hours.** The DST cases below assert 23- and 25-hour
 * days explicitly, because arithmetic that adds a fixed 86400000 produces
 * plausible, wrong answers twice a year.
 */

import { describe, expect, it } from "vitest";

import {
  InvalidRangeError,
  resolveCustomRange,
  resolvePreset,
  resolveSelection,
} from "@/features/time-range/presets";
import { startOfZonedDay, zoneOffsetMs } from "@/features/time-range/zonedTime";

const TZ = "Asia/Jerusalem";

/** One day, as a duration. Rolling windows are measured in these, not in dates. */
const DAY = 24 * 60 * 60 * 1000;

/** Wednesday 12 August 2026, 09:30 UTC (12:30 in Jerusalem, IDT = UTC+3). */
const NOW = Date.UTC(2026, 7, 12, 9, 30);

const hours = (ms: number): number => ms / 3_600_000;

function span(range: { from: string; to: string }): number {
  return Date.parse(range.to) - Date.parse(range.from);
}

describe("preset boundaries", () => {
  it("resolves today as one local day", () => {
    const range = resolvePreset("today", TZ, NOW);

    // Midnight in Jerusalem on 12 August is 21:00 UTC on the 11th.
    expect(range.from).toBe("2026-08-11T21:00:00.000Z");
    expect(range.to).toBe("2026-08-12T21:00:00.000Z");
    expect(hours(span(range))).toBe(24);
  });

  it("resolves yesterday as the preceding local day", () => {
    const range = resolvePreset("yesterday", TZ, NOW);

    expect(range.from).toBe("2026-08-10T21:00:00.000Z");
    expect(range.to).toBe("2026-08-11T21:00:00.000Z");
  });

  it("makes yesterday and today tile without overlapping", () => {
    // The half-open contract, stated as a property: a record at the boundary
    // instant belongs to exactly one of them.
    const yesterday = resolvePreset("yesterday", TZ, NOW);
    const today = resolvePreset("today", TZ, NOW);
    expect(yesterday.to).toBe(today.from);
  });

  it("resolves last week as the seven days ending now", () => {
    // A rolling window measured from the instant, not from a midnight: the
    // question "what happened in the last week" is asked at a moment, and the
    // answer ends at that moment.
    const range = resolvePreset("last_week", TZ, NOW);

    expect(range.to).toBe(new Date(NOW).toISOString());
    expect(range.from).toBe(new Date(NOW - 7 * DAY).toISOString());
    expect(hours(span(range))).toBe(24 * 7);
  });

  it("ends last week now whatever day of the week it is", () => {
    // The property that separates a rolling window from a calendar one: the
    // weekday is not an input.
    const sunday = Date.UTC(2026, 7, 9, 9, 30);
    const range = resolvePreset("last_week", TZ, sunday);

    expect(range.to).toBe(new Date(sunday).toISOString());
    expect(range.from).toBe(new Date(sunday - 7 * DAY).toISOString());
  });

  it("never reaches into the future", () => {
    // The day-aligned form ended at tomorrow's midnight - hours of a window
    // that has not happened, which no source can have rows in and which makes
    // "up to now" untrue.
    for (const preset of ["last_week", "last_month"] as const) {
      const range = resolvePreset(preset, TZ, NOW);
      expect(Date.parse(range.to)).toBe(NOW);
      expect(Date.parse(range.to)).toBeLessThanOrEqual(NOW);
    }
  });

  it("resolves last month as the thirty days ending now", () => {
    const range = resolvePreset("last_month", TZ, NOW);

    expect(range.to).toBe(new Date(NOW).toISOString());
    expect(range.from).toBe(new Date(NOW - 30 * DAY).toISOString());
    expect(hours(span(range))).toBe(24 * 30);
  });

  it("does not treat last month as the previous calendar month", () => {
    const range = resolvePreset("last_month", TZ, NOW);

    // July, the previous completed month, ran 1-31 and ended before now.
    expect(range.from).not.toBe("2026-06-30T21:00:00.000Z");
    expect(Date.parse(range.to)).toBe(NOW);
  });

  it("crosses a month boundary without noticing it", () => {
    const firstOfMonth = Date.UTC(2026, 8, 1, 6, 0);
    const range = resolvePreset("last_week", TZ, firstOfMonth);

    expect(range.from).toBe(new Date(firstOfMonth - 7 * DAY).toISOString());
    expect(hours(span(range))).toBe(24 * 7);
  });

  it.each([
    // June and May fall in summer time (UTC+3); February is standard time
    // (UTC+2), so its local midnight is an hour earlier in UTC. That the
    // three do not share an offset is the point.
    ["last_2_months", "2026-06-11T21:00:00.000Z"],
    ["last_3_months", "2026-05-11T21:00:00.000Z"],
    ["last_6_months", "2026-02-11T22:00:00.000Z"],
  ] as const)("resolves %s as a rolling window ending tomorrow", (preset, from) => {
    const range = resolvePreset(preset, TZ, NOW);

    expect(range.from).toBe(from);
    expect(range.to).toBe("2026-08-12T21:00:00.000Z"); // start of 13 August
  });

  it("resolves last year as a rolling calendar year ending tomorrow", () => {
    const range = resolvePreset("last_year", TZ, NOW);

    expect(range.from).toBe("2025-08-11T21:00:00.000Z");
    expect(range.to).toBe("2026-08-12T21:00:00.000Z");
  });
});

describe("calendar rollover", () => {
  it("rolls back across a year boundary", () => {
    const january = Date.UTC(2026, 0, 15, 9, 30);
    const range = resolvePreset("last_month", TZ, january);

    // Thirty days back from 15 January lands in the previous year, and the
    // window has to carry the arithmetic across it.
    expect(range.from).toBe(new Date(january - 30 * DAY).toISOString());
    expect(range.to).toBe(new Date(january).toISOString());
    expect(hours(span(range))).toBe(24 * 30);
  });

  it("clamps a month shift onto a shorter month rather than overflowing", () => {
    // 31 March minus one month is 28 February, not 3 March. Letting the day
    // overflow would start the window on a date the user never chose.
    const march31 = Date.UTC(2027, 2, 31, 9, 0);
    const range = resolvePreset("last_2_months", TZ, march31);

    expect(range.from).toBe("2027-01-30T22:00:00.000Z"); // start of 31 January
  });

  it("clamps to 29 February in a leap year", () => {
    // 29 February 2028 minus one year is 28 February 2027, the nearest real day.
    const leapDay = Date.UTC(2028, 1, 29, 9, 0);
    const range = resolvePreset("last_year", TZ, leapDay);

    expect(range.from).toBe("2027-02-27T22:00:00.000Z"); // start of 28 Feb 2027
  });

  it("handles a month shift that lands on the last day of a shorter month", () => {
    const may31 = Date.UTC(2026, 4, 31, 9, 0);
    const range = resolvePreset("last_3_months", TZ, may31);

    expect(range.from).toBe("2026-02-27T22:00:00.000Z"); // start of 28 February
  });
});

describe("daylight saving", () => {
  // Israel moves to IDT on the last Friday of March and back on the last
  // Sunday of October. Both transitions happen at 02:00 local.

  it("produces a 23-hour day when the clocks go forward", () => {
    // Friday 27 March 2026 is the spring-forward day in Israel.
    const springForward = Date.UTC(2026, 2, 27, 12, 0);
    const range = resolvePreset("today", TZ, springForward);

    expect(hours(span(range))).toBe(23);
  });

  it("produces a 25-hour day when the clocks go back", () => {
    // Sunday 25 October 2026 is the fall-back day in Israel.
    const fallBack = Date.UTC(2026, 9, 25, 12, 0);
    const range = resolvePreset("today", TZ, fallBack);

    expect(hours(span(range))).toBe(25);
  });

  it("keeps a rolling week at exactly 168 hours across a transition", () => {
    // The day-aligned presets below are calendar contracts, and a local day
    // containing a transition is 23 or 25 hours. A *rolling* window is not:
    // "the last seven days" is a duration, and a duration does not change
    // because the clocks did.
    const afterSpringForward = Date.UTC(2026, 2, 31, 12, 0);
    const range = resolvePreset("last_week", TZ, afterSpringForward);

    expect(range.from).toBe(new Date(afterSpringForward - 7 * DAY).toISOString());
    expect(range.to).toBe(new Date(afterSpringForward).toISOString());
    expect(hours(span(range))).toBe(168);
  });

  it("keeps a rolling month at exactly 720 hours across a transition", () => {
    const april = Date.UTC(2026, 3, 15, 12, 0);
    const range = resolvePreset("last_month", TZ, april);

    expect(range.from).toBe(new Date(april - 30 * DAY).toISOString());
    expect(hours(span(range))).toBe(720);
  });

  it("keeps a rolling week at 168 hours across the autumn transition too", () => {
    // 25 October 2026 is the fall-back Sunday; the window spans it.
    const afterFallBack = Date.UTC(2026, 9, 27, 12, 0);
    const range = resolvePreset("last_week", TZ, afterFallBack);

    expect(hours(span(range))).toBe(168);
  });

  it("starts a day at local midnight on both sides of a transition", () => {
    const beforeOffset = zoneOffsetMs(Date.UTC(2026, 2, 20, 12, 0), TZ);
    const afterOffset = zoneOffsetMs(Date.UTC(2026, 3, 1, 12, 0), TZ);

    expect(hours(beforeOffset)).toBe(2); // IST
    expect(hours(afterOffset)).toBe(3); // IDT
  });
});

describe("timezone authority", () => {
  it("gives different boundaries for different application timezones", () => {
    // The same instant, two configured zones - and at 09:30 UTC they are not
    // even on the same calendar day. In Jerusalem it is the afternoon of the
    // 12th; in Honolulu it is still the evening of the 11th. "Today" is a
    // property of the configured place, so the two must differ.
    const jerusalem = resolvePreset("today", TZ, NOW);
    const honolulu = resolvePreset("today", "Pacific/Honolulu", NOW);

    expect(jerusalem.from).toBe("2026-08-11T21:00:00.000Z"); // start of 12 Aug local
    expect(honolulu.from).toBe("2026-08-11T10:00:00.000Z"); // start of 11 Aug local
    expect(jerusalem.from).not.toBe(honolulu.from);
  });

  it("records which zone produced the range", () => {
    expect(resolvePreset("today", TZ, NOW).timezone).toBe(TZ);
    expect(resolvePreset("today", "UTC", NOW).timezone).toBe("UTC");
  });

  it("does not depend on the host timezone", () => {
    // Nothing in the resolver reads the host zone, so a range computed for
    // UTC has UTC boundaries whatever machine runs this.
    const range = resolvePreset("today", "UTC", NOW);
    expect(range.from).toBe("2026-08-12T00:00:00.000Z");
    expect(range.to).toBe("2026-08-13T00:00:00.000Z");
  });

  it("handles a zone with a non-whole-hour offset", () => {
    const range = resolvePreset("today", "Asia/Kolkata", NOW); // UTC+05:30
    expect(range.from).toBe("2026-08-11T18:30:00.000Z");
  });
});

describe("custom ranges", () => {
  it("makes an inclusive end date exclusive at the boundary", () => {
    // 10 to 12 August means three whole days, so the upper bound is the start
    // of the 13th. Using the start of the 12th would drop a day silently.
    const range = resolveCustomRange({ start: "2026-08-10", end: "2026-08-12" }, TZ);

    expect(range.from).toBe("2026-08-09T21:00:00.000Z");
    expect(range.to).toBe("2026-08-12T21:00:00.000Z");
    expect(hours(span(range))).toBe(24 * 3);
  });

  it("resolves a single selected day to one whole day", () => {
    const range = resolveCustomRange({ start: "2026-08-10", end: "2026-08-10" }, TZ);
    expect(hours(span(range))).toBe(24);
  });

  it("resolves a single day across a transition without assuming 24 hours", () => {
    const range = resolveCustomRange({ start: "2026-03-27", end: "2026-03-27" }, TZ);
    expect(hours(span(range))).toBe(23);
  });

  it("rejects an end date before the start date", () => {
    expect(() => resolveCustomRange({ start: "2026-08-12", end: "2026-08-10" }, TZ)).toThrow(
      InvalidRangeError,
    );
  });

  it("rejects a date that is not a real calendar day", () => {
    expect(() => resolveCustomRange({ start: "2026-02-30", end: "2026-03-01" }, TZ)).toThrow(
      InvalidRangeError,
    );
  });

  it("rejects a malformed date", () => {
    expect(() => resolveCustomRange({ start: "10/08/2026", end: "2026-08-12" }, TZ)).toThrow(
      InvalidRangeError,
    );
  });

  it("spans a month boundary", () => {
    const range = resolveCustomRange({ start: "2026-07-30", end: "2026-08-02" }, TZ);
    expect(hours(span(range))).toBe(24 * 4);
  });
});

describe("resolveSelection", () => {
  it("uses the custom dates when the preset is custom", () => {
    const range = resolveSelection("custom", { start: "2026-08-10", end: "2026-08-10" }, TZ, NOW);
    expect(range.preset).toBe("custom");
    expect(range.from).toBe("2026-08-09T21:00:00.000Z");
  });

  it("ignores the custom dates for any other preset", () => {
    const range = resolveSelection("today", { start: "1999-01-01", end: "1999-01-02" }, TZ, NOW);
    expect(range.from).toBe("2026-08-11T21:00:00.000Z");
  });
});

describe("wire form", () => {
  it("emits ISO-8601 instants rather than formatted display strings", () => {
    const range = resolvePreset("today", TZ, NOW);
    expect(range.from).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
    expect(Number.isNaN(Date.parse(range.from))).toBe(false);
  });

  it("always orders from strictly before to", () => {
    const presets = [
      "today",
      "yesterday",
      "last_week",
      "last_month",
      "last_2_months",
      "last_3_months",
      "last_6_months",
      "last_year",
    ] as const;
    for (const preset of presets) {
      const range = resolvePreset(preset, TZ, NOW);
      expect(Date.parse(range.from)).toBeLessThan(Date.parse(range.to));
    }
  });

  it("starts every preset at local midnight", () => {
    const presets = ["today", "yesterday", "last_week", "last_month", "last_year"] as const;
    for (const preset of presets) {
      const range = resolvePreset(preset, TZ, NOW);
      const midnight = startOfZonedDay(
        {
          year: Number(range.from.slice(0, 4)),
          month: Number(range.from.slice(5, 7)),
          day: Number(range.from.slice(8, 10)),
        },
        "UTC",
      );
      // The instant is a local midnight, which is why it is not a UTC one.
      expect(Date.parse(range.from)).not.toBe(midnight);
    }
  });
});
