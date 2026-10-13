import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

/**
 * Every chart series carries the shared motion props.
 *
 * `chartMotion.test.ts` proves the *decision* is right. What it cannot prove is
 * that any particular chart consults it. Eighteen series across five modules
 * did, and the nineteenth is the one this file exists for - a new `<Bar>` copied
 * from a neighbour, minus the one line that spreads the shared props, animates
 * on its own timing, or not at all, while every other chart enters the same way
 * and every other test in the suite passes.
 *
 * So this reads the chart sources and checks the series elements directly.
 * Static rather than rendered on purpose: Recharts animates on a timer inside
 * an SVG that jsdom does not lay out, so a rendered assertion here would be
 * testing jsdom. The rendered half of this contract is verified in a real
 * browser instead, by `scripts/check-visual-parity.mjs`'s sibling run and by
 * the acceptance review.
 */

const HERE = dirname(fileURLToPath(import.meta.url));
const FEATURES = join(HERE, "..", "src", "features");

/** Recharts elements that draw data and therefore animate. */
const SERIES = ["Bar", "Line", "Area"] as const;

/** The one module allowed to decide what motion means. */
const MOTION_MODULE = "@/features/analytics/motion";

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = join(dir, entry);
    return statSync(full).isDirectory() ? walk(full) : [full];
  });
}

/** Every source file that mounts a Recharts series. */
function chartSources(): { path: string; source: string }[] {
  return walk(FEATURES)
    .filter((p) => /\.tsx$/.test(p) && !/\.test\./.test(p))
    .map((path) => ({ path, source: readFileSync(path, "utf8") }))
    .filter(({ source }) => /from "recharts"/.test(source))
    .filter(({ source }) => new RegExp(`<(${SERIES.join("|")})[\\s/>]`).test(source));
}

/**
 * The attribute text of one JSX element, from its tag name to the `>` that
 * closes the opening tag.
 *
 * Brace-aware, because every interesting attribute here is an expression and a
 * naive search for `>` stops inside the first arrow function it meets.
 */
function openingTag(source: string, from: number): string {
  let depth = 0;
  for (let i = from; i < source.length; i += 1) {
    const c = source[i];
    if (c === "{") depth += 1;
    else if (c === "}") depth -= 1;
    else if (c === ">" && depth === 0) return source.slice(from, i);
  }
  throw new Error(`unterminated JSX element at ${from}`);
}

interface Series {
  file: string;
  tag: string;
  line: number;
  attrs: string;
}

function seriesElements(): Series[] {
  const found: Series[] = [];
  for (const { path, source } of chartSources()) {
    const pattern = new RegExp(`<(${SERIES.join("|")})(?=[\\s/>])`, "g");
    for (let m = pattern.exec(source); m; m = pattern.exec(source)) {
      found.push({
        file: relative(join(HERE, ".."), path).replace(/\\/g, "/"),
        tag: m[1] as string,
        line: source.slice(0, m.index).split("\n").length,
        attrs: openingTag(source, m.index),
      });
    }
  }
  return found;
}

const ALL = seriesElements();

describe("every chart series carries the shared motion props", () => {
  it("finds the chart modules at all", () => {
    // If this ever drops to nothing, the rest of this file passes vacuously -
    // which is the exact failure mode the whole suite is being audited for.
    const files = new Set(ALL.map((s) => s.file));
    expect(files.size).toBeGreaterThanOrEqual(4);
    // Eighteen across five modules once, then thirteen across seven when the three dashboards
    // moved onto one shared chart. Tickets, Requests and Problems now draw every chart from
    // `features/dashboards/charts.tsx` - two components - so the count is lower again, and so is
    // the number of places to forget the spread; the number of charts is not.
    expect(ALL.length).toBeGreaterThanOrEqual(8);
  });

  it("spreads chartMotion() on every Bar, Line and Area", () => {
    const missing = ALL.filter((s) => !s.attrs.includes("{...chartMotion()}")).map(
      (s) => `${s.file}:${s.line} <${s.tag}>`,
    );

    expect(
      missing,
      `these series do not carry the shared motion props:\n${missing.join("\n")}`,
    ).toEqual([]);
  });

  it("spreads it exactly once per series", () => {
    // Twice is harmless at runtime and was shipped once: it reads as deliberate
    // to the next person, and the second spread is the one that gets edited.
    const duplicated = ALL.filter((s) => s.attrs.split("{...chartMotion()}").length - 1 > 1).map(
      (s) => `${s.file}:${s.line} <${s.tag}>`,
    );

    expect(duplicated, `duplicated motion spread:\n${duplicated.join("\n")}`).toEqual([]);
  });

  it("takes the props from the shared module rather than a local copy", () => {
    for (const { path, source } of chartSources()) {
      const file = relative(join(HERE, ".."), path).replace(/\\/g, "/");
      expect(source, `${file} must import chartMotion from ${MOTION_MODULE}`).toContain(
        `import { chartMotion } from "${MOTION_MODULE}"`,
      );
      // A module-local `function chartMotion` would satisfy the spread check
      // above while answering to nobody.
      expect(source, `${file} defines its own chartMotion`).not.toMatch(
        /(function|const)\s+chartMotion\b/,
      );
    }
  });

  it("covers the dashboards' charts and the shared charts", () => {
    const files = new Set(ALL.map((s) => s.file));
    for (const expected of [
      "src/features/changes/ChangeCharts.tsx",
      // Tickets, Requests and Problems draw all their charts from this one module.
      "src/features/dashboards/charts.tsx",
      "src/features/analytics/charts.tsx",
    ]) {
      expect(files, `no Recharts series found in ${expected}`).toContain(expected);
    }
  });
});
