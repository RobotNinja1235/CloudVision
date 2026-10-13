/**
 * What the page accepts as an approval, and what it calls one.
 *
 * An approval is drawn as a stamp, and a stamp the meeting never gave is worse
 * than a missing one - so a present approval has to be whole, an absent one is
 * simply none, and the words for it are written once.
 */

import { describe, expect, it } from "vitest";

import {
  CoordinationResponseError,
  parseActivities,
  parseApproval,
  parseRecord,
} from "@/api/coordination";
import { APPROVED_LABEL, accessibleName } from "@/features/coordination/text";
import type { Approval, CoordinationActivity } from "@/types/coordination";

import { SYS, recordPayload, without } from "./coordinationFixtures";

const APPROVAL = { approved_at: "2026-10-01T09:30:00+00:00" };

function item(extra: Record<string, unknown> = {}) {
  return {
    sys_id: "a".repeat(32),
    number: "CHG1",
    title: "Upgrade",
    team: "Data",
    service: null,
    planned_start: "2026-10-05T06:00:00+00:00",
    planned_end: "2026-10-05T08:00:00+00:00",
    u_state: -5,
    state_label: "נפתח",
    u_type: 0,
    type_label: null,
    change_type: null,
    updated_at: null,
    ...extra,
  };
}

function board(items: unknown[]) {
  return {
    window: {
      start_date: "2026-10-04",
      end_date_exclusive: "2026-10-11",
      timezone: "Asia/Jerusalem",
      start: "2026-10-03T21:00:00+00:00",
      end: "2026-10-10T21:00:00+00:00",
    },
    items,
    total: items.length,
    coverage: "complete",
    excluded_states: [],
    schedule_issues: [],
    schedule_issue_count: 0,
    as_of: null,
  };
}

describe("an activity's approval on the board", () => {
  it("is carried through, whole", () => {
    const [parsed] = parseActivities(board([item({ approval: APPROVAL })])).items;

    expect(parsed?.approval).toEqual(APPROVAL);
  });

  it("is none when the server says null", () => {
    const [parsed] = parseActivities(board([item({ approval: null })])).items;

    expect(parsed?.approval).toBeNull();
  });

  it("is none when the server sends nothing, so an older server still draws the board", () => {
    const [parsed] = parseActivities(board([item()])).items;

    expect(parsed?.approval).toBeNull();
  });

  it("reads only when the approval was given, whatever else an older server adds", () => {
    const [parsed] = parseActivities(
      board([
        item({
          approval: {
            ...APPROVAL,
            planned_start: "2026-01-01T00:00:00+00:00",
            planned_end: "2026-01-02T00:00:00+00:00",
            plan_changed: true,
          },
        }),
      ]),
    ).items;

    expect(parsed?.approval).toEqual(APPROVAL);
  });

  it.each([
    ["a missing time", { ...APPROVAL, approved_at: undefined }],
    ["a time that is not a time", { ...APPROVAL, approved_at: "yesterday" }],
    ["a body that is not an object", "approved"],
  ])("refuses an approval with %s, rather than drawing half a stamp", (_label, bad) => {
    expect(() => parseActivities(board([item({ approval: bad })]))).toThrow(
      CoordinationResponseError,
    );
  });
});

describe("the answer to approving or withdrawing", () => {
  it("is the approval in force", () => {
    expect(parseApproval({ approval: APPROVAL })).toEqual(APPROVAL);
  });

  it("is none after a withdrawal", () => {
    expect(parseApproval({ approval: null })).toBeNull();
  });

  it.each([
    ["an empty object", {}],
    ["a bare null", null],
    ["a string", "ok"],
  ])("refuses %s: an answer that does not say is not an answer", (_label, body) => {
    expect(() => parseApproval(body)).toThrow(CoordinationResponseError);
  });

  it("refuses a half-described approval", () => {
    expect(() => parseApproval({ approval: {} })).toThrow(CoordinationResponseError);
  });
});

describe("an activity's approval in the record", () => {
  const record = (extra: Record<string, unknown> = {}) => recordPayload(SYS(1), "Upgrade", extra);

  it("is carried through, whole", () => {
    expect(parseRecord(record({ approval: APPROVAL })).approval).toEqual(APPROVAL);
  });

  it("is none when absent or null", () => {
    expect(parseRecord(without(record(), "approval")).approval).toBeNull();
    expect(parseRecord(record({ approval: null })).approval).toBeNull();
  });

  it("is refused when it is not whole", () => {
    expect(() => parseRecord(record({ approval: { approved_at: "yesterday" } }))).toThrow(
      CoordinationResponseError,
    );
  });
});

describe("what an approval is called", () => {
  const approval: Approval = APPROVAL;

  it("has one word for an approval, wherever it is shown", () => {
    expect(APPROVED_LABEL).toBe("מאושר");
  });

  it("is said at the end of a card's accessible name, and only when there is one", () => {
    const base: CoordinationActivity = {
      ...(parseActivities(board([item()])).items[0] as CoordinationActivity),
    };

    expect(accessibleName(base, "Asia/Jerusalem")).not.toMatch(/מאושר|אושרה/);
    expect(accessibleName({ ...base, approval }, "Asia/Jerusalem")).toMatch(/, מאושר$/);
  });

  it("keeps the approval after the position the card is drawn in", () => {
    const base = parseActivities(board([item({ approval: APPROVAL })]))
      .items[0] as CoordinationActivity;

    expect(accessibleName(base, "Asia/Jerusalem", true, true)).toMatch(
      /התחילה לפני הטווח המוצג, נמשכת אחרי הטווח המוצג, מאושר$/,
    );
  });
});
