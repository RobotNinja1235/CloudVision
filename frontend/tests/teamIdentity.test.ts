/**
 * One assignment group, four dashboards, one answer.
 *
 * Incident, Problem and Request Item all store `assignment_group` as the
 * referenced `sys_id` and all resolve it against the same local `teams` table.
 * They were each carrying a private copy of the label rule, and the copies had
 * drifted apart: Problems qualified an unresolved group with its identity and
 * the other two did not.
 *
 * That is not a cosmetic difference. With no team rows configured — which is
 * the live state — the unqualified version renders every distinct group as the
 * same sentence, so a Tickets chart of ten owning teams reads as one team
 * drawn ten times, and there is no way to tell from the page which mapping to
 * go and add.
 *
 * These assert the four label functions agree, case by case, rather than
 * asserting each one's output separately. Separate assertions are exactly what
 * let them drift.
 */

import { describe, expect, it } from "vitest";

import { resolveTeamLabel } from "@/features/teams/identity";
import { teamLabel } from "@/types/analytics";

const IDENTITY = "ab12cd34" + "0".repeat(24);
const OTHER = "ef56ab78" + "0".repeat(24);

/**
 * Every dashboard's label function, named by the page a reader would see.
 *
 * Tickets, Requests and Problems no longer have a function of their own to drift: they call the
 * shared resolver directly. Changes keeps its own wrapper, and the point of this file is that the
 * wrapper and the resolver still say the same thing about the same group.
 */
const DASHBOARDS = {
  changes: teamLabel,
  tickets: resolveTeamLabel,
  requests: resolveTeamLabel,
  problems: resolveTeamLabel,
} as const;

function everyDashboard(bucket: {
  team_id: string | null;
  team_name: string | null;
  mapping_status?: string;
}): string[] {
  return Object.values(DASHBOARDS).map((label) => label(bucket as Parameters<typeof teamLabel>[0]));
}

describe("the same group is named the same way everywhere", () => {
  it("shows a resolved team by its name", () => {
    const answers = everyDashboard({
      team_id: IDENTITY,
      team_name: "פלטפורמה",
      mapping_status: "mapped",
    });

    expect(new Set(answers)).toEqual(new Set(["פלטפורמה"]));
  });

  it("shows an unresolved group as unresolved, with its identity", () => {
    const answers = everyDashboard({
      team_id: IDENTITY,
      team_name: null,
      mapping_status: "unmapped",
    });

    expect(new Set(answers).size).toBe(1);
    expect(answers[0]).toBe("צוות לא ממופה · ab12cd34");
  });

  it("shows a contested mapping as contested, with its identity", () => {
    const answers = everyDashboard({
      team_id: IDENTITY,
      team_name: null,
      mapping_status: "ambiguous",
    });

    expect(new Set(answers).size).toBe(1);
    expect(answers[0]).toBe("מיפוי צוות לא חד-משמעי · ab12cd34");
  });

  it("shows unassigned work as unassigned, with no identity to give", () => {
    const answers = everyDashboard({ team_id: null, team_name: null, mapping_status: "none" });

    expect(new Set(answers)).toEqual(new Set(["ללא צוות"]));
  });
});

describe("distinct groups stay distinct", () => {
  it("gives two unresolved groups two different labels", () => {
    const first = resolveTeamLabel({
      team_id: IDENTITY,
      team_name: null,
      mapping_status: "unmapped",
    });
    const second = resolveTeamLabel({
      team_id: OTHER,
      team_name: null,
      mapping_status: "unmapped",
    });

    expect(first).not.toBe(second);
  });

  it("gives every dashboard the same two different labels", () => {
    const first = everyDashboard({
      team_id: IDENTITY,
      team_name: null,
      mapping_status: "unmapped",
    });
    const second = everyDashboard({ team_id: OTHER, team_name: null, mapping_status: "unmapped" });

    expect(new Set(first).size).toBe(1);
    expect(new Set(second).size).toBe(1);
    expect(first[0]).not.toBe(second[0]);
  });
});

describe("what the label never does", () => {
  it("never presents a raw identity as a team name", () => {
    const label = resolveTeamLabel({
      team_id: IDENTITY,
      team_name: null,
      mapping_status: "unmapped",
    });

    // The identity qualifies the honest state; it is never the whole answer.
    expect(label.startsWith("צוות לא ממופה")).toBe(true);
    expect(label).not.toBe(IDENTITY);
    expect(label).not.toBe("ab12cd34");
  });

  it("never shows the whole thirty-two characters", () => {
    const label = resolveTeamLabel({
      team_id: IDENTITY,
      team_name: null,
      mapping_status: "unmapped",
    });

    expect(label).not.toContain(IDENTITY);
  });

  it("prefers a trusted name over the identity", () => {
    expect(
      resolveTeamLabel({ team_id: IDENTITY, team_name: "רשת", mapping_status: "mapped" }),
    ).toBe("רשת");
  });
});
