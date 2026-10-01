/**
 * Two contracts that live in the stylesheet, so they are read out of it.
 *
 * jsdom does not lay out or paint - it will happily render a table whose cells
 * overflow their columns and report nothing wrong - which is why the repository
 * already reads source for the things a rendered assertion cannot see
 * (`changeTypePalette`, `chartMotionCoverage`, and the Chrome-backed
 * `check:visual` script for the backgrounds).
 *
 * The two contracts here are:
 *
 * **`.all-dashboards-and-big-project` is a shared layer.** Five routes mount it
 * and it is frozen: it must be declared once, in its own section, and must not
 * grow a BEM element for furniture only one of those routes has. A rule added
 * to it to satisfy a single page is the failure this guards against, and by the
 * time anybody notices, four other pages have already moved.
 *
 * **The Big Project activity table wraps.** Every value is shown in full: no
 * `nowrap`, no ellipsis, no cell running over the one beside it. The defect
 * this replaces was a fixed table layout plus `white-space: nowrap`, which in
 * an RTL page printed a planned window straight across the activity name.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ActivityList } from "@/features/big-project/ActivityList";
import type { ProjectActivity } from "@/types/bigProject";

import { renderWithProviders } from "./testUtils";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(HERE, "..", "src", "styles", "global.css"), "utf8");

/** The pages that mount the shared layer, by source file. */
const CONSUMERS = [
  "pages/ChangeActivityPage.tsx",
  "pages/IncidentsPage.tsx",
  "pages/ProblemsPage.tsx",
  "pages/RequestsPage.tsx",
  "pages/BigProjectPage.tsx",
];

/**
 * The declaration block of the first rule whose selector list matches exactly,
 * with comments stripped - so a property named in prose is not mistaken for a
 * property that is set.
 */
function declarations(selector: string): string {
  const withoutComments = CSS.replace(/\/\*[\s\S]*?\*\//g, "");
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = new RegExp(`(?:^|[}\\n])\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(withoutComments);
  const body = match?.[1];
  expect(body, `no rule found for \`${selector}\``).toBeDefined();
  return body ?? "";
}

describe("the shared dashboards-and-Big-Project layer", () => {
  it("is mounted by all five pages it is named for", () => {
    for (const page of CONSUMERS) {
      const source = readFileSync(join(HERE, "..", "src", ...page.split("/")), "utf8");
      expect(source, `${page} does not mount the shared layer`).toContain(
        "all-dashboards-and-big-project",
      );
    }
  });

  it("declares the page frame once rather than in two places", () => {
    // It was a `padding` shorthand beside the measure and a `padding-top: 0`
    // two thousand lines further down, which is how a shared frame acquires a
    // value nobody can read off the rule that declares it.
    const blocks = CSS.match(/(?:^|[}\n])\s*\.all-dashboards-and-big-project\s*\{/gm) ?? [];
    expect(blocks).toHaveLength(1);

    const frame = declarations(".all-dashboards-and-big-project");
    expect(frame).toMatch(/max-width:\s*105rem/);
    expect(frame).toMatch(/padding:\s*0 var\(--page-gutter\) 2\.5rem/);
    expect(frame).toMatch(/--page-gutter:\s*1\.25rem/);
  });

  it("does not live inside the Changes dashboard's section", () => {
    // Its own banner, above the page sections, is what stops the next reader
    // treating it as the Changes page's private property - which is what it
    // was when it was still called `.change-dashboard`.
    const shared = CSS.indexOf("The shared dashboards-and-Big-Project foundation");
    const changes = CSS.indexOf("Changes / Activities dashboard");

    expect(shared).toBeGreaterThan(-1);
    expect(changes).toBeGreaterThan(shared);
    expect(CSS.indexOf(".all-dashboards-and-big-project {")).toBeGreaterThan(shared);
    expect(CSS.indexOf(".all-dashboards-and-big-project {")).toBeLessThan(changes);
  });

  it("carries the page background for every page that mounts it", () => {
    expect(CSS).toContain(".app-shell:has(.all-dashboards-and-big-project) .app-shell__content {");
    const background = CSS.indexOf(
      ".app-shell:has(.all-dashboards-and-big-project) .app-shell__content {",
    );
    expect(background).toBeLessThan(CSS.indexOf("Changes / Activities dashboard"));
  });

  it("grows no BEM element for furniture only one page has", () => {
    // Most of the five consumers have no analytics row, so `__analytics` hung
    // off the shared block promised something they do not have. Furniture that
    // only some pages have takes a class of its own, which is also how the
    // frozen layer is meant to be extended. The row is now the Changes page's
    // and the other three dashboards' - three of the five - under a name of its
    // own, `.stats-analytics`, rather than a family element.
    expect(CSS).not.toMatch(/\.all-dashboards-and-big-project__/);
    expect(CSS).toMatch(/\.changes-analytics,\s*\.stats-analytics \{/);
  });

  it("is not reused as a name for anything that is not a layout class", () => {
    // A project-wide rename swept up a React Query cache-key root once.
    const api = readFileSync(join(HERE, "..", "src", "api", "changeDashboard.ts"), "utf8");
    expect(api).not.toContain("all-dashboards-and-big-project");
  });
});

/**
 * A row whose every column is longer than an equal eighth of the table - which
 * is the row the old fixed layout printed on top of itself.
 */
const LONG_NAME = "Container Registry Storage Backend Migration and Acceptance Testing";

const ACTIVITY: ProjectActivity = {
  sys_id: "a1",
  number: "CHG0012345",
  short_description: LONG_NAME,
  team: "Infrastructure Engineering",
  service: "Container Registry Storage",
  planned_start: "2026-09-08T20:30:00+00:00",
  planned_end: "2026-09-08T23:30:00+00:00",
  u_state: 3,
  state_label: "הסתיים",
  change_type: "תחזוקה",
  matched_terms: ["הפרויקט הגדול"],
};

describe("the Big Project activity table shows every value in full", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("wraps its value cells instead of clipping or ellipsising them", () => {
    const cell = declarations(".bp-table th,\n.bp-table td");

    expect(cell).toMatch(/white-space:\s*normal/);
    expect(cell).toMatch(/text-overflow:\s*clip/);
    expect(cell).toMatch(/overflow:\s*visible/);
    expect(cell).toMatch(/overflow-wrap:\s*break-word/);
    expect(cell).toMatch(/min-width:\s*0/);

    // The two properties that produced the defect.
    expect(cell).not.toMatch(/white-space:\s*nowrap/);
    expect(cell).not.toMatch(/text-overflow:\s*ellipsis/);

    // And the one that looks like it belongs here and does not: it shrinks the
    // column's intrinsic minimum to a single character, which in automatic
    // layout split `CHG0030072` across two lines on the live page.
    expect(cell).not.toMatch(/word-break:/);
  });

  it("sizes its columns to their content rather than to a fixed share", () => {
    // `table-layout: fixed` gave seven token columns a tenth each whether or
    // not a planned window fitted in one, and an overflowing `td` does not
    // clip - it printed over the activity name beside it.
    const table = declarations(".bp-table");
    expect(table).toMatch(/table-layout:\s*auto/);
    expect(table).not.toMatch(/table-layout:\s*fixed/);
  });

  it("lets the activity name break a long token and give way first", () => {
    const name = declarations(".bp-table__name");
    expect(name).toMatch(/overflow-wrap:\s*anywhere/);
    expect(name).not.toMatch(/line-clamp/);
    expect(name).not.toMatch(/text-overflow/);
  });

  it("never breaks a date or a time in half", () => {
    const when = declarations(".bp-table__when");
    expect(when).toMatch(/overflow-wrap:\s*normal/);
  });

  it("marks both planned-window cells so the rule reaches them", () => {
    renderWithProviders(
      <ActivityList
        activities={[ACTIVITY]}
        serviceNowBaseUrl={null}
        timeZone="Asia/Jerusalem"
        sort={null}
        onSort={() => undefined}
      />,
    );

    const row = screen.getByRole("table").querySelector("tbody tr") as HTMLElement;
    expect(row.querySelectorAll("td.bp-table__when")).toHaveLength(2);
  });

  it("renders a long activity name as one complete string", () => {
    // The wrapping itself is a layout fact jsdom cannot see; what it can prove
    // is that nothing truncated the value on the way to the cell, and that the
    // full text is not hidden behind a `title` the reader has to hover for.
    renderWithProviders(
      <ActivityList
        activities={[ACTIVITY]}
        serviceNowBaseUrl={null}
        timeZone="Asia/Jerusalem"
        sort={null}
        onSort={() => undefined}
      />,
    );

    const table = screen.getByRole("table");
    const name = within(table).getByText(LONG_NAME);

    expect(name.textContent).toBe(LONG_NAME);
    expect(name).not.toHaveAttribute("title");
    expect(name.className).toContain("bp-table__name");
  });

  it("puts the table in no scrolling box of its own", () => {
    renderWithProviders(
      <ActivityList
        activities={[ACTIVITY]}
        serviceNowBaseUrl={null}
        timeZone="Asia/Jerusalem"
        sort={null}
        onSort={() => undefined}
      />,
    );

    expect(screen.getByRole("table").closest(".bp-table__scroll")).toBeNull();
    expect(declarations(".bp-table__wrap")).not.toMatch(/overflow-x:\s*auto/);
  });
});
