/**
 * What the page says about how current the files are, and for which dates.
 *
 * The words are the only thing the page adds about files: the synchronisation keeps them, and what a
 * reader needs is whether to trust them and which dates they are kept for.
 */

import { describe, expect, it } from "vitest";

import {
  filesWindowMessage,
  isInsideWindow,
  type DisplayedRange,
} from "@/features/coordination/filesWindow";
import type { FilesWindow } from "@/types/coordination";

const ZONE = "Asia/Jerusalem";
// Thursday 8 October 2026, 12:00 in Jerusalem.
const NOW = Date.UTC(2026, 9, 8, 9, 0, 0);

const window = (extra: Partial<FilesWindow> = {}): FilesWindow => ({
  state: "ok",
  start_date: "2026-09-27",
  end_date_exclusive: "2026-11-15",
  timezone: ZONE,
  refreshed_at: "2026-10-08T08:55:00+00:00",
  attempted_at: "2026-10-08T08:55:00+00:00",
  activities: 51,
  files: 7,
  ...extra,
});

const week: DisplayedRange = { startDate: "2026-10-04", endDateExclusive: "2026-10-11" };

describe("which dates are kept up to date", () => {
  it("holds a board that lies wholly inside, to the edge", () => {
    expect(isInsideWindow(window(), week)).toBe(true);
    expect(
      isInsideWindow(window(), { startDate: "2026-09-27", endDateExclusive: "2026-11-15" }),
    ).toBe(true);
  });

  it("does not hold a board that reaches a day past either end", () => {
    expect(
      isInsideWindow(window(), { startDate: "2026-09-26", endDateExclusive: "2026-10-03" }),
    ).toBe(false);
    expect(
      isInsideWindow(window(), { startDate: "2026-11-08", endDateExclusive: "2026-11-16" }),
    ).toBe(false);
  });
});

describe("what is said", () => {
  it("says when the files were last refreshed - the time, when that was today", () => {
    expect(filesWindowMessage(window(), week, ZONE, NOW)).toEqual({
      text: "הקבצים עודכנו ב-11:55",
      problem: false,
    });
  });

  it("adds the date when it was not today", () => {
    const yesterday = window({ refreshed_at: "2026-10-07T20:00:00+00:00" });

    expect(filesWindowMessage(yesterday, week, ZONE, NOW)?.text).toBe(
      "הקבצים עודכנו ב-07.10.2026 23:00",
    );
  });

  it("says which dates are kept up to date, and no time, for a board outside them", () => {
    const later: DisplayedRange = { startDate: "2026-11-15", endDateExclusive: "2026-11-22" };

    expect(filesWindowMessage(window(), later, ZONE, NOW)).toEqual({
      text: "קבצי הפעילויות מתעדכנים רק לפעילויות בין 27.09 ל-14.11",
      problem: false,
    });
  });

  it("says the same for a board that is only partly inside", () => {
    const month: DisplayedRange = { startDate: "2026-10-25", endDateExclusive: "2026-11-22" };

    expect(filesWindowMessage(window(), month, ZONE, NOW)?.text).toMatch(/רק לפעילויות בין/);
  });

  it("names the last date inside the window, not the first one after it", () => {
    const later: DisplayedRange = { startDate: "2026-12-01", endDateExclusive: "2026-12-08" };

    expect(
      filesWindowMessage(window({ end_date_exclusive: "2026-12-01" }), later, ZONE, NOW)?.text,
    ).toMatch(/ל-30\.11$/);
  });

  it("says that the last refresh did not complete and which files are shown", () => {
    expect(
      filesWindowMessage(
        window({ state: "failed", attempted_at: "2026-10-08T08:59:00+00:00" }),
        week,
        ZONE,
        NOW,
      ),
    ).toEqual({
      text: "עדכון הקבצים האחרון נכשל; מוצגים הקבצים מ-11:55",
      problem: true,
    });
  });

  it("says only that it failed when no refresh has ever completed", () => {
    expect(
      filesWindowMessage(window({ state: "failed", refreshed_at: null }), week, ZONE, NOW),
    ).toEqual({ text: "עדכון הקבצים נכשל", problem: true });
  });

  it("promises the next synchronisation when none has completed yet", () => {
    expect(
      filesWindowMessage(window({ state: "never", refreshed_at: null }), week, ZONE, NOW),
    ).toEqual({ text: "הקבצים יתעדכנו בסנכרון הקרוב", problem: false });
  });

  it("says nothing when it is off, when nothing is known, or when there is nothing to say", () => {
    expect(filesWindowMessage(window({ state: "disabled" }), week, ZONE, NOW)).toBeNull();
    expect(filesWindowMessage(undefined, week, ZONE, NOW)).toBeNull();
    expect(filesWindowMessage(window({ refreshed_at: null }), week, ZONE, NOW)).toBeNull();
  });

  it("says what is kept up to date before the page has worked out which dates it shows", () => {
    expect(filesWindowMessage(window(), null, ZONE, NOW)?.text).toBe("הקבצים עודכנו ב-11:55");
  });

  it("never says anything technical, and never asks for a press", () => {
    const all = [
      filesWindowMessage(window(), week, ZONE, NOW),
      filesWindowMessage(window({ state: "failed" }), week, ZONE, NOW),
      filesWindowMessage(window({ state: "never", refreshed_at: null }), week, ZONE, NOW),
    ];

    for (const message of all) {
      expect(message?.text ?? "").not.toMatch(/sys_attachment|http|run|sysparm|ללחוץ|החל/i);
    }
  });
});
