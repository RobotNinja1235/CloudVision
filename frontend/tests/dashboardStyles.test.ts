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

/**
 * The one rule that is not scoped, on purpose: every shape of a lifecycle strip with records behind
 * it is a `<button>` (Tickets, Requests, Problems and - at the owner's request, 2026-10-14 - the
 * Activities dashboard too), and a button must look exactly as the plain shape does. It matches
 * `button` elements only; the strip drew none before, so it restyles nothing that existed.
 */
const SHAPE_BUTTON = "button.lifecycle__shape";

function isScoped(selector: string): boolean {
  return (
    selector.startsWith(".ops-dashboard") ||
    // The Activities dashboard's header wears the same card as the three, by the owner's request.
    selector.startsWith(".changes-page .stats-") ||
    // ... and its two timing cards share their rows as the dashboards' cards do.
    selector.startsWith(".changes-page .changes-analytics") ||
    selector.startsWith(".ops-") ||
    selector === SHAPE_BUTTON ||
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
      /change-filters|\.lifecycle__shape\[data-u-state|\.type-chart|\.type-legend/.test(selector),
    );

    expect(touching).toEqual([]);
  });

  it("draws the Problems rail as two cards with a ring, and a marker between them", () => {
    const stripped = CSS.replace(/\/\*[\s\S]*?\*\//g, "");

    // Two rounded cards, not two arrows: no clip-path polygon cuts a point into either of them.
    expect(stripped).toMatch(/\.ops-pair__segment \{[^}]*border-radius:\s*1\.4rem/);
    expect(stripped).not.toMatch(/\.ops-pair__segment[^{]*\{[^}]*clip-path/);
    // A ring around the count, and the round marker that points the way the process runs.
    expect(stripped).toMatch(/\.ops-pair__arc \{[^}]*stroke:\s*var\(--segment\)/);
    expect(stripped).toMatch(/\.ops-pair__link \{/);
  });

  it("sizes every field of the filter card to what it must show, so a custom range fits beside the title", () => {
    // One width for the selects, a narrower one for a two-level Impact and a wider one for four
    // chips; the date fields are narrower than a select. Nothing is wider than it needs to be, so
    // the two date fields a custom range adds do not push the card below the title.
    expect(CSS).toMatch(/\.stats-filters > \* \{\s*width:\s*var\(--ops-field\)/);
    expect(CSS).toMatch(/\.ops-impact--four \{\s*width:/);
    expect(CSS).toMatch(/\.stats-header__inner \{\s*flex-wrap:\s*nowrap/);
  });

  it("colours every Impact level, in the chips and in the pills of the tables", () => {
    for (const level of ["low", "normal", "high", "urgent"]) {
      expect(CSS, level).toContain(`.ops-impact__chip[data-level="${level}"]`);
      expect(CSS, level).toContain(`.ops-pill--impact[data-impact="${level}"]`);
    }
  });

  it("cuts a name with dots after its second line, as the Activities tables do, and nowhere else", () => {
    const stripped = CSS.replace(/\/\*[\s\S]*?\*\//g, "");
    // A header or a cell is never clipped with an ellipsis ("כמות מבוק...") ...
    expect(stripped).not.toMatch(/\.ops-table[^{]*\{[^}]*text-overflow:\s*ellipsis/);
    // ... only the running text, which holds at most two lines.
    expect(stripped).toMatch(/\.ops-clip\s*\{[^}]*-webkit-line-clamp:\s*2/);
  });

  it("gives every table row the same height", () => {
    const stripped = CSS.replace(/\/\*[\s\S]*?\*\//g, "");
    expect(stripped).toMatch(/\.ops-table tbody td\s*\{[^}]*height:/);
  });

  it("puts the two tables of a row on one line by sharing the cards' rows, open or closed", () => {
    const stripped = CSS.replace(/\/\*[\s\S]*?\*\//g, "");
    // A card is three rows (heading, chart, table) that the pair shares, so the tables' title bars
    // are level; the table is no longer pushed to the foot of its card.
    expect(stripped).toMatch(/\.ops-grid > \.panel \{[^}]*grid-template-rows:\s*subgrid/);
    expect(stripped).not.toMatch(/\.ops-grid \.top-panel \{[^}]*margin-top:\s*auto/);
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
