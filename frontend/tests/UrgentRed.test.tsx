/**
 * "Urgent" is the red of "חדש".
 *
 * The owner asked for one red on the Tickets and Requests pages: the Urgent pill (in the tables and in
 * a record's SLA field), the Urgent chip of the filter and its dot are drawn from the same `--pill`
 * colour and by the same formula as the status pill of a new record, in bright and in dark. The
 * colour comes from `STATUS_COLOURS.new`, so changing that changes both.
 */

import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { STATUS_COLOURS, impactColourStyle } from "@/features/dashboards/constants";
import { ImpactPill, StatusPill } from "@/features/dashboards/Pills";

import { DARK_SHEET, declarations, parseCss, readSheet, splitSelectors } from "./cssSupport";

function declared(rules: ReturnType<typeof parseCss>, selector: string, property: string): string {
  for (const rule of rules) {
    if (!splitSelectors(rule.selector).includes(selector)) continue;
    const found = declarations(rule.body).find(([name]) => name === property);
    if (found) return found[1];
  }
  throw new Error(`no ${property} on ${selector}`);
}

describe("the Urgent pill", () => {
  it("is given the colour of a new record's status pill, and no other level is given one", () => {
    const urgent = render(<ImpactPill impact="urgent" label="Urgent" />).container
      .firstElementChild as HTMLElement;
    const fresh = render(<StatusPill statusKey="new" label="חדש" value={null} />).container
      .firstElementChild as HTMLElement;

    expect(urgent.style.getPropertyValue("--pill")).toBe(STATUS_COLOURS.new);
    expect(urgent.style.getPropertyValue("--pill")).toBe(fresh.style.getPropertyValue("--pill"));
    for (const level of ["high", "normal", "low"]) {
      const other = render(<ImpactPill impact={level} label={level} />).container
        .firstElementChild as HTMLElement;
      expect(other.style.getPropertyValue("--pill"), level).toBe("");
    }
    expect(impactColourStyle(null)).toBeUndefined();
  });
});

describe("one red in the stylesheets", () => {
  const BRIGHT = parseCss(readSheet("dashboards.css"));
  const DARK = parseCss(readSheet(DARK_SHEET));
  const PROPERTIES = ["background-color", "border-color", "color"];

  it.each(PROPERTIES)("bright: the Urgent pill and chip take the status pill's %s", (property) => {
    const status = declared(BRIGHT, ".ops-pill--status", property);

    expect(declared(BRIGHT, '.ops-pill--impact[data-impact="urgent"]', property)).toBe(status);
    expect(declared(BRIGHT, '.ops-impact__chip[data-level="urgent"]', property)).toBe(status);
  });

  it.each(PROPERTIES)("dark: the Urgent pill and chip take the status pill's %s", (property) => {
    const prefix = 'html[data-theme="dark"] ';
    const status = declared(DARK, `${prefix}.ops-pill--status`, property);

    expect(declared(DARK, `${prefix}.ops-pill--impact[data-impact="urgent"]`, property)).toBe(
      status,
    );
    expect(declared(DARK, `${prefix}.ops-impact__chip[data-level="urgent"]`, property)).toBe(
      status,
    );
  });

  it("draws the Urgent dot in the same colour", () => {
    expect(declared(BRIGHT, '.ops-impact__dot[data-level="urgent"]', "background-color")).toBe(
      "var(--pill)",
    );
  });
});
