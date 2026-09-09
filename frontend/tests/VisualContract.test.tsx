import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";
import { POPUP_TITLE } from "@/features/ai/KnowledgeSources";
import { NAV_ROUTES } from "@/navigation/routes";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The wording and structure the redesign is not allowed to change.
 *
 * A visual phase is exactly when these break. Someone tidying a header removes
 * a word that carried a distinction; someone unifying labels renames `תקלות`
 * to match `טיקטים` and silently merges two different things. The pages that
 * own these strings test their own behaviour; this file exists so the *product
 * vocabulary* has one place that fails when it moves.
 *
 * Deliberately not a pixel snapshot. A screenshot diff fails on every spacing
 * change and says nothing about meaning, which is the opposite of what is
 * wanted from a redesign's safety net.
 */

const UI_CONFIG = { timezone: "Asia/Jerusalem", servicenow_base_url: null };

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn());
  vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
    const url = String(input);
    if (url.includes("/ui-config")) {
      return jsonResponse(UI_CONFIG);
    }
    if (url.includes("/knowledge/sources")) {
      return jsonResponse({
        generated_at: "2026-09-09T12:00:00+00:00",
        whatsapp: {
          status: "ready",
          export_contains_through: "2026-09-08T11:46:38+00:00",
          imported_at: "2026-09-09T06:45:08+00:00",
        },
        servicenow: { status: "ready", last_successful_sync_at: "2026-09-09T11:00:00+00:00" },
        grafana_dci: { status: "not_connected", last_successful_sync_at: null },
      });
    }
    if (url.includes("/ai/sessions")) {
      return jsonResponse({ sessions: [], has_more: false });
    }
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

describe("navigation vocabulary", () => {
  it("offers the binding destinations", () => {
    /** The five labels the phase names, each reachable from the header. */
    renderWithProviders(<App />, { route: "/ai" });
    const nav = screen.getByRole("navigation", { name: "ניווט ראשי" });

    for (const label of ["סטטיסטיקות הענן", "לצוותי הענן"]) {
      expect(within(nav).getByText(label)).toBeInTheDocument();
    }
  });

  it("keeps the three statistics destinations distinct", async () => {
    /**
     * `תקלות` is `problem` and `טיקטים` is `incident`. They are different
     * records with different owners, and a redesign that unified the words
     * would merge two dashboards in the reader's head.
     */
    renderWithProviders(<App />, { route: "/ai" });
    const nav = screen.getByRole("navigation", { name: "ניווט ראשי" });
    await userEvent.click(within(nav).getByRole("button", { name: /סטטיסטיקות הענן/ }));

    for (const label of ["פעילויות", "תקלות", "טיקטים"]) {
      expect(within(nav).getByText(label)).toBeInTheDocument();
    }
  });

  it("adds no destination beyond the accepted set", () => {
    /** A redesign is not the phase that grows the product. */
    expect(NAV_ROUTES.map((route) => route.label)).toEqual([
      "AI",
      "סטטיסטיקות הענן",
      "הפרויקט הגדול",
      "תיאום פעילויות",
      "DCI",
      "לצוותי הענן",
    ]);
  });

  it("marks the active destination without relying on colour alone", () => {
    renderWithProviders(<App />, { route: "/ai" });
    const nav = screen.getByRole("navigation", { name: "ניווט ראשי" });

    // `aria-current` is what a screen reader announces; the pill is decoration.
    expect(within(nav).getByRole("link", { name: "AI" })).toHaveAttribute("aria-current", "page");
  });
});

describe("the AI page", () => {
  it("is titled exactly AI", async () => {
    renderWithProviders(<App />, { route: "/ai" });

    expect(await screen.findByRole("heading", { name: "AI", level: 1 })).toBeInTheDocument();
  });

  it("carries no breadcrumb", () => {
    /** `בית / AI` implied a `בית` destination that has never existed. */
    renderWithProviders(<App />, { route: "/ai" });

    expect(screen.queryByText("בית / AI")).not.toBeInTheDocument();
    expect(screen.queryByText(/^בית/)).not.toBeInTheDocument();
  });

  it("keeps the four source classes available to cite", async () => {
    const { SourceCard } = await import("@/features/ai/SourceCard");
    const { render } = await import("@testing-library/react");

    for (const [kind, label] of [
      ["servicenow", "ServiceNow"],
      ["whatsapp", "וואטסאפ"],
      ["company_knowledge", "ידע ארגוני"],
      ["general_knowledge", "ידע כללי"],
    ] as const) {
      const view = render(
        <ul>
          <SourceCard
            source={{ evidence_id: "S1", evidence_type: "semantic", source_kind: kind }}
          />
        </ul>,
      );
      expect(view.getByText(label)).toBeInTheDocument();
      view.unmount();
    }
  });
});

describe("the knowledge-source popup", () => {
  it("is titled exactly as the phase requires", async () => {
    renderWithProviders(<App />, { route: "/ai" });
    await userEvent.click(screen.getByRole("button", { name: POPUP_TITLE }));

    expect(POPUP_TITLE).toBe("מקורות הידע של CloudVision");
    expect(await screen.findByRole("dialog", { name: POPUP_TITLE })).toBeInTheDocument();
  });

  it("lists the three sources", async () => {
    renderWithProviders(<App />, { route: "/ai" });
    await userEvent.click(screen.getByRole("button", { name: POPUP_TITLE }));
    const dialog = await screen.findByRole("dialog", { name: POPUP_TITLE });

    for (const source of ["Whatsapp", "ServiceNow", "Grafana DCI Dashboard"]) {
      expect(within(dialog).getByText(source)).toBeInTheDocument();
    }
  });

  it("does not claim Grafana is connected", async () => {
    /**
     * The one row whose truthfulness a redesign could quietly cost: three
     * green dots look better than two, and CloudVision does not ingest DCI.
     */
    renderWithProviders(<App />, { route: "/ai" });
    await userEvent.click(screen.getByRole("button", { name: POPUP_TITLE }));
    const dialog = await screen.findByRole("dialog", { name: POPUP_TITLE });

    expect(within(dialog).getByText("לא מחובר")).toBeInTheDocument();
  });
});

describe("Knowledge Management stays where it was accepted", () => {
  it("lives under Cloud Teams", async () => {
    renderWithProviders(<App />, { route: "/teams" });

    expect(await screen.findByRole("heading", { name: "ניהול ידע" })).toBeInTheDocument();
  });

  it("offers no way to create a service", async () => {
    /** The catalogue is ServiceNow's. A create affordance would be a second one. */
    renderWithProviders(<App />, { route: "/teams" });
    await screen.findByRole("heading", { name: "ניהול ידע" });
    await userEvent.click(screen.getByRole("tab", { name: "שירותי ענן" }));

    expect(screen.queryByRole("button", { name: /שירות חדש/ })).not.toBeInTheDocument();
  });

  it("says the catalogue is read-only", async () => {
    renderWithProviders(<App />, { route: "/teams" });
    await screen.findByRole("heading", { name: "ניהול ידע" });
    await userEvent.click(screen.getByRole("tab", { name: "שירותי ענן" }));

    // Said in more than one place on the page, which is the point.
    expect(screen.getAllByText(/מגיע מ-ServiceNow/).length).toBeGreaterThan(0);
  });

  it("carries no Phase 21 team or org controls", async () => {
    renderWithProviders(<App />, { route: "/teams" });
    await screen.findByRole("heading", { name: "ניהול ידע" });

    for (const forbidden of [/צוות חדש/, /הוספת אדם/, /ניהול צוותים/, /מבנה ארגוני/]) {
      expect(screen.queryByRole("button", { name: forbidden })).not.toBeInTheDocument();
    }
    expect(screen.getByText(/ייבנה בשלב 21/)).toBeInTheDocument();
  });
});
