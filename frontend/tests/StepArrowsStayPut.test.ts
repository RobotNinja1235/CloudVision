import { describe, expect, it } from "vitest";

import { declarations, parseCss, readSheet } from "./cssSupport";

/**
 * The arrows with which a record's dialog is stepped through stay where they are (2026-11-21).
 *
 * The dialog hangs from a fixed distance below the top of the window and is as tall as its record,
 * so "level with the middle of the dialog" (`top: 50%`) moved the arrows up and down with every step.
 * A sheet is all a test can hold in jsdom, so the rule is read from it: the arrows' distance from the
 * dialog's top is a function of the window and the zoom only - the dialog's *least* height, halved -
 * and never of the dialog's own height.
 */

const RULES = parseCss(readSheet("global.css"));

function rule(selector: string, context = "") {
  const found = RULES.find((item) => item.selector === selector && item.context === context);
  if (!found) throw new Error(`no rule ${selector}`);
  return Object.fromEntries(declarations(found.body));
}

describe("the stepping arrows", () => {
  it("are not placed as a share of the dialog's own height", () => {
    expect(rule(".coord-dialog__side").top).not.toMatch(/%/);
  });

  it("stand level with the middle of the dialog at its least height", () => {
    const side = rule(".coord-dialog__side").top ?? "";
    const dialog = rule(".coord-dialog")["min-height"] ?? "";
    // The same two terms as the dialog's own least height, so the two cannot drift apart.
    for (const term of ["(100vh - 4.6rem) / var(--record-zoom)", "46rem / var(--record-zoom)"]) {
      expect(side).toContain(term);
      expect(dialog).toContain(term);
    }
    expect(side).toMatch(/\/ 2\)$/);
  });

  it("are centred on that point, not hung from it", () => {
    expect(rule(".coord-dialog__side").transform).toBe("translateY(-50%)");
  });
});
