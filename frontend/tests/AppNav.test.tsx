/**
 * The Cloud Statistics disclosure.
 *
 * Its bug was invisible in a screenshot and obvious in use: the menu was held
 * open by `open || activeChild`, so on any page beneath it the toggle flipped
 * a state that the disjunction immediately overrode. The button appeared to do
 * nothing.
 *
 * Two separate facts are being tested here - which route is active, and
 * whether the user wants the list showing - because conflating them is what
 * caused it.
 */

import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { NAV_ROUTES } from "@/navigation/routes";

import { jsonResponse, renderWithProviders } from "./testUtils";

beforeEach(() => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/ui-config")) {
        return jsonResponse({ timezone: "Asia/Jerusalem", servicenow_base_url: null });
      }
      if (url.includes("/changes/teams")) return jsonResponse({ teams: [] });
      return jsonResponse({});
    }),
  );
});

afterEach(() => vi.unstubAllGlobals());

describe("Cloud Statistics menu", () => {
  it("starts open on a child route, so a deep link is not a dead end", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    expect(await screen.findByRole("button", { name: /סטטיסטיקות הענן/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("closes when the parent is clicked, while staying on the page", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    await user.click(button);

    expect(button).toHaveAttribute("aria-expanded", "false");
    // The page underneath is untouched: this is a disclosure, not a link.
    expect(screen.getByRole("heading", { name: "פעילויות", level: 1 })).toBeVisible();
  });

  it("reopens on a second click", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    await user.click(button);
    await user.click(button);

    expect(button).toHaveAttribute("aria-expanded", "true");
  });

  it("keeps the group marked active while its menu is closed", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    await user.click(button);

    // "Where am I" and "is the list showing" are different questions.
    expect(button.className).toContain("app-nav__link--active");
  });

  it("hides the submenu items when closed", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    const panel = document.getElementById(button.getAttribute("aria-controls") ?? "");
    expect(panel).not.toBeNull();

    await user.click(button);

    expect(panel).toHaveAttribute("hidden");
  });

  it("recognises the Change dashboard's old range address as the Change section", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes/last-month" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    // The old address redirects to `?range=`; prefix matching keeps the group highlighted on the
    // way, and the redirect keeps it there.
    expect(button.className).toContain("app-nav__link--active");

    const panel = document.getElementById(button.getAttribute("aria-controls") ?? "");
    const link = within(panel as HTMLElement).getByRole("link", { name: "פעילויות" });
    expect(link.className).toContain("app-nav__link--active");
  });
});

describe("Navigation labels", () => {
  it("uses the current product wording", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const nav = await screen.findByRole("navigation", { name: "ניווט ראשי" });
    // `incident` is a customer's ticket - טיקטים - and `problem` is a fault -
    // תקלות, the owner's word for it since the Problem dashboard was renamed.
    for (const label of ["סטטיסטיקות הענן", "פעילויות", "טיקטים", "תקלות"]) {
      expect(within(nav).getByText(label)).toBeVisible();
    }
    expect(within(nav).queryByText("צוותי הענן")).toBeNull();
  });

  it("no longer shows the superseded wording", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const nav = await screen.findByRole("navigation", { name: "ניווט ראשי" });
    for (const old of ["סטטיסטיקות ענן", "פעילויות שינוי", "תקלות וקריאות", "צוותי ענן"]) {
      expect(within(nav).queryByText(old)).toBeNull();
    }
  });

  it("redirects an old Cloud Teams bookmark to the AI page", async () => {
    renderWithProviders(<App />, { route: "/teams" });
    expect(await screen.findByRole("textbox", { name: "שאלה לעוזר" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "צוותי הענן" })).toBeNull();
  });
});

/**
 * How the menu is dismissed.
 *
 * A menu that only its own toggle can close is a menu that follows the reader:
 * it stayed open across the navigation it had just caused and sat over the top
 * of the destination page until they went back and closed it by hand. The
 * three ways out below are the ones a reader will actually try.
 */
describe("dismissing the Cloud Statistics menu", () => {
  /** The trigger, whatever the group's current state. */
  function toggle() {
    return screen.getByRole("button", { name: /סטטיסטיקות הענן/ });
  }

  /** The menu, once the shell has rendered. */
  async function openMenu() {
    await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    return screen.getByRole("navigation", { name: "ניווט ראשי" });
  }

  it("closes when a destination is chosen", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const nav = await openMenu();
    await user.click(within(nav).getByRole("link", { name: "טיקטים" }));

    expect(toggle()).toHaveAttribute("aria-expanded", "false");
  });

  it("closes when the click lands outside it", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    await openMenu();
    await user.click(document.body);

    expect(toggle()).toHaveAttribute("aria-expanded", "false");
  });

  it("stays open while the pointer is inside it", async () => {
    // The boundary is the trigger *and* the panel. A press that lands on the
    // menu's own padding on its way to a link must not dismiss it first.
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const nav = await openMenu();
    const panel = within(nav).getByRole("link", { name: "טיקטים" }).closest("ul");
    await user.pointer({ target: panel as HTMLElement, keys: "[MouseLeft>]" });

    expect(toggle()).toHaveAttribute("aria-expanded", "true");
  });

  it("closes on Escape and gives the trigger back the focus", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    await openMenu();
    await user.keyboard("{Escape}");

    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    // A keyboard user who dismisses a menu should still be standing on the
    // control that opens it.
    expect(toggle()).toHaveFocus();
  });

  it("registers nothing while it is closed", async () => {
    // One effect keyed on the open state, adding exactly one pair of listeners
    // and removing exactly those. A closed menu costs the document nothing.
    const user = userEvent.setup();
    const add = vi.spyOn(document, "addEventListener");
    renderWithProviders(<App />, { route: "/ai" });

    await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    const before = add.mock.calls.filter(([type]) => type === "mousedown").length;
    await user.click(toggle());
    const after = add.mock.calls.filter(([type]) => type === "mousedown").length;

    expect(after - before).toBe(1);
    add.mockRestore();
  });

  it("gives every dashboard entry its own mark", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const nav = await openMenu();

    for (const label of ["פעילויות", "תקלות", "בקשות", "טיקטים"]) {
      const link = within(nav).getByRole("link", { name: label });
      // Drawn, not typed: an emoji would render in the platform's own colour
      // and shape rather than as one of the blue set the header shows.
      expect(link.querySelector("svg.app-nav__icon")).not.toBeNull();
    }
  });

  it("keeps the mark out of the destination's name", async () => {
    // The marks are decoration beside a label that already says where the row
    // goes, so they must not reach the accessible name.
    renderWithProviders(<App />, { route: "/statistics/changes?range=today" });

    const nav = await openMenu();

    expect(within(nav).getByRole("link", { name: "טיקטים" })).toBeVisible();
  });
});

describe("the Sights link", () => {
  /** The config the shell reads, with the Sights address the test is about. */
  function withSights(sights: unknown) {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        jsonResponse(
          String(input).includes("/ui-config")
            ? { timezone: "Asia/Jerusalem", servicenow_base_url: null, sights_url: sights }
            : {},
        ),
      ),
    );
  }

  it("is the last thing in the header, after DCI, and opens its address in a new tab", async () => {
    withSights("https://sights.example.test/watch");
    renderWithProviders(<App />, { route: "/ai" });

    const link = await screen.findByRole("link", { name: /Sights/ });

    expect(link).toHaveAttribute("href", "https://sights.example.test/watch");
    expect(link).toHaveAttribute("target", "_blank");
    expect(link.getAttribute("rel")).toContain("noopener");
    const list = document.querySelector(".app-nav__list") as HTMLElement;
    expect(list.lastElementChild).toContainElement(link);
    expect(list.children[list.children.length - 2]).toHaveTextContent("DCI");
  });

  it("wears a small mark of a link beside its word, drawn and not typed", async () => {
    withSights("https://sights.example.test/watch");
    renderWithProviders(<App />, { route: "/ai" });

    const link = await screen.findByRole("link", { name: /Sights/ });

    expect(link).toHaveTextContent("Sights");
    expect(link.querySelector("svg.app-nav__external")).not.toBeNull();
    // The mark is decoration; what is read out is the word and where it opens.
    expect(link.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
    expect(link).toHaveAccessibleName("Sights (נפתח בלשונית חדשה)");
  });

  it("is not a page of the application: no route, and so no active state", async () => {
    withSights("https://sights.example.test/watch");
    renderWithProviders(<App />, { route: "/ai" });

    const link = await screen.findByRole("link", { name: /Sights/ });

    expect(NAV_ROUTES.some((route) => route.label === "Sights")).toBe(false);
    expect(link.className).not.toContain("app-nav__link--active");
  });

  it.each([null, "", "javascript:alert(1)", "/relative/path", "ftp://example.test"])(
    "is not drawn when its address is %j - there is nowhere to point it",
    async (address) => {
      withSights(address);
      renderWithProviders(<App />, { route: "/ai" });

      await screen.findByRole("link", { name: "DCI" });

      expect(screen.queryByRole("link", { name: /Sights/ })).toBeNull();
    },
  );
});
