import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import { NAV_ROUTES } from "@/navigation/routes";

/**
 * One product, one vocabulary.
 *
 * The owner-approved terminology is settled: `תקלה`/`טיקט` names an **Incident**
 * and `בעיה` names a **Problem**. The assistant was corrected to match; the
 * Problems dashboard was not, so a user clicking "תקלות" in the navigation got
 * Problem data under the word the assistant uses for the hundred-row Incident
 * dataset. Two halves of one product disagreeing about what the reader is
 * looking at is worse than either choice on its own.
 *
 * This is a drift test rather than a style rule. It reads the real files,
 * because the failure it guards against is somebody adding a sentence months
 * from now - not the strings that happen to exist today.
 */

const SRC = join(__dirname, "..", "src");

/** Files whose user-facing strings belong to the Problem domain. */
const PROBLEM_SURFACES = [
  join(SRC, "pages", "ProblemsPage.tsx"),
  join(SRC, "features", "problems", "charts.tsx"),
];

/** Files whose user-facing strings belong to the Incident domain. */
const INCIDENT_SURFACES = [
  join(SRC, "pages", "IncidentsPage.tsx"),
  join(SRC, "features", "incidents", "charts.tsx"),
];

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

describe("the Problem surfaces call a Problem a בעיה", () => {
  it.each(PROBLEM_SURFACES)("%s never calls Problem data תקלה", (path) => {
    const source = readIfPresent(path);
    expect(source, `${path} should exist`).not.toBeNull();
    expect(source).not.toMatch(/תקלות/);
    expect(source).not.toMatch(/תקלה/);
  });

  it("labels the Problem dashboard בעיות in the navigation", () => {
    const flattened = NAV_ROUTES.flatMap((entry) => [entry, ...(entry.children ?? [])]);
    const problems = flattened.find((entry) => entry.path === "/statistics/problems");

    expect(problems?.label).toBe("בעיות");
  });

  it("does not label anything else בעיות", () => {
    /** The word belongs to one dataset. */
    const flattened = NAV_ROUTES.flatMap((entry) => [entry, ...(entry.children ?? [])]);
    const named = flattened.filter((entry) => entry.label === "בעיות");

    expect(named.map((entry) => entry.path)).toEqual(["/statistics/problems"]);
  });
});

describe("the Incident surfaces keep תקלה", () => {
  it.each(INCIDENT_SURFACES)("%s does not call Incident data בעיה", (path) => {
    const source = readIfPresent(path);
    if (source === null) {
      // The Incident dashboard may not exist in every build. Absence is not a
      // terminology failure, and asserting on a file that is not there would
      // fail for the wrong reason.
      return;
    }
    expect(source).not.toMatch(/בעיות/);
  });
});

describe("no user-facing surface mixes the two", () => {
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
