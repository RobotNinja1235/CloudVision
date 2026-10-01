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
