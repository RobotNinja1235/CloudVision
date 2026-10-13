/**
 * The geometry and the words of an activity's schedule: the ruler of the days it
 * touches, what its status and start say about where it stands, and how long a gap is said to be.
 */

import { describe, expect, it } from "vitest";

import {
  MAX_RULER_DAYS,
  buildRibbon,
  durationDisagrees,
  standing,
} from "@/features/coordination/schedule";
import { formatDurationLong, formatGap } from "@/features/coordination/text";

const ZONE = "Asia/Jerusalem";
// Local midnight in Jerusalem (UTC+3 in summer) is 21:00 UTC the day before.
const at = (day: number, hour: number, minute = 0) => Date.UTC(2026, 8, day, hour - 3, minute, 0);

describe("the ruler of the days an activity touches", () => {
  it("is one day wide for an activity inside a day, placed by the clock", () => {
    const ribbon = buildRibbon(at(6, 6), at(6, 12), at(1, 0), ZONE)!;

    expect(ribbon.sameDay).toBe(true);
    expect(ribbon.days).toHaveLength(1);
    expect(ribbon.days[0]!.label).toBe("6/9");
    expect(ribbon.startPct).toBeCloseTo(25, 5);
    expect(ribbon.widthPct).toBeCloseTo(25, 5);
    expect(ribbon.nowPct).toBeNull();
  });

  it("spans two days when the activity crosses midnight", () => {
    const ribbon = buildRibbon(at(6, 22), at(7, 4), at(1, 0), ZONE)!;

    expect(ribbon.sameDay).toBe(false);
    expect(ribbon.days.map((day) => day.label)).toEqual(["6/9", "7/9"]);
    expect(ribbon.days.map((day) => day.weight)).toEqual([50, 50]);
    expect(ribbon.startPct).toBeCloseTo((22 / 48) * 100, 5);
    expect(ribbon.widthPct).toBeCloseTo((6 / 48) * 100, 5);
  });

  it("an activity ending exactly at midnight does not add the next day", () => {
    const ribbon = buildRibbon(at(6, 20), at(7, 0), at(1, 0), ZONE)!;

    expect(ribbon.days).toHaveLength(1);
    expect(ribbon.sameDay).toBe(true);
  });

  it("marks the clock when it falls inside the ruler", () => {
    const ribbon = buildRibbon(at(6, 22), at(7, 4), at(7, 0), ZONE)!;

    expect(ribbon.nowPct).toBeCloseTo(50, 5);
  });

  it("draws a day that is 25 hours long at its true length", () => {
    // 2026-10-25 is when Israel leaves summer time: that day has 25 hours.
    const start = Date.UTC(2026, 9, 24, 20, 0, 0);
    const end = Date.UTC(2026, 9, 25, 21, 0, 0);
    const ribbon = buildRibbon(start, end, 0, ZONE)!;

    expect(ribbon.days).toHaveLength(2);
    expect(ribbon.days[1]!.weight).toBeGreaterThan(50);
    expect(ribbon.days[0]!.weight + ribbon.days[1]!.weight).toBeCloseTo(100, 5);
  });

  it("is the interval itself when there are too many days for a ruler", () => {
    const ribbon = buildRibbon(at(1, 0), at(1 + MAX_RULER_DAYS + 3, 0), at(5, 0), ZONE)!;

    expect(ribbon.days).toEqual([]);
    expect(ribbon.startPct).toBe(0);
    expect(ribbon.widthPct).toBe(100);
    expect(ribbon.nowPct).not.toBeNull();
  });

  it("has no ruler for an interval with no length", () => {
    expect(buildRibbon(at(6, 8), at(6, 8), 0, ZONE)).toBeNull();
    expect(buildRibbon(at(6, 9), at(6, 8), 0, ZONE)).toBeNull();
  });
});

describe("where an activity stands, said from its status", () => {
  const NEW = -5;
  const AWAITING_APPROVAL = -2;
  const AWAITING_EXECUTION = -3;
  const IMPLEMENT = -1;
  const CLOSED = 3;
  const CANCELED = 4;
  const input = (
    state: number | null,
    start: number | null,
    now: number,
    stateSince: number | null = null,
  ) => ({ state, start, now, timeZone: ZONE, stateSince });

  describe.each([
    ["opened", NEW],
    ["awaiting approval", AWAITING_APPROVAL],
  ])("an activity that is %s", (_name, state) => {
    it("says it has no approval and when it is to start, while the start is ahead", () => {
      expect(standing(input(state, at(10, 12), at(10, 9)))).toEqual({
        kind: "upcoming",
        text: "הפעילות עדיין לא קיבלה אישור ואמורה להתחיל בעוד 3 שעות",
      });
      expect(standing(input(state, at(15, 12), at(10, 12)))?.text).toBe(
        "הפעילות עדיין לא קיבלה אישור ואמורה להתחיל בעוד 5 ימים",
      );
      expect(standing(input(state, at(10, 12), at(10, 11, 40)))?.text).toBe(
        "הפעילות עדיין לא קיבלה אישור ואמורה להתחיל בעוד 20 דקות",
      );
    });

    it("says it has no approval and was to start, once the start has passed", () => {
      expect(standing(input(state, at(10, 12), at(10, 15)))).toEqual({
        kind: "late",
        text: "הפעילות עדיין לא קיבלה אישור והייתה אמורה להתחיל לפני 3 שעות",
      });
      expect(standing(input(state, at(6, 12), at(10, 12)))?.text).toBe(
        "הפעילות עדיין לא קיבלה אישור והייתה אמורה להתחיל לפני 4 ימים",
      );
    });

    it("counts from the start itself: at that moment it is still ahead, a minute on it is behind", () => {
      expect(standing(input(state, at(10, 12), at(10, 12)))?.kind).toBe("upcoming");
      expect(standing(input(state, at(10, 12), at(10, 12, 1)))).toEqual({
        kind: "late",
        text: "הפעילות עדיין לא קיבלה אישור והייתה אמורה להתחיל לפני דקה",
      });
    });

    it("says only that it has no approval when it has no start", () => {
      expect(standing(input(state, null, at(10, 12)))).toEqual({
        kind: "upcoming",
        text: "הפעילות עדיין לא קיבלה אישור",
      });
    });

    it("never says anything about when it was to end", () => {
      expect(standing(input(state, at(1, 12), at(20, 12)))?.text).not.toMatch(/להסתיים/);
    });
  });

  describe("an activity that is awaiting execution", () => {
    it("says it was approved and when it is to start, while the start is ahead", () => {
      expect(standing(input(AWAITING_EXECUTION, at(12, 12), at(10, 12)))).toEqual({
        kind: "upcoming",
        text: "הפעילות אושרה ואמורה להתחיל מחרתיים",
      });
      expect(standing(input(AWAITING_EXECUTION, at(15, 12), at(10, 12)))?.text).toBe(
        "הפעילות אושרה ואמורה להתחיל בעוד 5 ימים",
      );
      expect(standing(input(AWAITING_EXECUTION, at(10, 12), at(10, 9)))?.text).toBe(
        "הפעילות אושרה ואמורה להתחיל בעוד 3 שעות",
      );
    });

    it("says it was to start when its start has passed", () => {
      expect(standing(input(AWAITING_EXECUTION, at(10, 12), at(10, 15)))).toEqual({
        kind: "late",
        text: "הפעילות אושרה והייתה אמורה להתחיל לפני 3 שעות",
      });
    });

    it("does not depend on when it was approved", () => {
      expect(standing(input(AWAITING_EXECUTION, at(12, 12), at(10, 12), at(7, 12)))?.text).toBe(
        "הפעילות אושרה ואמורה להתחיל מחרתיים",
      );
    });

    it("says only that it was approved when it has no start", () => {
      expect(standing(input(AWAITING_EXECUTION, null, at(10, 12)))?.text).toBe("הפעילות אושרה");
    });
  });

  describe("how long ago and how far ahead are said by the calendar, not by counting hours", () => {
    // 10 September 2026 is a Thursday.
    const text = (start: number, now: number) =>
      standing(input(AWAITING_EXECUTION, start, now))?.text;

    it("says two days ago for 34 hours, because midnight was crossed twice", () => {
      expect(text(at(8, 14), at(10, 0, 0) + 12 * 3_600_000)).toBe(
        "הפעילות אושרה והייתה אמורה להתחיל לפני יומיים",
      );
    });

    it("says yesterday for 22 hours, because midnight was crossed once", () => {
      expect(text(at(9, 14), at(10, 12))).toBe("הפעילות אושרה והייתה אמורה להתחיל אתמול");
    });

    it("says hours only while it is still the same date", () => {
      expect(text(at(10, 6), at(10, 9))).toBe("הפעילות אושרה והייתה אמורה להתחיל לפני 3 שעות");
    });

    it("counts a minute past midnight as yesterday", () => {
      expect(text(at(9, 23, 59), at(10, 0, 1))).toBe("הפעילות אושרה והייתה אמורה להתחיל אתמול");
    });

    it("goes on by the calendar: the day before yesterday, then days", () => {
      expect(text(at(8, 23), at(10, 1))).toBe("הפעילות אושרה והייתה אמורה להתחיל לפני יומיים");
      expect(text(at(6, 12), at(10, 12))).toBe("הפעילות אושרה והייתה אמורה להתחיל לפני 4 ימים");
    });

    it("says tomorrow once midnight lies ahead, however few the hours", () => {
      expect(text(at(11, 1), at(10, 23))).toBe("הפעילות אושרה ואמורה להתחיל מחר");
      expect(text(at(12, 8), at(10, 12))).toBe("הפעילות אושרה ואמורה להתחיל מחרתיים");
      expect(text(at(15, 12), at(10, 12))).toBe("הפעילות אושרה ואמורה להתחיל בעוד 5 ימים");
    });

    it("says it the same way for a finished activity", () => {
      expect(standing(input(CLOSED, at(1, 8), at(10, 12), at(9, 14)))?.text).toBe(
        "הפעילות הסתיימה אתמול",
      );
      expect(standing(input(CLOSED, at(1, 8), at(10, 12), at(8, 9)))?.text).toBe(
        "הפעילות הסתיימה לפני יומיים",
      );
      expect(standing(input(CANCELED, at(1, 8), at(10, 12), at(10, 10)))?.text).toBe(
        "הפעילות בוטלה לפני שעתיים",
      );
    });
  });

  describe("an activity that is in execution", () => {
    it("says only that its status is in execution", () => {
      expect(standing(input(IMPLEMENT, at(10, 8), at(10, 9)))).toEqual({
        kind: "running",
        text: "הסטטוס של הפעילות הוא בביצוע",
      });
    });

    it("says the same whatever the dates are: its end passing does not end it", () => {
      expect(standing(input(IMPLEMENT, at(1, 8), at(20, 9)))?.text).toBe(
        "הסטטוס של הפעילות הוא בביצוע",
      );
      expect(standing(input(IMPLEMENT, at(25, 8), at(20, 9)))?.text).toBe(
        "הסטטוס של הפעילות הוא בביצוע",
      );
    });
  });

  describe.each([
    ["closed", CLOSED, "הפעילות הסתיימה"],
    ["cancelled", CANCELED, "הפעילות בוטלה"],
  ])("an activity that is %s", (_name, state, sentence) => {
    it("says how long ago it became so", () => {
      expect(standing(input(state, at(1, 8), at(10, 14), at(10, 12)))).toEqual({
        kind: "done",
        text: `${sentence} לפני שעתיים`,
      });
      expect(standing(input(state, at(1, 8), at(15, 12), at(10, 12)))?.text).toBe(
        `${sentence} לפני 5 ימים`,
      );
    });

    it("says only that it is so when the moment was never seen", () => {
      expect(standing(input(state, at(1, 8), at(10, 14)))).toEqual({
        kind: "done",
        text: sentence,
      });
    });

    it("does not say how long ago it was to end", () => {
      expect(standing(input(state, at(1, 8), at(10, 14), at(2, 12)))?.text).not.toMatch(/אמורה/);
    });
  });

  it("never counts a moment ahead of the clock as a negative time", () => {
    expect(standing(input(CLOSED, at(1, 8), at(10, 12), at(10, 12, 30)))?.text).toBe(
      "הפעילות הסתיימה לפני דקה",
    );
  });

  it("says nothing for a status it does not know, or none", () => {
    expect(standing(input(null, at(10, 12), at(10, 9)))).toBeNull();
    expect(standing(input(0, at(10, 12), at(10, 9)))).toBeNull();
    expect(standing(input(7, at(10, 12), at(10, 9)))).toBeNull();
  });
});

describe("a stated duration against the gap between the dates", () => {
  const start = at(6, 8);
  it("agrees when they match, within a minute", () => {
    expect(durationDisagrees(start, at(6, 14), 6 * 3600)).toBe(false);
    expect(durationDisagrees(start, at(6, 14), 6 * 3600 + 60)).toBe(false);
  });

  it("disagrees when they differ by more", () => {
    expect(durationDisagrees(start, at(6, 14), 3 * 3600)).toBe(true);
  });
});

describe("a length of time, in words", () => {
  it.each([
    [0, "0 דקות"],
    [60, "דקה אחת"],
    [3 * 3600, "3 שעות"],
    [2 * 3600, "שעתיים"],
    [90 * 60, "שעה וחצי"],
    [150 * 60, "שעתיים וחצי"],
    [210 * 60, "3 וחצי שעות"],
    [25.5 * 3600, "יום אחד ו-שעה וחצי"],
    [26 * 3600, "יום אחד ו-שעתיים"],
    [5 * 86_400, "5 ימים"],
  ])("%i seconds is %s", (seconds, words) => {
    expect(formatDurationLong(seconds)).toBe(words);
  });

  it.each([
    [30_000, "דקה"],
    [12 * 60_000, "12 דקות"],
    [5 * 3_600_000, "5 שעות"],
    [3 * 86_400_000, "3 ימים"],
    [-5 * 3_600_000, "5 שעות"],
  ])("a gap of %i ms is %s", (milliseconds, words) => {
    expect(formatGap(milliseconds)).toBe(words);
  });
});
