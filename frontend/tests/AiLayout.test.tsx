/**
 * The AI pane's composition: what scrolls, what stays, and what is reachable.
 *
 * jsdom does not lay anything out, so these cannot measure that the dock is at
 * the foot of the pane — that is what the browser check is for. What they can
 * pin is the structure the layout rests on, which is where the behaviour
 * actually comes from:
 *
 * the dock is a **sibling** of the scrolling transcript rather than an overlay
 * on it, so no message can end up underneath it; and the suggestions live in
 * the dock rather than in the hero, so they survive the first question instead
 * of disappearing with it.
 *
 * Both of those are one-line changes away from regressing invisibly: the page
 * would still render, still scroll, and still look right until a conversation
 * got long.
 */

import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import { jsonResponse, renderWithProviders } from "./testUtils";

const ROUTE = "/ai";

const ANSWER = {
  conversation_id: 7,
  answer: "שלוש פעילויות הסתיימו בשבוע האחרון.",
  route: "structured",
  status: "ok",
  insufficient_evidence: false,
  sources: [],
};

function routeFetch(url: unknown, init?: RequestInit) {
  const path = String(url);
  if (path.includes("/ui-config")) {
    return Promise.resolve(
      jsonResponse({ timezone: "Asia/Jerusalem", default_preset: "last_month" }),
    );
  }
  if (path.includes("/ai/sessions")) return Promise.resolve(jsonResponse({ sessions: [] }));
  if (path.includes("/ai/readiness")) {
    return Promise.resolve(jsonResponse({ ready: true, reasons: [] }));
  }
  if (path.includes("/ai/ask") || init?.method === "POST") {
    return Promise.resolve(jsonResponse(ANSWER));
  }
  return Promise.resolve(jsonResponse({}));
}

describe("the AI pane", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn(routeFetch));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("the bottom dock", () => {
    it("holds the suggestions and the composer together", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const dock = document.querySelector(".ai-dock") as HTMLElement;
      expect(dock).not.toBeNull();
      expect(dock.querySelector(".ai-suggestions")).not.toBeNull();
      expect(dock.querySelector(".composer")).not.toBeNull();
    });

    it("sits beside the scrolling transcript rather than on top of it", async () => {
      // The property that makes "no message is hidden underneath the dock"
      // structural. An overlay would need a padding value kept in step with
      // the dock's height by hand, and it would be wrong the first time a
      // suggestion card wrapped onto a second line.
      renderWithProviders(<App />, { route: ROUTE });

      const transcript = document.querySelector(".chat__transcript") as HTMLElement;
      const dock = document.querySelector(".ai-dock") as HTMLElement;

      expect(transcript.contains(dock)).toBe(false);
      expect(dock.parentElement).toBe(transcript.parentElement);
    });

    it("keeps exactly one composer", async () => {
      // Two would each hold their own draft, and only one of them would send.
      renderWithProviders(<App />, { route: ROUTE });

      expect(document.querySelectorAll(".composer")).toHaveLength(1);
    });

    it("stays once the conversation has started", async () => {
      // The defect the move fixes: tied to the hero, the examples vanished on
      // the first question - exactly when a new reader had just learned what
      // they were for.
      renderWithProviders(<App />, { route: ROUTE });

      const composer = await screen.findByRole("textbox");
      await userEvent.type(composer, "מה קרה השבוע?");
      await userEvent.click(screen.getByRole("button", { name: "שלח" }));

      await waitFor(() => expect(screen.getByText(ANSWER.answer)).toBeInTheDocument());
      expect(document.querySelector(".ai-dock .ai-suggestions")).not.toBeNull();
    });
  });

  describe("the hero", () => {
    it("opens the empty conversation", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("heading", { name: /AI/ })).toBeInTheDocument();
    });

    it("gets out of the way once there is an answer to read", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const composer = await screen.findByRole("textbox");
      await userEvent.type(composer, "מה קרה השבוע?");
      await userEvent.click(screen.getByRole("button", { name: "שלח" }));

      await waitFor(() => expect(screen.getByText(ANSWER.answer)).toBeInTheDocument());
      // The greeting fades away over the transcript for a moment, then is gone.
      await waitFor(() => expect(document.querySelector(".ai-hero")).toBeNull(), { timeout: 2000 });
    });

    it("carries no suggestions of its own any more", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const hero = document.querySelector(".ai-hero") as HTMLElement;
      expect(hero).not.toBeNull();
      expect(hero.querySelector(".ai-suggestions")).toBeNull();
    });
  });

  describe("reaching it by keyboard", () => {
    it("offers every suggestion as a real button", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const suggestions = document.querySelector(".ai-suggestions") as HTMLElement;
      const buttons = within(suggestions).getAllByRole("button");

      expect(buttons.length).toBeGreaterThan(0);
      for (const button of buttons) {
        expect(button).toBeEnabled();
      }
    });

    it("asks the question a suggestion offers", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const suggestions = document.querySelector(".ai-suggestions") as HTMLElement;
      const [first] = within(suggestions).getAllByRole("button");
      await userEvent.click(first as HTMLElement);

      await waitFor(() => expect(screen.getByText(ANSWER.answer)).toBeInTheDocument());
    });

    it("labels the composer and its send control", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("textbox")).toHaveAccessibleName();
      expect(screen.getByRole("button", { name: "שלח" })).toBeInTheDocument();
    });

    it("names the suggestions section", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("heading", { name: /דוגמאות לשאלות/ })).toBeInTheDocument();
    });
  });

  describe("the history sidebar", () => {
    it("is its own scrolling region beside the conversation", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      const sidebar = document.querySelector(".ai-sidebar") as HTMLElement;
      const main = document.querySelector(".ai-main") as HTMLElement;

      expect(sidebar).not.toBeNull();
      expect(sidebar.contains(main)).toBe(false);
      expect(main.contains(sidebar)).toBe(false);
    });

    it("keeps its new-conversation control reachable", async () => {
      renderWithProviders(<App />, { route: ROUTE });

      expect(await screen.findByRole("button", { name: /שיחה חדשה/ })).toBeInTheDocument();
    });
  });
});
