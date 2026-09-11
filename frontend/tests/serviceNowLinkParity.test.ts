/**
 * CV-15.6-CP-001: the link selects the window the dashboard counted.
 *
 * The lifecycle strip shows a count and links to the ServiceNow list behind
 * it. Those two have to describe the same activities, and for a while they did
 * not: the dashboard resolved an exact instant — `last_week` ends at the
 * moment the question was asked — while the link kept only `YYYY-MM-DD`. A
 * reader comparing them saw a number and a longer list and had no way to know
 * which was wrong.
 *
 * These assert the actual boundary strings rather than "contains a date",
 * because the defect produced a string that contained a perfectly good date.
 *
 * The expected seconds end in `:18` where the window instant is `:17.123`.
 * That is the second half of the same contract: ServiceNow stores to the
 * second, so a boundary has to shed its fraction, and it sheds it *upward* so
 * that the half-open bracket still selects the same whole seconds. Truncating
 * moved one row at each end, in opposite directions. The argument and the
 * boundary cases are in `serviceNowSecondParity.test.ts`.
 */

import { describe, expect, it } from "vitest";

import {
  buildEncodedQuery,
  buildServiceNowListUrl,
  sourceDateTime,
} from "@/features/changes/serviceNowLinks";
import { resolvePreset } from "@/features/time-range/presets";

const TZ = "Asia/Jerusalem";
const BASE = "https://cloudvision-demo.example";

/** A non-midnight instant, so a truncating implementation cannot pass. */
const NOW = Date.UTC(2026, 7, 12, 6, 30, 17, 123);

function query(from: string | undefined, to: string | undefined) {
  return buildEncodedQuery({
    uState: 3,
    team: null,
    from,
    to,
    timezone: TZ,
    dateField: "db_actual_end_date",
  });
}

describe("one range, two consumers", () => {
  it("keeps the second on both boundaries", () => {
    // 06:30:17 UTC is 09:30:17 in Jerusalem in August (UTC+3).
    const built = query("2026-08-05T06:30:17.123Z", "2026-08-12T06:30:17.123Z");

    expect(built).toContain("db_actual_end_date>=2026-08-05 09:30:18");
    expect(built).toContain("db_actual_end_date<2026-08-12 09:30:18");
  });

  it("does not reduce a boundary to a calendar date", () => {
    // The exact shape of the defect, named so a regression is unambiguous.
    const built = query("2026-08-05T06:30:17.123Z", "2026-08-12T06:30:17.123Z");

    expect(built).not.toContain("db_actual_end_date>=2026-08-05^");
    expect(built).not.toMatch(/db_actual_end_date>=\d{4}-\d{2}-\d{2}(\^|$)/);
  });

  it("keeps the half-open bracket the backend uses", () => {
    const built = query("2026-08-05T06:30:17.123Z", "2026-08-12T06:30:17.123Z");

    // `>=` on the lower bound and `<` on the upper: a record on the boundary
    // is counted once and appears in one list.
    expect(built).toContain(">=2026-08-05");
    expect(built).toContain("<2026-08-12");
    expect(built).not.toContain("<=2026-08-12");
  });

  it("carries the last_week window at full precision", () => {
    const range = resolvePreset("last_week", TZ, NOW);
    const built = query(range.from, range.to);

    // Seven days back from 09:30:17 local is the same clock time.
    expect(built).toContain("db_actual_end_date>=2026-08-05 09:30:18");
    expect(built).toContain("db_actual_end_date<2026-08-12 09:30:18");
  });

  it("carries the last_month window at full precision", () => {
    const range = resolvePreset("last_month", TZ, NOW);
    const built = query(range.from, range.to);

    expect(built).toContain("db_actual_end_date>=2026-07-13 09:30:18");
    expect(built).toContain("db_actual_end_date<2026-08-12 09:30:18");
  });

  it("carries a custom non-midnight upper bound", () => {
    const built = query("2026-08-01T21:00:00.000Z", "2026-08-09T13:45:09.000Z");

    expect(built).toContain("db_actual_end_date>=2026-08-02 00:00:00");
    expect(built).toContain("db_actual_end_date<2026-08-09 16:45:09");
  });

  it("reads the boundary in the application zone, not in UTC", () => {
    // 21:00Z on 1 August is already the 2nd in Jerusalem. Slicing the ISO
    // string would name the wrong day.
    expect(sourceDateTime("2026-08-01T21:00:00.000Z", TZ)).toBe("2026-08-02 00:00:00");
  });

  it("writes midnight as 00 rather than 24", () => {
    expect(sourceDateTime("2026-08-01T21:00:00.000Z", TZ)).toContain(" 00:00:00");
  });

  it("survives the daylight-saving change", () => {
    // 25 October 2026 is the fall-back Sunday; the offset before it is +03:00
    // and after it +02:00. The local clock reading is what ServiceNow filters
    // on, so both must be converted rather than assumed.
    expect(sourceDateTime("2026-10-24T12:00:00.000Z", TZ)).toBe("2026-10-24 15:00:00");
    expect(sourceDateTime("2026-10-26T12:00:00.000Z", TZ)).toBe("2026-10-26 14:00:00");
  });
});

describe("the rest of the predicate", () => {
  it("carries the lifecycle state the stage counted", () => {
    expect(query("2026-08-05T06:30:17Z", undefined)).toContain("u_state=3");
  });

  it("filters the team by display name, which is what the column holds", () => {
    const built = buildEncodedQuery({
      uState: 3,
      team: "Software",
      from: "2026-08-05T06:30:17Z",
      to: undefined,
      timezone: TZ,
      dateField: "db_actual_end_date",
    });

    expect(built).toContain("assignment_group.name=Software");
  });

  it("adds no team condition when every team is selected", () => {
    expect(query("2026-08-05T06:30:17Z", undefined)).not.toContain("assignment_group");
  });

  it("omits a boundary the range does not have", () => {
    const built = query(undefined, undefined);

    expect(built).toBe("u_state=3");
  });
});

describe("the URL itself", () => {
  const range = resolvePreset("last_week", TZ, NOW);

  function url(baseUrl: string | null) {
    return buildServiceNowListUrl({
      baseUrl,
      uState: 3,
      team: "Software",
      from: range.from,
      to: range.to,
      timezone: TZ,
      dateField: "db_actual_end_date",
    });
  }

  it("is null when no instance is configured", () => {
    // A link to nowhere is worse than no link: it looks like it should work.
    expect(url(null)).toBeNull();
  });

  it("escapes the whole encoded query", () => {
    const built = url(BASE) as string;

    // `^`, spaces and `:` all have to survive as query data rather than as
    // URL syntax.
    expect(built).toContain("sysparm_query=");
    expect(built).not.toContain("^");
    expect(built).toContain("%5E");
  });

  it("decodes back to the exact predicate", () => {
    const built = url(BASE) as string;
    const decoded = decodeURIComponent(new URL(built).searchParams.get("sysparm_query") ?? "");

    expect(decoded).toBe(
      "u_state=3^assignment_group.name=Software" +
        "^db_actual_end_date>=2026-08-05 09:30:18" +
        "^db_actual_end_date<2026-08-12 09:30:18",
    );
  });

  it("carries no credential", () => {
    const built = url(BASE) as string;

    expect(built).not.toMatch(/user|pass|token|api[_-]?key|@/i);
    expect(built.startsWith(`${BASE}/`)).toBe(true);
  });
});
