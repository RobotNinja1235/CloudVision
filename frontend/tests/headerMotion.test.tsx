/**
 * What the header does when you use it, and what it no longer asks of you.
 *
 * The motion is CSS, jsdom does not load the stylesheet, and nothing here can
 * watch an animation play - that is checked in a real browser. What can be
 * pinned is the part that went wrong before and the part the product's owner
 * asked to keep:
 *
 * - **There is no switch.** The animations used to be gated by the operating
 *   system's "reduce motion" setting, which a Windows machine with animations
 *   turned off reports to every browser, so a switch was added to get past it.
 *   The owner did not want a switch; they wanted the animations to simply run.
 *   Nothing in the markup, the scripts or the stylesheet may make the motion
 *   depend on a setting again.
 * - **The links' motion is not driven by script.** The earlier highlight, pill
 *   and ripple were measured and moved by code; the replacement is CSS, so there
 *   is nothing in the markup for script to move.
 * - **The "סטטיסטיקות הענן" dropdown keeps its entrance.** It is the part of the
 *   header the owner asked to keep exactly as it is.
 */

import { fireEvent, screen } from "@testing-library/react";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { AppNav } from "@/layout/AppNav";

import { renderWithProviders } from "./testUtils";

const HERE = dirname(fileURLToPath(import.meta.url));
const SRC = join(HERE, "..", "src");
const STYLESHEET = readFileSync(join(SRC, "styles", "global.css"), "utf8");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((entry) => {
    const full = join(dir, entry);
    return statSync(full).isDirectory() ? sources(full) : [full];
  });
}

/** The CSS rule whose selector is exactly `selector`, as its declaration block. */
function ruleFor(selector: string): string {
  const start = STYLESHEET.indexOf(`${selector} {`);
  expect(start, `no rule for ${selector}`).toBeGreaterThanOrEqual(0);
  return STYLESHEET.slice(start, STYLESHEET.indexOf("}", start) + 1);
}

describe("the header offers no switch for motion", () => {
  it("has no animation button", async () => {
    const { App } = await import("@/App");
    renderWithProviders(<App />, { route: "/ai" });

    await screen.findByRole("navigation", { name: "ניווט ראשי" });

    expect(screen.queryByRole("button", { name: /אנימציות/ })).toBeNull();
    expect(document.documentElement.dataset.motion).toBeUndefined();
    // The first import of the whole application is a cold transform of every page. It took
    // longer than vitest's default five seconds once, on a machine that was busy with
    // something else; what it asserts has nothing to do with speed.
  }, 60_000);

  it("never makes the product's motion depend on the system's setting", () => {
    const offenders = sources(SRC)
      .filter((path) => /\.(css|ts|tsx)$/.test(path))
      .filter((path) =>
        /prefers-reduced-motion|data-motion|matchMedia/.test(readFileSync(path, "utf8")),
      )
      .map((path) => path.slice(SRC.length + 1));

    expect(offenders, `these make motion conditional:\n${offenders.join("\n")}`).toEqual([]);
  });
});

describe("the links' motion is CSS", () => {
  it("draws no decoration for script to move", () => {
    const { container } = renderWithProviders(<AppNav />, { route: "/ai" });

    expect(container.querySelector(".app-nav__glide, .app-nav__pill")).toBeNull();
  });

  it("makes no ripple when a link is pressed", () => {
    const { container } = renderWithProviders(<AppNav />, { route: "/ai" });

    fireEvent(
      screen.getByRole("link", { name: "AI" }),
      new MouseEvent("pointerdown", { bubbles: true, button: 0, clientX: 10, clientY: 10 }),
    );

    expect(container.querySelector(".app-nav__ripple")).toBeNull();
  });

  it("plays when a link becomes the active one", () => {
    expect(ruleFor(".app-nav__list > .app-nav__item > .app-nav__link--active")).toContain(
      "animation: app-nav-arrive",
    );
  });

  it("answers the pointer with an underline that grows from the middle", () => {
    const base = ruleFor(".app-nav__list > .app-nav__item > .app-nav__link::after");
    expect(base).toContain("transform: scaleX(0)");
    expect(ruleFor(".app-nav__list > .app-nav__item > .app-nav__link:hover::after")).toContain(
      "transform: scaleX(1)",
    );
  });

  it("keeps the active pill solid while the pointer is still on it", () => {
    // Clicking a link leaves the pointer on it. The hover wash is the more
    // specific rule, so the pill needs its own hover selector or it turns into
    // that wash at the very moment the arrival animation is meant to land on it.
    expect(STYLESHEET).toMatch(
      /\.app-nav__link--active,\s*\.app-nav__link--active:hover \{\s*background-color: var\(--color-accent\);/,
    );
  });

  it("keeps a press able to win over a hover", () => {
    // Both apply to a link under a pressed button, and the more specific hover
    // rule would otherwise leave the press with no effect.
    expect(ruleFor(".app-nav__list > .app-nav__item > .app-nav__link:active")).toContain(
      "scale(0.95)",
    );
  });
});

describe("the dropdown keeps its entrance", () => {
  it("drops in while it is showing, and its rows follow one after another", () => {
    expect(STYLESHEET).toContain("@keyframes app-nav-drop");
    expect(STYLESHEET).toContain("@keyframes app-nav-row");
    expect(ruleFor(".app-nav__submenu:not([hidden])")).toContain("animation: app-nav-drop");
    expect(ruleFor(".app-nav__submenu:not([hidden]) > .app-nav__item")).toContain(
      "animation: app-nav-row",
    );
  });

  it("turns its chevron when it opens", () => {
    expect(ruleFor('.app-nav__group-toggle[aria-expanded="true"] .app-nav__chevron')).toContain(
      "rotate(180deg)",
    );
  });
});
