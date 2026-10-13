import { describe, expect, it } from "vitest";

import {
  GROUP_LAST_SEVEN_DAYS,
  GROUP_OLDER,
  GROUP_TODAY,
  GROUP_YESTERDAY,
  groupNameFor,
  groupSessions,
  messageTimeLabel,
  sessionTimeLabel,
} from "@/features/ai/grouping";
import type { SessionSummary } from "@/types/sessions";

/**
 * The day boundaries, tested where they actually break.
 *
 * The rule is calendar days in the reader's own timezone, not elapsed hours,
 * and the difference only shows within minutes of midnight - which is exactly
 * where a component test running at an arbitrary time would never look.
 */

/** A local timestamp, so the test means the same thing wherever it runs. */
function local(year: number, month: number, day: number, hour: number, minute = 0): string {
  return new Date(year, month - 1, day, hour, minute).toISOString();
}

const NOON = new Date(2026, 8, 8, 12, 0);

function session(id: number, at: string): SessionSummary {
  return {
    id,
    title: `שיחה ${id}`,
    created_at: at,
    updated_at: at,
    last_message_at: at,
    message_count: 2,
  };
}

describe("grouping history by day", () => {
  it("files this morning under היום", () => {
    expect(groupNameFor(local(2026, 9, 8, 9), NOON)).toBe(GROUP_TODAY);
  });

  it("files yesterday under אתמול", () => {
    expect(groupNameFor(local(2026, 9, 7, 9), NOON)).toBe(GROUP_YESTERDAY);
  });

  it("files two to seven days back under 7 הימים האחרונים", () => {
    expect(groupNameFor(local(2026, 9, 6, 9), NOON)).toBe(GROUP_LAST_SEVEN_DAYS);
    expect(groupNameFor(local(2026, 9, 1, 9), NOON)).toBe(GROUP_LAST_SEVEN_DAYS);
  });

  it("files the eighth day back under מוקדם יותר", () => {
    expect(groupNameFor(local(2026, 8, 31, 9), NOON)).toBe(GROUP_OLDER);
  });

  describe("the midnight boundary", () => {
    it("moves a conversation to אתמול twenty minutes after it happened", () => {
      /*
       * 23:50 read at 00:10. Twenty minutes of elapsed time, and a different
       * calendar day - which is what the heading means. A rolling
       * twenty-four-hour window would say `היום` and be wrong in the only way
       * a reader would notice.
       */
      const justBeforeMidnight = local(2026, 9, 7, 23, 50);
      const justAfterMidnight = new Date(2026, 8, 8, 0, 10);

      expect(groupNameFor(justBeforeMidnight, justAfterMidnight)).toBe(GROUP_YESTERDAY);
    });

    it("keeps a conversation from one minute past midnight under היום", () => {
      const justAfterMidnight = local(2026, 9, 8, 0, 1);
      const later = new Date(2026, 8, 8, 23, 59);

      expect(groupNameFor(justAfterMidnight, later)).toBe(GROUP_TODAY);
    });

    it("counts the seventh day back as within the week and the eighth as not", () => {
      expect(groupNameFor(local(2026, 9, 1, 23, 59), NOON)).toBe(GROUP_LAST_SEVEN_DAYS);
      expect(groupNameFor(local(2026, 8, 31, 23, 59), NOON)).toBe(GROUP_OLDER);
    });
  });

  describe("robustness", () => {
    it("groups a future timestamp under היום rather than inventing a heading", () => {
      // Clock skew between browser and server is real, and a few seconds of it
      // is not a conversation from tomorrow.
      expect(groupNameFor(local(2026, 9, 8, 23), new Date(2026, 8, 8, 22, 59))).toBe(GROUP_TODAY);
    });

    it("keeps an unreadable timestamp in the list instead of dropping it", () => {
      expect(groupNameFor("not a date", NOON)).toBe(GROUP_OLDER);
    });
  });

  describe("assembling the groups", () => {
    it("returns them in reading order", () => {
      const groups = groupSessions(
        [
          session(1, local(2026, 8, 20, 9)),
          session(2, local(2026, 9, 8, 9)),
          session(3, local(2026, 9, 5, 9)),
          session(4, local(2026, 9, 7, 9)),
        ],
        NOON,
      );

      expect(groups.map((group) => group.name)).toEqual([
        GROUP_TODAY,
        GROUP_YESTERDAY,
        GROUP_LAST_SEVEN_DAYS,
        GROUP_OLDER,
      ]);
    });

    it("omits a group with nothing in it", () => {
      const groups = groupSessions([session(1, local(2026, 9, 8, 9))], NOON);

      expect(groups.map((group) => group.name)).toEqual([GROUP_TODAY]);
    });

    it("preserves the order the server sent within a group", () => {
      const groups = groupSessions(
        [
          session(10, local(2026, 9, 8, 14)),
          session(11, local(2026, 9, 8, 9)),
          session(12, local(2026, 9, 8, 11)),
        ],
        NOON,
      );

      expect(groups[0]?.sessions.map((item) => item.id)).toEqual([10, 11, 12]);
    });

    it("falls back to another timestamp when a conversation has no activity", () => {
      const created = local(2026, 9, 7, 9);
      const groups = groupSessions([{ ...session(1, created), last_message_at: null }], NOON);

      expect(groups[0]?.name).toBe(GROUP_YESTERDAY);
    });
  });

  describe("the time beside a row", () => {
    it("shows a clock for today", () => {
      expect(sessionTimeLabel(local(2026, 9, 8, 14, 28), NOON)).toMatch(/\d{2}:\d{2}/);
    });

    it("shows a date for anything older, because a clock alone says nothing", () => {
      const label = sessionTimeLabel(local(2026, 9, 1, 14, 28), NOON);

      expect(label).not.toMatch(/^\d{2}:\d{2}$/);
      expect(label.length).toBeGreaterThan(0);
    });

    it("renders nothing for an unreadable timestamp", () => {
      expect(sessionTimeLabel("not a date", NOON)).toBe("");
    });
  });

  describe("the time under a message", () => {
    it("says היום and the clock for something written today", () => {
      expect(messageTimeLabel(local(2026, 9, 8, 10, 24), NOON)).toMatch(/^היום, 10:24$/);
    });

    it("says אתמול and the clock for something written yesterday", () => {
      expect(messageTimeLabel(local(2026, 9, 7, 16, 32), NOON)).toMatch(/^אתמול, 16:32$/);
    });

    it("gives the whole date, and the clock, for anything older", () => {
      expect(messageTimeLabel(local(2026, 8, 12, 9, 21), NOON)).toMatch(/^12\.08\.2026, 09:21$/);
    });

    it("reads the day in the reader's calendar, not by elapsed hours", () => {
      // 23:50 last night, read at 00:10: twenty minutes, and already "yesterday".
      const justAfterMidnight = new Date(2026, 8, 8, 0, 10);
      expect(messageTimeLabel(local(2026, 9, 7, 23, 50), justAfterMidnight)).toMatch(/^אתמול, /);
    });

    it("renders nothing for an unreadable timestamp", () => {
      expect(messageTimeLabel("not a date", NOON)).toBe("");
    });
  });
});
