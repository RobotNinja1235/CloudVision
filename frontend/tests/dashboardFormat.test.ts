import { describe, expect, it } from "vitest";

import { niceAxis } from "@/features/dashboards/axis";
import {
  formatBarDuration,
  formatDate,
  formatChipDuration,
  formatQuantity,
  formatShare,
  formatShortStamp,
  formatStamp,
  formatTableDuration,
  inUnit,
  pickUnit,
} from "@/features/dashboards/format";

const MIN = 60;
const HOUR = 3600;
const DAY = 86400;

describe("the unit a chart draws all its bars in", () => {
  it.each([
    [0, "minutes"],
    [110 * MIN, "minutes"],
    [3 * HOUR - 1, "minutes"],
    [3 * HOUR, "hours"],
    [42 * HOUR, "hours"],
    [3 * DAY - 1, "hours"],
    [3 * DAY, "days"],
    [30 * DAY, "days"],
  ] as const)("is chosen from the longest bar: %d seconds is %s", (seconds, unit) => {
    expect(pickUnit(seconds)).toBe(unit);
  });

  it("converts to it", () => {
    expect(inUnit(110 * MIN, "minutes")).toBe(110);
    expect(inUnit(42 * HOUR, "hours")).toBe(42);
    expect(inUnit(36 * HOUR, "days")).toBe(1.5);
  });
});

describe("a bar's value", () => {
  it.each([
    [110 * MIN, "minutes", "דק' 110"],
    [42 * HOUR, "hours", "שעות 42"],
    [3.5 * HOUR, "hours", "שעות 3.5"],
    [36 * HOUR, "days", "ימים 1.5"],
  ] as const)("%d seconds in %s reads %s", (seconds, unit, text) => {
    expect(formatBarDuration(seconds, unit)).toBe(text);
  });

  it("is short on the duration charts, with the Hebrew geresh as the Activities charts write it", () => {
    // The unit first, then the number: the label reads the Hebrew way inside a left-to-right plot.
    expect(formatBarDuration(12.4 * HOUR, "hours", true)).toBe("ש׳ 12.4");
    expect(formatBarDuration(8 * MIN, "minutes", true)).toBe("דק׳ 8");
    expect(formatBarDuration(12 * DAY, "days", true)).toBe("ימ׳ 12");
  });

  it("is hours in a Problems table until hours stop being a number anyone can picture", () => {
    expect(formatChipDuration(52.6 * HOUR)).toBe("52.6 ש'");
    expect(formatChipDuration(2 * HOUR)).toBe("2 ש'");
    expect(formatChipDuration(3 * DAY - 1)).toBe("72 ש'");
    expect(formatChipDuration(26.2 * DAY)).toBe("26.2 ימ'");
  });
});

// Written as the Activities tables write them: days and hours, minutes where it is under a day.
describe("a duration in a table", () => {
  it.each([
    [0, "0 דק׳"],
    [20, "0 דק׳"],
    [58 * MIN, "58 דק׳"],
    [1 * HOUR, "1 ש׳"],
    [4 * HOUR + 32 * MIN, "4 ש׳ 32 דק׳"],
    [1 * DAY, "1 יום"],
    [2 * DAY + 3 * HOUR, "2 ימים 3 ש׳"],
    [5 * DAY + 5 * HOUR + 40 * MIN, "5 ימים 5 ש׳"],
  ])("%d seconds reads %s", (seconds, text) => {
    expect(formatTableDuration(seconds)).toBe(text);
  });
});

describe("a share", () => {
  it("is a whole percent on the Tickets and Requests rails", () => {
    expect(formatShare(0.2666)).toBe("27%");
    expect(formatShare(0)).toBe("0%");
  });

  it("is to one decimal on the Problems rail", () => {
    expect(formatShare(0.67, 1)).toBe("67.0%");
    expect(formatShare(1 / 3, 1)).toBe("33.3%");
  });

  it("is a dash when there is nothing it is a share of", () => {
    expect(formatShare(null)).toBe("—");
  });
});

describe("a date", () => {
  it("is written in the application's timezone, not the browser's", () => {
    // 21:30 UTC on 4 October is 00:30 on the 5th in Jerusalem.
    expect(formatStamp("2026-10-04T21:30:00Z", "Asia/Jerusalem")).toBe("05/10/2026 00:30");
    expect(formatStamp("2026-10-04T21:30:00Z", "UTC")).toBe("04/10/2026 21:30");
  });

  it("can be written without the year, for the tight tables", () => {
    // 21:30 UTC on 4 October is 00:30 on the 5th in Jerusalem.
    expect(formatShortStamp("2026-10-04T21:30:00Z", "Asia/Jerusalem")).toBe("05/10 00:30");
    expect(formatShortStamp("2026-10-04T21:30:00Z", "UTC")).toBe("04/10 21:30");
    expect(formatShortStamp(null, "UTC")).toBe("—");
    expect(formatShortStamp("not a date", "UTC")).toBe("—");
  });

  it("is a dash when there is none, or when it is not one", () => {
    expect(formatStamp(null, "UTC")).toBe("—");
    expect(formatStamp("not a date", "UTC")).toBe("—");
    expect(formatDate(null, "UTC")).toBe("—");
  });

  it("is never moved by a timezone when it is a plain day", () => {
    expect(formatDate("2026-06-12", "Pacific/Kiritimati")).toBe("12/06/2026");
    expect(formatDate("2026-06-12", "Pacific/Pago_Pago")).toBe("12/06/2026");
  });

  it("is a day, without the time, when it is an instant", () => {
    expect(formatDate("2026-10-04T10:13:39Z", "Asia/Jerusalem")).toBe("04/10/2026");
  });
});

describe("a quantity", () => {
  it("carries its unit", () => {
    expect(formatQuantity(10, "TB")).toBe("10 TB");
    expect(formatQuantity(1280, "GB")).toBe("1,280 GB");
    expect(formatQuantity(8, "vCPU")).toBe("8 vCPU");
    expect(formatQuantity(1.5, "TB")).toBe("1.5 TB");
  });
});

describe("a chart's axis", () => {
  it.each([
    [110, 120, [0, 30, 60, 90, 120]],
    [42, 48, [0, 12, 24, 36, 48]],
    [185, 200, [0, 50, 100, 150, 200]],
    [480, 600, [0, 150, 300, 450, 600]],
    [47, 60, [0, 15, 30, 45, 60]],
  ])("for %d ends on %d in round steps", (longest, max, ticks) => {
    expect(niceAxis(longest)).toEqual({ max, ticks });
  });

  it("always reaches past the longest bar, so its label has room", () => {
    for (const value of [0.4, 1, 2.5, 7, 13, 99, 100, 101, 1280, 98_765]) {
      const axis = niceAxis(value);
      expect(axis.max, String(value)).toBeGreaterThan(value);
      expect(axis.ticks[0]).toBe(0);
      expect(axis.ticks.at(-1)).toBe(axis.max);
      // Evenly spaced, and a handful of them.
      const steps = axis.ticks.slice(1).map((tick, index) => tick - (axis.ticks[index] as number));
      expect(new Set(steps.map((step) => step.toFixed(6))).size).toBe(1);
      expect(axis.ticks.length).toBeLessThanOrEqual(7);
    }
  });

  it("has an axis even when there is nothing to draw", () => {
    expect(niceAxis(0)).toEqual({ max: 1, ticks: [0, 1] });
  });
});

describe("an instant is written in Israel's zone across both clock changes", () => {
  // The expected texts are what Python's zoneinfo (the zone database the backend and the report use)
  // makes of the same instants: the screen of this application and the instance's own screen read
  // one hour. The hour that repeats when summer time ends is written the same for both of its
  // instants, and the hour that does not exist when it starts is never written.
  it.each([
    ["2026-10-24T22:30:00Z", "25/10/2026 01:30"],
    ["2026-10-24T22:59:59Z", "25/10/2026 01:59"],
    ["2026-10-24T23:00:00Z", "25/10/2026 01:00"],
    ["2026-10-24T23:30:00Z", "25/10/2026 01:30"],
    ["2027-03-25T23:59:59Z", "26/03/2027 01:59"],
    ["2027-03-26T00:00:00Z", "26/03/2027 03:00"],
    ["2026-09-19T16:48:39Z", "19/09/2026 19:48"],
    ["2026-11-02T11:34:27Z", "02/11/2026 13:34"],
  ])("%s is written %s", (instant, written) => {
    expect(formatStamp(instant, "Asia/Jerusalem")).toBe(written);
  });

  it("writes the short form of an instant on the day the clocks go forward without 02:xx", () => {
    expect(formatShortStamp("2027-03-25T23:59:59Z", "Asia/Jerusalem")).toBe("26/03 01:59");
    expect(formatShortStamp("2027-03-26T00:00:00Z", "Asia/Jerusalem")).toBe("26/03 03:00");
  });

  it("does not depend on the zone of the machine that runs it", () => {
    // The same instant in two zones differs by their offset, and nothing else decides it.
    expect(formatStamp("2026-11-02T11:34:27Z", "UTC")).toBe("02/11/2026 11:34");
    expect(formatStamp("2026-11-02T11:34:27Z", "Asia/Jerusalem")).toBe("02/11/2026 13:34");
  });
});
