/**
 * Two layout rules of the record that jsdom cannot show, pinned on the stylesheet.
 *
 * jsdom lays nothing out, so a test of the modal cannot see a part of it collapse.
 * Both rules below were found by looking at the record in a real browser at the
 * height of an ordinary laptop screen, and a restyle that drops either would bring
 * the fault back without any component test noticing.
 *
 * - **The body scrolls; its parts keep their height.** The body is a column and a
 *   column's items shrink to fit it. A part with `overflow: hidden` - the files
 *   panel, a related table - has no minimum height to stop it, so in a window
 *   shorter than the record it was squeezed to a line and the files vanished.
 * - **The approval controls and the field-names choice share one row.** The owner
 *   asked for the button to be a small control in the top corner and not a row of
 *   its own; that holds only while the bar is a single flex row.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(HERE, "..", "src", "styles", "global.css"), "utf8").replace(
  /\/\*[\s\S]*?\*\//g,
  "",
);

/** The declarations of the first rule whose selector is exactly `selector`. */
function block(selector: string): string {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|[}\\n])\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(CSS);
  if (!match?.[1]) throw new Error(`no rule found for \`${selector}\``);
  return match[1];
}

describe("the record's body", () => {
  it("scrolls instead of squeezing its parts", () => {
    expect(block(".coord-dialog__body")).toMatch(/flex-direction:\s*column/);
    expect(block(".coord-dialog__body")).toMatch(/overflow-y:\s*auto/);
    expect(block(".coord-dialog__body > *")).toMatch(/flex-shrink:\s*0/);
  });

  it("has parts that clip their content, which is why they must not shrink", () => {
    // If this ever stops being true the rule above is no longer load-bearing - and
    // the test that says so is the one to delete.
    expect(block(".coord-related")).toMatch(/overflow:\s*hidden/);
  });
});

/** A declared length in rem, e.g. `font-size: 0.8rem`. */
function rem(declarations: string, property: string): number {
  const match = new RegExp(`(?:^|[;\\s])${property}:\\s*([\\d.]+)rem`).exec(declarations);
  if (!match?.[1]) throw new Error(`no ${property} in rem in: ${declarations}`);
  return Number(match[1]);
}

describe("the note that there are no files", () => {
  it("is pinned to the left corner of the first section, which is positioned for it", () => {
    expect(block(".coord-hero")).toMatch(/position:\s*relative/);

    const note = block(".coord-hero > .coord-files-note");
    expect(note).toMatch(/position:\s*absolute/);
    // The physical left, not the start of the line: the page is right to left, and the hero's number
    // is at the right.
    expect(note).toMatch(/(?:^|[;\s])left:\s*[\d.]+rem/);
    expect(note).not.toMatch(/(?:^|[;\s])right:/);
    expect(note).not.toMatch(/inset-inline/);
  });

  it("is a notch smaller than the chip it was", () => {
    const chip = block(".coord-files-note");
    const corner = block(".coord-hero > .coord-files-note");

    expect(rem(corner, "font-size")).toBeLessThan(rem(chip, "font-size"));
    expect(rem(corner, "font-size")).toBeGreaterThanOrEqual(0.75);
    const iconWas = rem(block(".coord-files-note__icon"), "width");
    const iconIs = rem(block(".coord-hero > .coord-files-note .coord-files-note__icon"), "width");
    expect(iconIs).toBeLessThan(iconWas);
  });
});

describe("the area beside the position", () => {
  it("is a chip with a frame, and the frame is in the colour of its tone", () => {
    expect(block(".coord-area")).toMatch(/border:\s*[\d.]+px solid/);
    expect(block(".coord-area")).toMatch(/white-space:\s*nowrap/);
    // Grey for the expected value: the frame, the ground and the words are all neutral.
    const grey = block(".coord-area--government");
    for (const property of ["border-color", "background-color", "color"]) {
      expect(grey).toMatch(new RegExp(`${property}:\\s*#`));
    }
    // Red for any other: a red frame and red words.
    const red = block(".coord-area--other");
    expect(red).toMatch(/border-color:\s*#d9[0-9a-f]{4}/i);
    expect(red).toMatch(/(?:^|[;\s])color:\s*#b3[0-9a-f]{4}/i);
  });

  it("sits in the header's meta row, which keeps the counter at the far left", () => {
    expect(block(".coord-dialog__meta")).toMatch(/display:\s*flex/);
    expect(block(".coord-dialog__meta")).toMatch(/justify-self:\s*end/);
  });
});

describe("the section מהות הפעילות", () => {
  it("lays its two answers side by side, as the problem dialog's does", () => {
    expect(block(".coord-essence__fields")).toMatch(
      /grid-template-columns:\s*repeat\(2,\s*minmax\(0,\s*1fr\)\)/,
    );
    expect(block(".coord-essence__field")).toMatch(/border:\s*1px solid/);
  });

  it("is a card with a tinted heading, and its precedents have the same margin as the problem's", () => {
    expect(block(".coord-essence")).toMatch(/border:\s*1px solid/);
    expect(block(".coord-essence__heading")).toMatch(/background-color:\s*#eaf2fc/);
    expect(block(".coord-essence__similar")).toMatch(/margin:\s*0\.9rem 0\.9rem 0/);
  });
});

describe("the bar at the top of the record", () => {
  it("is one wrapping row, with the controls first and the choice pushed to the far side", () => {
    const bar = block(".coord-record-bar");
    expect(bar).toMatch(/display:\s*flex/);
    expect(bar).toMatch(/justify-content:\s*space-between/);
    expect(block(".coord-names-toggle")).toMatch(/margin-inline-start:\s*auto/);
  });

  it("gives the approval controls no panel of their own", () => {
    const controls = block(".coord-approval");
    expect(controls).not.toMatch(/background/);
    expect(controls).not.toMatch(/border:/);
    expect(controls).not.toMatch(/padding:/);
  });
});
