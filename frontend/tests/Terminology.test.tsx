import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { NAV_ROUTES } from "@/navigation/routes";

/**
 * One product, one vocabulary.
 *
 * The owner's terminology is settled, and it was reversed once on purpose: the
 * **Problem** dashboard - an internal cloud fault or outage - is `תקלות`, and
 * every word on its surfaces says `תקלה`. Through Phase 16.1 it was `בעיות` and
 * `תקלה` meant an Incident; the owner then named the dashboard `תקלות`, which is
 * free to mean the fault because a customer's ticket already has its own word,
 * `טיקטים`.
 *
 * This is a drift test rather than a style rule. It reads the real files,
 * because the failure it guards against is somebody adding a sentence months
 * from now - not the strings that happen to exist today. It still guards the
 * two things the reversal could quietly undo: the old word creeping back onto
 * the fault page, and the fault word creeping onto the ticket page, which would
 * merge two dashboards in the reader's head.
 *
 * The assistant's own vocabulary (`features/ai`, and the backend's domain
 * description) is outside this contract and still calls an Incident a `תקלה`.
 */

const SRC = join(__dirname, "..", "src");

/**
 * Files whose user-facing strings belong to the Problem domain.
 *
 * Every file the page's words come from, not only the two that are obviously
 * the page: the axis label printed on every card lives in `types/problems.ts`,
 * and it kept the retired word for a release because this list stopped at the
 * page and its charts.
 */
const PROBLEM_SURFACES = [
  join(SRC, "pages", "ProblemsPage.tsx"),
  // The three dashboards share their rail, charts, tables and validators, so the words the
  // Problem page speaks come from these as well as from the page.
  join(SRC, "features", "dashboards", "charts.tsx"),
  join(SRC, "features", "dashboards", "StatusRail.tsx"),
  join(SRC, "features", "dashboards", "durations.ts"),
  join(SRC, "types", "dashboards.ts"),
  join(SRC, "api", "dashboards.ts"),
  join(SRC, "api", "dashboardValidate.ts"),
];

/** Files whose user-facing strings belong to the Incident domain. */
const INCIDENT_SURFACES = [join(SRC, "pages", "IncidentsPage.tsx")];

function readIfPresent(path: string): string | null {
  try {
    if (!statSync(path).isFile()) {
      return null;
    }
  } catch {
    return null;
  }
  return readFileSync(path, "utf8");
}

describe("the Problem surfaces call a Problem a תקלה", () => {
  it.each(PROBLEM_SURFACES)("%s never uses the retired word", (path) => {
    const source = readIfPresent(path);
    expect(source, `${path} should exist`).not.toBeNull();
    expect(source).not.toMatch(/בעיות/);
    expect(source).not.toMatch(/בעיה/);
  });

  it("labels the Problem dashboard תקלות in the navigation", () => {
    const flattened = NAV_ROUTES.flatMap((entry) => [entry, ...(entry.children ?? [])]);
    const problems = flattened.find((entry) => entry.path === "/statistics/problems");

    expect(problems?.label).toBe("תקלות");
  });

  it("does not label anything else תקלות", () => {
    /** The word belongs to one dataset. */
    const flattened = NAV_ROUTES.flatMap((entry) => [entry, ...(entry.children ?? [])]);
    const named = flattened.filter((entry) => entry.label === "תקלות");

    expect(named.map((entry) => entry.path)).toEqual(["/statistics/problems"]);
  });

  it("leaves no navigation label using the retired word", () => {
    const flattened = NAV_ROUTES.flatMap((entry) => [entry, ...(entry.children ?? [])]);

    expect(flattened.filter((entry) => /בעי/.test(entry.label))).toEqual([]);
  });
});

describe("the Incident surfaces stay on their own word", () => {
  it.each(INCIDENT_SURFACES)("%s does not take the fault page's word", (path) => {
    const source = readIfPresent(path);
    if (source === null) {
      // The Incident dashboard may not exist in every build. Absence is not a
      // terminology failure, and asserting on a file that is not there would
      // fail for the wrong reason.
      return;
    }
    // A customer's ticket is a `טיקט` or a `פנייה`. `תקלה` is the Problem
    // dashboard's word now, and a ticket page using it would merge the two.
    expect(source).not.toMatch(/תקלות/);
    expect(source).not.toMatch(/בעיות/);
  });
});

describe("a Change is a פעילות everywhere the product speaks", () => {
  /**
   * The owner's word for a ServiceNow Change is `פעילות` (plural `פעילויות`).
   * `שינוי` and `שינויים` are retired: they read as a generic modification in a
   * product whose whole point is telling its record kinds apart. Technical
   * identifiers (`change_request`, `CHG…`) are not Hebrew and are unaffected.
   *
   * The one generic use that stays is the session menu's `שינוי שם` (rename),
   * which is not about a Change record at all.
   */
  const GENERIC_USES = ["שינוי שם"];

  function walkSources(directory: string): string[] {
    return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
      const path = join(directory, entry.name);
      if (entry.isDirectory()) {
        return walkSources(path);
      }
      return /\.(ts|tsx)$/.test(entry.name) ? [path] : [];
    });
  }

  it("keeps the retired word out of every source file", () => {
    const offenders = walkSources(SRC).filter((path) => {
      let source = readFileSync(path, "utf8");
      for (const phrase of GENERIC_USES) {
        source = source.split(phrase).join("");
      }
      return /שינוי/.test(source);
    });

    expect(offenders).toEqual([]);
  });
});

describe("no user-facing surface mixes the retired word with its replacement", () => {
  /**
   * The general guard: any component naming both words in the same file is
   * either translating between them deliberately or has drifted. The assistant
   * feature is exempt because it legitimately explains the distinction.
   */
  function walk(directory: string): string[] {
    return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
      const path = join(directory, entry.name);
      if (entry.isDirectory()) {
        return walk(path);
      }
      return entry.name.endsWith(".tsx") ? [path] : [];
    });
  }

  it("keeps תקלה and בעיה out of the same component", () => {
    const offenders = walk(SRC)
      .filter((path) => !path.includes(join("features", "ai")))
      .filter((path) => {
        const source = readFileSync(path, "utf8");
        return /תקלה|תקלות/.test(source) && /בעיה|בעיות/.test(source);
      });

    expect(offenders).toEqual([]);
  });
});
