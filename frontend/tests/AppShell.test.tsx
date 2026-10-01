/**
 * The shared shell, its navigation, and what it must not disturb.
 *
 * Wrapping an accepted page is the regression-sensitive part of this phase, so
 * a good share of these assert that Phase 11 came through unchanged: one main
 * landmark, the chat still there, no time filter bolted onto the assistant.
 *
 * The other theme is truthfulness. Navigation that shows six product areas
 * when one is built is only acceptable while it says so, and a placeholder
 * that fetched anything would be the beginning of a fake dashboard.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { NAV_ROUTES, routableRoutes } from "@/navigation/routes";
import { ComingSoonPage } from "@/pages/ComingSoonPage";

import { jsonResponse, renderWithProviders } from "./testUtils";

const HEALTH = {
  status: "ok",
  service: "cloudvision-api",
  database: "ok",
  environment: "development",
  version: "0.1.0",
};

const UI_CONFIG = { timezone: "Asia/Jerusalem" };

/**
 * Open the Cloud Statistics menu.
 *
 * Needed between navigations because the menu now closes when a destination is
 * chosen, which is the point of it: it used to follow the reader onto the page
 * they had just picked and sit over its content.
 */
async function openStatistics(user: ReturnType<typeof userEvent.setup>) {
  const nav = screen.getByRole("navigation", { name: "ניווט ראשי" });
  const toggle = within(nav).getByRole("button", { name: /סטטיסטיקות הענן/ });
  if (toggle.getAttribute("aria-expanded") === "false") {
    await user.click(toggle);
  }
}

/** Answers whichever endpoint the shell happens to call. */
function routeFetch(url: unknown) {
  const path = String(url);
  if (path.includes("/ui-config")) {
    return Promise.resolve(jsonResponse(UI_CONFIG));
  }
  if (path.includes("/health")) {
    return Promise.resolve(jsonResponse(HEALTH));
  }
  return Promise.resolve(jsonResponse({}));
}

describe("application shell", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(routeFetch));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("chrome", () => {
    it("renders one RTL shell around the routed page", async () => {
      renderWithProviders(<App />);

      const banner = await screen.findByRole("banner", { name: "כותרת CloudVision" });
      expect(banner).toBeInTheDocument();
      expect(within(banner).getByText("CloudVision")).toBeInTheDocument();
    });

    it("gives the document exactly one main landmark", async () => {
      // The shell contributes chrome; the page contributes its main. Two mains
      // would be invalid and would break every Phase 11 query for "the" main.
      renderWithProviders(<App />);

      await screen.findByRole("banner", { name: "כותרת CloudVision" });
      expect(screen.getAllByRole("main")).toHaveLength(1);
    });

    it("marks the shell as Hebrew and right-to-left", async () => {
      renderWithProviders(<App />);

      const banner = await screen.findByRole("banner", { name: "כותרת CloudVision" });
      const shell = banner.closest(".app-shell");
      expect(shell).toHaveAttribute("dir", "rtl");
      expect(shell).toHaveAttribute("lang", "he");
    });
  });

  describe("navigation", () => {
    it("exposes a navigation landmark", async () => {
      renderWithProviders(<App />);
      expect(await screen.findByRole("navigation", { name: "ניווט ראשי" })).toBeInTheDocument();
    });

    it("shows every top-level product area", async () => {
      renderWithProviders(<App />);
      await screen.findByRole("navigation");

      // Scoped to the navigation. `AI` is now both a nav label and the AI
      // page's own heading, and an unscoped text query matches both - which
      // says nothing about whether the navigation offers the destination.
      const nav = within(screen.getByRole("navigation"));
      for (const route of NAV_ROUTES) {
        expect(nav.getByText(route.label)).toBeInTheDocument();
      }
    });

    it("exposes the four Cloud Statistics destinations", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />);

      await user.click(await screen.findByRole("button", { name: /סטטיסטיקות הענן/ }));

      // Scoped to the navigation landmark: the Change page's own heading is
      // now "פעילויות" too, so a document-wide search matches twice.
      // Exact names, not substrings: "תיאום פעילויות" contains "פעילויות",
      // so a regex matches two different destinations.
      const nav = screen.getByRole("navigation", { name: "ניווט ראשי" });
      for (const label of ["פעילויות", "תקלות", "בקשות", "טיקטים"]) {
        expect(within(nav).getByRole("link", { name: label })).toBeInTheDocument();
      }
    });

    it("keeps the submenu collapsed until it is opened", async () => {
      renderWithProviders(<App />);

      const toggle = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
      expect(toggle).toHaveAttribute("aria-expanded", "false");
      const nav = screen.getByRole("navigation", { name: "ניווט ראשי" });
      expect(within(nav).queryByRole("link", { name: "פעילויות" })).not.toBeInTheDocument();
    });

    it("opens the submenu from the keyboard", async () => {
      // A hover-only menu would be unreachable this way, which is why the
      // disclosure is a real button.
      const user = userEvent.setup();
      renderWithProviders(<App />);

      const toggle = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
      toggle.focus();
      await user.keyboard("{Enter}");

      expect(toggle).toHaveAttribute("aria-expanded", "true");
      expect(
        within(screen.getByRole("navigation", { name: "ניווט ראשי" })).getByRole("link", {
          name: "פעילויות",
        }),
      ).toBeInTheDocument();
    });

    it("marks the current route as active", async () => {
      renderWithProviders(<App />);

      const link = await screen.findByRole("link", { name: "AI" });
      await waitFor(() => expect(link.className).toContain("app-nav__link--active"));
    });

    it("moves between pages without a full reload", async () => {
      const user = userEvent.setup();
      renderWithProviders(<App />);

      await user.click(await screen.findByRole("link", { name: /הפרויקט הגדול/ }));

      // Client-side routing: the shell survives, only the page changed.
      expect(screen.getByRole("banner", { name: "כותרת CloudVision" })).toBeInTheDocument();
      expect(await screen.findByRole("heading", { name: "הפרויקט הגדול" })).toBeInTheDocument();
    });

    it("opens the submenu automatically on a deep link into it", async () => {
      renderWithProviders(<App />, { route: "/statistics/incidents" });

      const toggle = await screen.findByRole("button", { name: /סטטיסטיקות הענן/ });
      expect(toggle).toHaveAttribute("aria-expanded", "true");
    });
  });

  describe("future destinations are truthful", () => {
    /*
     * Phase 20 built DCI, the last destination still waiting for its phase, so
     * no route in the navigation resolves to the placeholder any more. The
     * contract has not changed - a placeholder names what it stands in for,
     * fetches nothing and shows no figure - and is now checked on the
     * placeholder itself. It was demonstrated on Cloud Teams, Big Project,
     * Activity Coordination and DCI in turn; each became a real page.
     */
    it("builds every destination the navigation offers", () => {
      const unbuilt = routableRoutes().filter((route) => !route.implemented);

      expect(unbuilt.map((route) => route.path)).toEqual([]);
    });

    it("names the phase that owns a destination it stands in for", () => {
      // The phase comes from the same route metadata the navigation reads.
      // Cloud Teams is real, but team management itself still belongs to 21.
      renderWithProviders(<ComingSoonPage />, { route: "/teams" });

      expect(screen.getByRole("heading", { name: "צוותי הענן" })).toBeInTheDocument();
      expect(screen.getByText(/שלב 21/)).toBeInTheDocument();
    });

    it("says only that a page it cannot name is not built", () => {
      renderWithProviders(<ComingSoonPage />, { route: "/not-a-destination" });

      expect(screen.getByRole("heading", { name: "עמוד זה" })).toBeInTheDocument();
      expect(screen.getByText("העמוד טרם נבנה.")).toBeInTheDocument();
    });

    it("fetches nothing for a placeholder page", () => {
      // A placeholder that called an API would be the first step towards a
      // dashboard that looks built.
      renderWithProviders(<ComingSoonPage />, { route: "/teams" });

      expect(vi.mocked(fetch)).not.toHaveBeenCalled();
    });

    it("renders no metrics or figures", () => {
      renderWithProviders(<ComingSoonPage />, { route: "/teams" });

      const main = screen.getByRole("main");
      // Nothing that could be mistaken for data: no table, no chart region.
      expect(within(main).queryByRole("table")).not.toBeInTheDocument();
      expect(within(main).queryByRole("figure")).not.toBeInTheDocument();
    });

    it("marks no destination as planned once every page is built", async () => {
      renderWithProviders(<App />);

      const nav = await screen.findByRole("navigation", { name: "ניווט ראשי" });
      expect(within(nav).getByRole("link", { name: /^DCI/ }).className).not.toContain(
        "app-nav__link--planned",
      );
      expect(nav.querySelector(".app-nav__link--planned")).toBeNull();
    });
  });

  describe("routing policy", () => {
    it("sends the root to AI/Home", async () => {
      renderWithProviders(<App />, { route: "/" });

      expect(await screen.findByLabelText("שאלה לעוזר")).toBeInTheDocument();
    });

    it("renders the not-found page inside the shell", async () => {
      // Still wrapped, so the navigation is there to leave by rather than a
      // bare page with no way back.
      renderWithProviders(<App />, { route: "/no-such-page" });

      expect(await screen.findByRole("banner", { name: "כותרת CloudVision" })).toBeInTheDocument();
      expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument();
    });

    it("keeps the Phase 01 system view reachable", async () => {
      renderWithProviders(<App />, { route: "/system" });

      expect(await screen.findByText("Cloud Operations Intelligence")).toBeInTheDocument();
    });
  });

  describe("time filter placement", () => {
    it("mounts the filter on a dashboard route", async () => {
      renderWithProviders(<App />, { route: "/statistics/changes" });

      expect(await screen.findByRole("region", { name: "מסנן טווח זמן" })).toBeInTheDocument();
    });

    it("does not mount it on AI/Home", async () => {
      // The assistant has its own per-turn timezone contract. A dashboard
      // control above the chat would imply it filters the conversation.
      renderWithProviders(<App />, { route: "/ai" });

      await screen.findByLabelText("שאלה לעוזר");
      expect(screen.queryByRole("combobox", { name: "טווח זמן" })).not.toBeInTheDocument();
    });

    it("does not mount it on Activity Coordination", async () => {
      // Phase 18 owns that page's week navigation; two time controls would
      // compete.
      renderWithProviders(<App />, { route: "/coordination" });

      await screen.findByRole("heading", { name: "תיאום פעילויות" });
      expect(screen.queryByRole("combobox", { name: "טווח זמן" })).not.toBeInTheDocument();
    });
  });

  describe("filter state across navigation", () => {
    it("keeps the selection when moving between dashboards", async () => {
      // The provider is mounted by the shell, not by a page, so moving from
      // one dashboard to another must not silently reset the window every
      // number on the page depends on. Converting that architectural
      // assumption into evidence.
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: "/statistics/changes" });

      const filter = await screen.findByLabelText("טווח זמן");
      await user.selectOptions(filter, "yesterday");
      // The Change page keeps its range in the URL, so the selection lands
      // after a navigation rather than synchronously.
      await waitFor(() => expect(screen.getByLabelText("טווח זמן")).toHaveValue("yesterday"));

      await openStatistics(user);
      await user.click(
        within(screen.getByRole("navigation", { name: "ניווט ראשי" })).getByRole("link", {
          name: "טיקטים",
        }),
      );
      await screen.findByLabelText("טווח זמן");
      // The Change page canonicalises a bare path to the shared selection, so
      // the value settles a navigation later than the element appears.
      await waitFor(() => expect(screen.getByLabelText("טווח זמן")).toHaveValue("yesterday"));

      await openStatistics(user);
      await user.click(
        within(screen.getByRole("navigation", { name: "ניווט ראשי" })).getByRole("link", {
          name: "פעילויות",
        }),
      );
      await screen.findByLabelText("טווח זמן");
      // The Change page canonicalises a bare path to the shared selection, so
      // the value settles a navigation later than the element appears.
      await waitFor(() => expect(screen.getByLabelText("טווח זמן")).toHaveValue("yesterday"));
    });

    it("keeps the selection across a page with no filter", async () => {
      // AI/Home does not mount the control. Passing through it must not
      // discard what a dashboard was showing.
      const user = userEvent.setup();
      renderWithProviders(<App />, { route: "/statistics/changes" });

      await user.selectOptions(await screen.findByLabelText("טווח זמן"), "today");
      await waitFor(() => expect(screen.getByLabelText("טווח זמן")).toHaveValue("today"));

      await user.click(screen.getByRole("link", { name: "AI" }));
      await screen.findByLabelText("שאלה לעוזר");
      expect(screen.queryByLabelText("טווח זמן")).not.toBeInTheDocument();

      // The menu closes when a destination is chosen, so it has to be opened
      // again to choose the next one.
      await openStatistics(user);
      await user.click(
        within(screen.getByRole("navigation", { name: "ניווט ראשי" })).getByRole("link", {
          name: "פעילויות",
        }),
      );
      await screen.findByLabelText("טווח זמן");
      await waitFor(() => expect(screen.getByLabelText("טווח זמן")).toHaveValue("today"));
    });
  });

  describe("Phase 11 survives the wrapping", () => {
    it("still renders the assistant composer and empty state", async () => {
      renderWithProviders(<App />, { route: "/ai" });

      expect(await screen.findByLabelText("שאלה לעוזר")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "שלח" })).toBeInTheDocument();
      // The hero is the empty state now: what the assistant is, and four
      // ways to start. The composer and its send button are unchanged.
      expect(screen.getByRole("heading", { name: /AI/, level: 1 })).toBeInTheDocument();
    });

    it("keeps the AI page's own RTL main landmark", async () => {
      renderWithProviders(<App />, { route: "/ai" });

      const main = await screen.findByRole("main");
      expect(main).toHaveAttribute("dir", "rtl");
      expect(main).toHaveAttribute("lang", "he");
      expect(main.className).toContain("page--ai");
    });

    it("sends no assistant request merely by rendering the shell", async () => {
      renderWithProviders(<App />, { route: "/ai" });

      await screen.findByLabelText("שאלה לעוזר");
      const called = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
      expect(called.some((url) => url.includes("/ai/chat"))).toBe(false);
    });
  });
});
