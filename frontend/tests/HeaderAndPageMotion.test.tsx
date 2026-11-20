/**
 * The header's size, the way out of its menu, and the motion the rest of the product shares.
 *
 * The motion is CSS and jsdom does not load the stylesheets, so what can be pinned is what the sheets
 * say about the parts that went wrong before or that were asked for in so many words:
 *
 * - **The header is one row on one centre line.** Its controls take their height from one token, the
 *   header is taller than the controls by an even gap, and the two-row layout of a narrow window
 *   states the height of its two rows - what sticks under the header sticks to that token.
 * - **A link does not change width when it becomes the active one.** A heavier weight on the active
 *   link pushed its neighbours along while its pill was arriving.
 * - **The menu can fade out.** A held end state (`both`, `forwards`) on its entrance stops a
 *   transition from starting from the value it holds, so the menu vanished instead.
 * - **Shared motion plays once, on arrival, and moves nothing it should not.** No loops, entrances
 *   only (`backwards` fill: nothing is left transformed), only opacity and transform in the
 *   keyframes, and the AI page - which has a motion of its own - is left out.
 * - **A new page opens at its top**, but a new range of the same page does not move the reader.
 */

import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { Link, MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AppNav } from "@/layout/AppNav";
import { AppShell } from "@/layout/AppShell";

import { jsonResponse, renderWithProviders } from "./testUtils";

const HERE = dirname(fileURLToPath(import.meta.url));
const STYLES = join(HERE, "..", "src", "styles");
const GLOBAL = readFileSync(join(STYLES, "global.css"), "utf8");
const MOTION = readFileSync(join(STYLES, "motion.css"), "utf8");
const TOGGLE = readFileSync(join(STYLES, "theme-toggle.css"), "utf8");

/** The declaration block of the first rule whose selector, from the start of a line, is exactly `selector`. */
function ruleIn(sheet: string, selector: string): string {
  const start = sheet.indexOf(`
${selector} {`);
  expect(start, `no rule for ${selector}`).toBeGreaterThanOrEqual(0);
  return sheet.slice(start + 1, sheet.indexOf("}", start) + 1);
}

/** The `rem` a custom property is given in the first place it is declared in `sheet`. */
function remOf(sheet: string, property: string, from = 0): number {
  const match = new RegExp(`${property}:\\s*([\\d.]+)rem`).exec(sheet.slice(from));
  expect(match, `${property} is not declared in rem`).not.toBeNull();
  return Number(match![1]);
}

describe("the header's size", () => {
  it("is taller than the controls it carries, by a gap that is the same above and below", () => {
    const header = remOf(GLOBAL, "--header-height");
    const control = remOf(GLOBAL, "--header-control");

    // Larger than the 3.75rem it was, with room around a control that is itself larger than before.
    expect(header).toBeGreaterThan(3.75);
    expect(control).toBeGreaterThan(2.25);
    expect(header).toBeGreaterThan(control * 1.5);
    expect(GLOBAL).toContain(
      "--header-gap: calc((var(--header-height) - var(--header-control)) / 2);",
    );
  });

  it("gives the search, the sources button, the switch and every link one height", () => {
    expect(ruleIn(GLOBAL, ".page-search")).toContain("height: var(--header-control)");
    expect(ruleIn(GLOBAL, ".knowledge__trigger")).toContain("height: var(--header-control)");
    expect(ruleIn(GLOBAL, ".knowledge__trigger")).toContain("width: var(--header-control)");
    expect(ruleIn(GLOBAL, ".app-nav__link")).toContain("min-height: var(--header-control)");
    expect(ruleIn(TOGGLE, ".theme-toggle")).toContain("--toggle-height: var(--header-control)");
  });

  it("hangs the menus from the header's lower edge, not from the control that opened them", () => {
    // The first `.app-nav__submenu {` in the sheet is the list-style rule it shares with the links'
    // list; the one that places it is the one that says `position: absolute`.
    const floating = /\.app-nav__submenu \{\s*position: absolute;[^}]*\}/.exec(GLOBAL)?.[0] ?? "";

    expect(floating).toContain("var(--header-gap)");
    // The sources button is on the first row when the header has two, so it has a distance of its own.
    expect(ruleIn(GLOBAL, ".knowledge__panel")).toContain("var(--header-tools-gap)");
    expect(GLOBAL).toContain("--header-tools-gap: var(--header-gap);");
  });

  it("states the height of its two rows when the window is too narrow for one", () => {
    const query = GLOBAL.indexOf("@media (max-width: 66rem) {\n  :root {");
    expect(query, "no two-row layout").toBeGreaterThanOrEqual(0);

    const twoRows = remOf(GLOBAL, "--header-height", query);
    const oneRow = remOf(GLOBAL, "--header-height");
    // Two rows of controls and what is between them, which is more than one row and less than two.
    expect(twoRows).toBeGreaterThan(oneRow);
    expect(twoRows).toBeLessThan(oneRow * 2);
    expect(GLOBAL.slice(query, query + 900)).toMatch(/\.app-nav \{\s*order: 3;\s*flex: 1 1 100%;/);
  });

  it("lets the search give way before anything folds, and the links keep the room they need", () => {
    const search = ruleIn(GLOBAL, ".page-search");
    // A small basis is what keeps the row on one line: lines are broken from the bases.
    expect(search).toMatch(/flex: 1 1 9rem;/);
    expect(search).toContain("min-width: 9rem");
    expect(search).toContain("max-width: 19rem");
    expect(ruleIn(GLOBAL, ".app-nav")).toContain("flex: 0 1 auto");
  });
});

describe("a link keeps its width", () => {
  it("is drawn in one weight whether or not it is the active one", () => {
    const active = ruleIn(GLOBAL, ".app-nav__link--active,\n.app-nav__link--active:hover");

    expect(active).toContain("background-color: var(--color-accent)");
    expect(active).not.toContain("font-weight");
    expect(ruleIn(GLOBAL, ".app-nav__link")).toContain("font-weight: 600");
  });
});

describe("the menu fades out as well as in", () => {
  it("holds nothing after its entrance, so the way out can start from what is shown", () => {
    for (const selector of [
      ".app-nav__submenu:not([hidden])",
      ".app-nav__submenu:not([hidden]) > .app-nav__item",
    ]) {
      const animation = /animation: ([^;]+);/.exec(ruleIn(GLOBAL, selector))?.[1] ?? "";
      expect(animation, selector).toMatch(/\bbackwards$/);
    }
  });

  it("stays in the layout while it fades, and is out of reach of everything", () => {
    const closed = ruleIn(GLOBAL, ".app-nav__submenu[hidden]");

    expect(closed).toContain("display: block");
    expect(closed).toContain("visibility: hidden");
    expect(closed).toContain("pointer-events: none");
    expect(closed).toMatch(/transition:[^;]*opacity[^;]*transform[^;]*visibility/);
  });

  it("takes no room in the flow where the menu is not floating", () => {
    const narrow = GLOBAL.indexOf("@media (max-width: 52rem) {\n  .app-shell__header {");
    expect(narrow).toBeGreaterThanOrEqual(0);
    expect(GLOBAL.slice(narrow, narrow + 1400)).toMatch(
      /\.app-nav__submenu\[hidden\] \{\s*display: none;/,
    );
  });
});

describe("the motion every page shares (motion.css)", () => {
  it("loops nothing", () => {
    expect(MOTION).not.toMatch(/\binfinite\b/);
  });

  it("only ever plays an entrance: every animation holds its first frame and nothing after", () => {
    const animations = [...MOTION.matchAll(/^\s*animation: ([^;]+);/gm)].map((m) => m[1]!.trim());

    expect(animations.length).toBeGreaterThan(5);
    for (const animation of animations) {
      // `none !important` is the rule that takes every entrance away while the arrows of a record
      // step through a list (`data-record-paging`): the opposite of an animation, not one.
      const stopped = animation.replace(/\s*!important$/, "") === "none";
      expect(stopped || /\bbackwards\b/.test(animation), animation).toBe(true);
      expect(animation, animation).not.toMatch(/\b(?:forwards|both|alternate)\b/);
    }
  });

  it("moves nothing but opacity and transform", () => {
    const keyframes = [...MOTION.matchAll(/@keyframes [\w-]+ \{([\s\S]*?)\n\}/g)].map((m) => m[1]!);

    expect(keyframes.length).toBeGreaterThan(3);
    for (const body of keyframes) {
      const properties = [...body.matchAll(/^\s+([a-z-]+):/gm)].map((m) => m[1]);
      for (const property of properties) {
        expect(["opacity", "transform"], body).toContain(property);
      }
    }
  });

  it("settles a page in from above, so the bottom of the document never moves", () => {
    const settle = /@keyframes app-settle-in \{([\s\S]*?)\n\}/.exec(MOTION)?.[1] ?? "";

    expect(settle).toMatch(/translateY\(-/);
    expect(settle).not.toMatch(/translateY\((?!-)[\d.]/);
  });

  it("leaves the AI page to the motion of its own", () => {
    const selectors = [...MOTION.matchAll(/^(\.app-shell__content[^{]+)\{/gm)].map((m) => m[1]!);

    expect(selectors.length).toBeGreaterThan(3);
    for (const selector of selectors) {
      expect(selector, selector).toContain(":not(.page--ai)");
    }
  });

  it("is loaded after the pages' sheets and before the theme's", () => {
    const main = readFileSync(join(HERE, "..", "src", "main.tsx"), "utf8");
    const sheets = [...main.matchAll(/import "@\/styles\/([\w-]+\.css)";/g)].map((m) => m[1]);

    expect(sheets).toContain("motion.css");
    expect(sheets.indexOf("motion.css")).toBeGreaterThan(sheets.indexOf("global.css"));
    expect(sheets.indexOf("motion.css")).toBeGreaterThan(sheets.indexOf("dashboards.css"));
    expect(sheets.indexOf("motion.css")).toBeLessThan(sheets.indexOf("theme-dark.css"));
  });
});

describe("a click on the Cloud Statistics link, whichever of its pages it leads to", () => {
  const GROUP = /סטטיסטיקות הענן/;

  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(jsonResponse({}))),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("draws the group's link afresh when the page within the group changes, which is what plays its arrival", async () => {
    // The link is the active one on both pages, so nothing about it would change - a new element is
    // what makes its arrival play again.
    const user = userEvent.setup();
    renderWithProviders(<AppNav />, { route: "/statistics/changes" });
    const before = screen.getByRole("button", { name: GROUP });

    await user.click(screen.getByRole("link", { name: "טיקטים" }));

    const after = screen.getByRole("button", { name: GROUP });
    expect(after).not.toBe(before);
    expect(after.className).toContain("app-nav__link--active");
  });

  it("leaves it alone when the reader opens and closes the menu on the same page", async () => {
    const user = userEvent.setup();
    renderWithProviders(<AppNav />, { route: "/statistics/changes" });
    const before = screen.getByRole("button", { name: GROUP });

    await user.click(before);
    await user.click(before);

    expect(screen.getByRole("button", { name: GROUP })).toBe(before);
  });
});

describe("where a page opens", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Promise.resolve(jsonResponse({}))),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  function Back() {
    const navigate = useNavigate();
    return (
      <button type="button" onClick={() => navigate(-1)}>
        back
      </button>
    );
  }

  function renderShell() {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    return render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/one"]}>
          <Routes>
            <Route element={<AppShell />}>
              <Route
                path="/one"
                element={
                  <main>
                    <Link to="/two">to two</Link>
                    <Link to="/one?range=last-week">same page, new range</Link>
                  </main>
                }
              />
              <Route
                path="/two"
                element={
                  <main>
                    <Back />
                  </main>
                }
              />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  // jsdom lays nothing out and has no scrolling element, so the page's scroll position is stood in
  // for by a number on the root element, which is what the shell reads and writes.
  let position = 0;
  const scroller = {
    get scrollTop() {
      return position;
    },
    set scrollTop(value: number) {
      position = value;
    },
  };

  beforeEach(() => {
    position = 0;
    Object.defineProperty(document, "scrollingElement", { configurable: true, value: scroller });
  });

  afterEach(() => {
    Reflect.deleteProperty(document, "scrollingElement");
  });

  it("is its top when the reader chooses another page", async () => {
    const user = userEvent.setup();
    renderShell();
    scroller.scrollTop = 420;
    expect(scroller.scrollTop).toBe(420);

    await user.click(screen.getByRole("link", { name: "to two" }));

    expect(scroller.scrollTop).toBe(0);
  });

  it("is where the reader was when the same page is asked for something else", async () => {
    const user = userEvent.setup();
    renderShell();
    scroller.scrollTop = 420;

    await user.click(screen.getByRole("link", { name: "same page, new range" }));

    expect(scroller.scrollTop).toBe(420);
  });

  it("is left to the browser on Back", async () => {
    const user = userEvent.setup();
    renderShell();
    await user.click(screen.getByRole("link", { name: "to two" }));
    scroller.scrollTop = 420;

    await user.click(screen.getByRole("button", { name: "back" }));

    expect(scroller.scrollTop).toBe(420);
  });
});
