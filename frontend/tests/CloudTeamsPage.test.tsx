import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { NAV_ROUTES } from "@/navigation/routes";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * Where knowledge management lives, and what the page is honest about.
 *
 * It belongs under Cloud Teams rather than in a navigation item of its own:
 * customers, systems and service knowledge are what the cloud teams maintain,
 * and a second top-level entry would put the team's own data somewhere other
 * than the team's own page.
 *
 * The page also has to stay truthful about what it does *not* have. Team and
 * organisation management - people, roles, rosters - is still Phase 21. A
 * visitor who found one working section and concluded the rest worked too
 * would have been misled by the page rather than by anything they assumed.
 */

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
    const url = String(input);
    if (url.includes("/knowledge/customers")) {
      return jsonResponse({ customers: [], total: 0 });
    }
    if (url.includes("/knowledge/systems")) {
      return jsonResponse({ systems: [] });
    }
    if (url.includes("/knowledge/services")) {
      return jsonResponse({ services: [], total: 0 });
    }
    if (url.includes("/knowledge/documents")) {
      return jsonResponse({ documents: [], total: 0 });
    }
    return jsonResponse({});
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("the Cloud Teams page", () => {
  it("carries the knowledge-management section", async () => {
    renderWithProviders(<App />, { route: "/teams" });

    expect(await screen.findByRole("heading", { name: "ניהול ידע" })).toBeInTheDocument();
  });

  it("is reached from the existing Cloud Teams nav item", () => {
    renderWithProviders(<App />, { route: "/teams" });

    // The visible name changed; the route it names did not.
    expect(screen.getByRole("link", { name: "צוותי הענן" })).toHaveAttribute("href", "/teams");
  });

  it("adds no navigation item of its own", () => {
    /**
     * The section is a place inside a page, not a destination. Four items in
     * the nav for four tabs would be four places to look for one thing.
     */
    const labels = NAV_ROUTES.map((route) => route.label);

    expect(labels).not.toContain("ניהול ידע");
    expect(NAV_ROUTES).toHaveLength(6);
  });

  it("says team management itself is not built yet", () => {
    renderWithProviders(<App />, { route: "/teams" });

    expect(screen.getByText(/ייבנה בשלב 21/)).toBeInTheDocument();
  });

  it("no longer renders the placeholder", () => {
    /** The destination is real now, so the "coming soon" copy must be gone. */
    renderWithProviders(<App />, { route: "/teams" });

    expect(screen.queryByText(/העמוד ייפתח בשלב/)).not.toBeInTheDocument();
  });

  it("puts knowledge management below the page heading", async () => {
    /** "Toward the bottom of the page", asserted as document order. */
    renderWithProviders(<App />, { route: "/teams" });
    const title = screen.getByRole("heading", { name: "צוותי הענן" });
    const section = await screen.findByRole("heading", { name: "ניהול ידע" });

    expect(title.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
