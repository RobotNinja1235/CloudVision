import { describe, expect, it } from "vitest";

import { buildEncodedQuery, sourceDateTime } from "@/features/changes/serviceNowLinks";

/**
 * The count and the list it links to describe the same rows, at the resolution
 * ServiceNow actually keeps.
 *
 * The dashboard's rolling presets are millisecond instants - `last_week` ends
 * at the moment the page was opened. ServiceNow stores `glide_date_time` to
 * the second and its API renders `YYYY-MM-DD HH:MM:SS`; all 722 non-null
 * instants mirrored from the DEVELOPMENT instance sit exactly on a second. So
 * the link has to drop a fraction, and the direction is not a matter of taste:
 *
 *   window  [2026-09-04T20:37:52.666Z, 2026-09-11T20:37:52.666Z)
 *   a row at 2026-09-04T20:37:52.000Z
 *     dashboard  52.000 >= 52.666  ->  excluded
 *     floored    52     >= 52      ->  INCLUDED    (the link shows a row the count did not)
 *     ceiled     52     >= 53      ->  excluded    (agrees)
 *   a row at 2026-09-11T20:37:52.000Z
 *     dashboard  52.000 <  52.666  ->  included
 *     floored    52     <  52      ->  EXCLUDED    (the link hides a row the count had)
 *     ceiled     52     <  53      ->  included    (agrees)
 *
 * These tests pin the rule at both ends of the bracket, and pin the general
 * claim by enumerating every whole second around a boundary and checking that
 * the two predicates agree on all of them.
 */

const ZONE = "Asia/Jerusalem";

/** The window from the review's own capture, fractions and all. */
const WINDOW = {
  from: "2026-09-04T20:37:52.666Z",
  to: "2026-09-11T20:37:52.666Z",
};

/** Does the dashboard's own half-open predicate keep this instant? */
function dashboardKeeps(instantIso: string, window: { from: string; to: string }): boolean {
  const t = new Date(instantIso).getTime();
  return t >= new Date(window.from).getTime() && t < new Date(window.to).getTime();
}

/**
 * Does the ServiceNow encoded query keep it?
 *
 * ServiceNow compares the stored second-resolution value against the literal
 * in the query as wall-clock text in the instance zone, so the test compares
 * the same two strings the instance would.
 */
function linkKeeps(instantIso: string, window: { from: string; to: string }): boolean {
  const value = sourceDateTime(instantIso, ZONE);
  const lower = sourceDateTime(window.from, ZONE);
  const upper = sourceDateTime(window.to, ZONE);
  // Lexicographic comparison is chronological for `YYYY-MM-DD HH:MM:SS`.
  return value >= lower && value < upper;
}

describe("a boundary is moved to a whole second, upward", () => {
  it("rounds a fractional instant up rather than truncating it", () => {
    expect(sourceDateTime("2026-09-04T20:37:52.666Z", ZONE)).toBe("2026-09-04 23:37:53");
  });

  it("leaves an instant that is already on a whole second alone", () => {
    expect(sourceDateTime("2026-09-04T20:37:52.000Z", ZONE)).toBe("2026-09-04 23:37:52");
  });

  it("rounds up from a single millisecond", () => {
    expect(sourceDateTime("2026-09-04T20:37:52.001Z", ZONE)).toBe("2026-09-04 23:37:53");
  });

  it("carries the rounding across a minute and an hour", () => {
    // 18:59:59.5Z is 21:59:59.5 in Jerusalem; rounding up rolls the hour.
    expect(sourceDateTime("2026-09-04T18:59:59.500Z", ZONE)).toBe("2026-09-04 22:00:00");
    expect(sourceDateTime("2026-09-04T18:37:59.500Z", ZONE)).toBe("2026-09-04 21:38:00");
  });

  it("carries the rounding across a day", () => {
    // 20:59:59.5Z is 23:59:59.5 local, so the next whole second is tomorrow.
    // Formatting in the zone rather than slicing the ISO string is what makes
    // this land on the 5th instead of staying on the 4th.
    expect(sourceDateTime("2026-09-04T20:59:59.500Z", ZONE)).toBe("2026-09-05 00:00:00");
  });
});

describe("the link and the dashboard select the same source rows", () => {
  it("excludes a row on the lower second, as the dashboard does", () => {
    const row = "2026-09-04T20:37:52.000Z";

    expect(dashboardKeeps(row, WINDOW)).toBe(false);
    expect(linkKeeps(row, WINDOW)).toBe(false);
  });

  it("includes the first source second the dashboard includes", () => {
    const row = "2026-09-04T20:37:53.000Z";

    expect(dashboardKeeps(row, WINDOW)).toBe(true);
    expect(linkKeeps(row, WINDOW)).toBe(true);
  });

  it("includes a row on the upper second, as the dashboard does", () => {
    // The half-open upper bound: `…52.000 < …52.666` is true, so the row is
    // inside the window and must be inside the list.
    const row = "2026-09-11T20:37:52.000Z";

    expect(dashboardKeeps(row, WINDOW)).toBe(true);
    expect(linkKeeps(row, WINDOW)).toBe(true);
  });

  it("excludes the first source second past the upper bound", () => {
    const row = "2026-09-11T20:37:53.000Z";

    expect(dashboardKeeps(row, WINDOW)).toBe(false);
    expect(linkKeeps(row, WINDOW)).toBe(false);
  });

  it("agrees on every whole second around both boundaries", () => {
    // The general claim, not just the two interesting rows: for source data on
    // whole seconds, the two predicates are the same predicate.
    const disagreements: string[] = [];
    for (const edge of [WINDOW.from, WINDOW.to]) {
      const base = new Date(edge).getTime();
      for (let offset = -5; offset <= 5; offset += 1) {
        // Whole seconds only - that is what the source holds.
        const row = new Date(Math.floor(base / 1000) * 1000 + offset * 1000).toISOString();
        const dashboard = dashboardKeeps(row, WINDOW);
        const link = linkKeeps(row, WINDOW);
        if (dashboard !== link) {
          disagreements.push(`${row}: dashboard=${dashboard} link=${link}`);
        }
      }
    }

    expect(disagreements, disagreements.join("\n")).toEqual([]);
  });

  it("still agrees when the window itself lands on whole seconds", () => {
    const whole = { from: "2026-09-04T20:37:52.000Z", to: "2026-09-11T20:37:52.000Z" };
    const disagreements: string[] = [];
    for (const edge of [whole.from, whole.to]) {
      const base = new Date(edge).getTime();
      for (let offset = -3; offset <= 3; offset += 1) {
        const row = new Date(base + offset * 1000).toISOString();
        if (dashboardKeeps(row, whole) !== linkKeeps(row, whole)) disagreements.push(row);
      }
    }

    expect(disagreements).toEqual([]);
  });
});

describe("the encoded query carries the normalised bounds", () => {
  it("uses the rounded seconds in both conditions", () => {
    const query = buildEncodedQuery({
      uState: 3,
      team: null,
      from: WINDOW.from,
      to: WINDOW.to,
      timezone: ZONE,
      dateField: "start_date",
    });

    expect(query).toBe("u_state=3^start_date>=2026-09-04 23:37:53^start_date<2026-09-11 23:37:53");
  });

  it("keeps the half-open bracket", () => {
    const query = buildEncodedQuery({
      uState: 3,
      team: null,
      from: WINDOW.from,
      to: WINDOW.to,
      timezone: ZONE,
      dateField: "start_date",
    });

    expect(query).toContain("start_date>=");
    expect(query).toContain("start_date<");
    expect(query).not.toContain("start_date<=");
  });
});
