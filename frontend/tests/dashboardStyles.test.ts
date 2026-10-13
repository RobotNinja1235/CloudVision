import { readFileSync } from "node:fs";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

/**
 * The three dashboards' stylesheet reaches nothing but the three dashboards.
 *
 * The Activities dashboard mounts the same shared frame, header, lifecycle strip and panels, and its
 * appearance is accepted and frozen. The only thing standing between a rule written for Tickets and
 * the Activities page is that the rule's selector cannot match it - so that is what this reads:
 * every selector in `dashboards.css` is scoped to `.ops-dashboard`, or to a class only these pages
 * render. A rule that is not is a rule that could restyle Activities, and the test names it.
 */

const SRC = join(__dirname, "..", "src");
const CSS = readFileSync(join(SRC, "styles", "dashboards.css"), "utf8");

/** The selectors of every rule, `@media` wrappers and comments aside. */
function selectors(source: string): string[] {
  const stripped = source
    .replace(/\/\*[\s\S]*?\*\//g, "")
    // Declarations: everything between `{` and `}` that holds no further rule.
    .replace(/@media[^{]*\{/g, "")
    .replace(/\{[^{}]*\}/g, "{}");
  return stripped
    .split("{}")
    .flatMap((chunk) => chunk.split(","))
    .map((selector) => selector.replace(/[}\s]+/g, " ").trim())
    .filter(Boolean);
}

/** The stage tones only these pages use; the Change strip has its own five. */
const OWN_TONES = /^\.lifecycle__shape\[data-tone="(red|yellow|blue|green|orange)"\]$/;

function isScoped(selector: string): boolean {
  return (
    selector.startsWith(".ops-dashboard") ||
    selector.startsWith(".ops-") ||
    OWN_TONES.test(selector)
  );
}

describe("dashboards.css", () => {
  const all = selectors(CSS);

  it("has rules to check", () => {
    expect(all.length).toBeGreaterThan(40);
  });

  it("scopes every selector to the three dashboards", () => {
    const loose = all.filter((selector) => !isScoped(selector));

    expect(loose, `unscoped selectors:\n${loose.join("\n")}`).toEqual([]);
  });

  it("never styles the Change dashboard's own classes", () => {
    const touching = all.filter((selector) =>
      /changes-analytics|change-filters|\.lifecycle__shape\[data-u-state|\.type-chart|\.type-legend/.test(
        selector,
      ),
    );

    expect(touching).toEqual([]);
  });

  it("never redefines a design token", () => {
    // `:root` rules would change every page. The tints below are derived from the existing tokens.
    expect(CSS.replace(/\/\*[\s\S]*?\*\//g, "")).not.toMatch(/:root|\bhtml\b|\bbody\b/);
  });

  it("is loaded after the global sheet, so it can refine it and never be refined by it", () => {
    const main = readFileSync(join(SRC, "main.tsx"), "utf8");

    expect(main.indexOf("styles/global.css")).toBeGreaterThan(-1);
    expect(main.indexOf("styles/dashboards.css")).toBeGreaterThan(
      main.indexOf("styles/global.css"),
    );
  });

  it("uses no font weight above 700, which Windows draws in a face with no Hebrew", () => {
    const heavy = [...CSS.matchAll(/font-weight:\s*(\d+)/g)].filter(
      (match) => Number(match[1]) > 700,
    );

    expect(heavy.map((match) => match[0])).toEqual([]);
  });

  it("does not gate any motion on the reduced-motion setting", () => {
    expect(CSS).not.toMatch(/prefers-reduced-motion/);
  });
});
