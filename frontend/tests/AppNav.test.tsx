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
    renderWithProviders(<App />, { route: "/statistics/changes/today" });

    expect(await screen.findByRole("button", { name: /סטטיסטיקות הענן/ })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("closes when the parent is clicked, while staying on the page", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes/today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    await user.click(button);

    expect(button).toHaveAttribute("aria-expanded", "false");
    // The page underneath is untouched: this is a disclosure, not a link.
    expect(screen.getByRole("heading", { name: "פעילויות", level: 1 })).toBeVisible();
  });

  it("reopens on a second click", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes/today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    await user.click(button);
    await user.click(button);

    expect(button).toHaveAttribute("aria-expanded", "true");
  });

  it("keeps the group marked active while its menu is closed", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes/today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    await user.click(button);

    // "Where am I" and "is the list showing" are different questions.
    expect(button.className).toContain("app-nav__link--active");
  });

  it("hides the submenu items when closed", async () => {
    const user = userEvent.setup();
    renderWithProviders(<App />, { route: "/statistics/changes/today" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    const panel = document.getElementById(button.getAttribute("aria-controls") ?? "");
    expect(panel).not.toBeNull();

    await user.click(button);

    expect(panel).toHaveAttribute("hidden");
  });

  it("recognises a nested range route as the Change section", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes/last-month" });

    const button = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
    // The range lives in the path now, so prefix matching is what keeps the
    // group highlighted on `/statistics/changes/<anything>`.
    expect(button.className).toContain("app-nav__link--active");

    const panel = document.getElementById(button.getAttribute("aria-controls") ?? "");
    const link = within(panel as HTMLElement).getByRole("link", { name: "פעילויות" });
    expect(link.className).toContain("app-nav__link--active");
  });
});

describe("Navigation labels", () => {
  it("uses the current product wording", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes/today" });

    const nav = await screen.findByRole("navigation", { name: "ניווט ראשי" });
    // `incident` is a customer ticket and `problem` is an internal fault;
    // the two labels were on the wrong destinations until Phase 15.1.
    for (const label of ["סטטיסטיקות הענן", "פעילויות", "טיקטים", "תקלות", "לצוותי הענן"]) {
      expect(within(nav).getByText(label)).toBeVisible();
    }
  });

  it("no longer shows the superseded wording", async () => {
    renderWithProviders(<App />, { route: "/statistics/changes/today" });

    const nav = await screen.findByRole("navigation", { name: "ניווט ראשי" });
    for (const old of ["סטטיסטיקות ענן", "פעילויות שינוי", "תקלות וקריאות", "בעיות", "צוותי ענן"]) {
      expect(within(nav).queryByText(old)).toBeNull();
    }
  });
});
