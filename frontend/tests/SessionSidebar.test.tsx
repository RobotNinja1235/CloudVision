import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SEARCH_DEBOUNCE_MS, SessionSidebar } from "@/features/ai/SessionSidebar";
import type { SessionSummary } from "@/types/sessions";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The chat history sidebar.
 *
 * Everything on screen comes from persisted conversations. There are no seeded
 * titles anywhere in these tests or in the component: an empty history renders
 * as an empty history, which is the truth about a deployment nobody has asked
 * anything yet.
 *
 * The grouping tests fix "now" rather than using the wall clock, because the
 * boundaries are calendar days and a suite that ran at 00:01 would otherwise
 * disagree with one that ran at 23:59.
 */

const NOW = new Date("2026-09-08T14:00:00");

function daysBefore(days: number, hour = 10): string {
  const when = new Date(NOW);
  when.setDate(when.getDate() - days);
  when.setHours(hour, 0, 0, 0);
  return when.toISOString();
}

function session(overrides: Partial<SessionSummary> & { id: number }): SessionSummary {
  return {
    title: `שיחה ${overrides.id}`,
    created_at: daysBefore(0),
    updated_at: daysBefore(0),
    last_message_at: daysBefore(0),
    message_count: 2,
    ...overrides,
  };
}

function listOf(sessions: SessionSummary[]) {
  return {
    sessions,
    total: sessions.length,
    limit: 30,
    offset: 0,
    has_more: false,
  };
}

function stub(sessions: SessionSummary[], onRequest?: (url: string, init?: RequestInit) => void) {
  vi.mocked(fetch).mockImplementation(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      onRequest?.(url, init);
      if (url.includes("/ai/sessions")) {
        const parsed = new URL(url, "http://localhost");
        const query = parsed.searchParams.get("q");
        const matching = query ? sessions.filter((item) => item.title.includes(query)) : sessions;
        return jsonResponse(listOf(matching));
      }
      return jsonResponse({});
    },
  );
}

/**
 * The button that opens a conversation.
 *
 * Anchored at the start of the accessible name. A row has two buttons - open,
 * and an actions menu named "פעולות לשיחה <title>" - and an unanchored match
 * on the title finds both.
 */
function openButton(title: string) {
  return screen.findByRole("button", { name: new RegExp(`^${title}`) });
}

function renderSidebar(overrides: Partial<Parameters<typeof SessionSidebar>[0]> = {}) {
  const props = {
    activeSessionId: null,
    onOpenSession: vi.fn(),
    onNewChat: vi.fn(),
    onActiveSessionDeleted: vi.fn(),
    ...overrides,
  };
  return { props, ...renderWithProviders(<SessionSidebar {...props} />) };
}

describe("chat history sidebar", () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(NOW);
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("what it shows", () => {
    it("renders persisted conversations", async () => {
      stub([session({ id: 1, title: "סיכום פעילויות צוות Software" })]);
      renderSidebar();

      expect(await screen.findByText("סיכום פעילויות צוות Software")).toBeInTheDocument();
    });

    it("says so when there is no history rather than inventing one", async () => {
      stub([]);
      renderSidebar();

      expect(await screen.findByText("עדיין אין שיחות.")).toBeInTheDocument();
    });

    it("offers a new chat", async () => {
      stub([]);
      const { props } = renderSidebar();

      await userEvent.click(screen.getByRole("button", { name: /שיחה חדשה/ }));

      expect(props.onNewChat).toHaveBeenCalled();
    });

    it("marks the conversation on screen", async () => {
      stub([session({ id: 7, title: "השיחה הפתוחה" })]);
      renderSidebar({ activeSessionId: 7 });

      const row = await openButton("השיחה הפתוחה");
      expect(row).toHaveAttribute("aria-current", "true");
    });
  });

  describe("grouping by day", () => {
    it("puts today's conversations under היום", async () => {
      stub([session({ id: 1, title: "שאלה מהבוקר", last_message_at: daysBefore(0) })]);
      renderSidebar();

      await screen.findByText("שאלה מהבוקר");
      const heading = screen.getByRole("heading", { name: "היום" });
      expect(within(heading.parentElement as HTMLElement).getByText("שאלה מהבוקר")).toBeVisible();
    });

    it("puts yesterday's conversations under אתמול", async () => {
      stub([session({ id: 2, title: "אתמולית", last_message_at: daysBefore(1) })]);
      renderSidebar();

      await screen.findByText("אתמולית");
      const heading = screen.getByRole("heading", { name: "אתמול" });
      expect(within(heading.parentElement as HTMLElement).getByText("אתמולית")).toBeVisible();
    });

    it("puts the rest of the week under 7 הימים האחרונים", async () => {
      stub([session({ id: 3, title: "לפני ארבעה ימים", last_message_at: daysBefore(4) })]);
      renderSidebar();

      await screen.findByText("לפני ארבעה ימים");
      const heading = screen.getByRole("heading", { name: "7 הימים האחרונים" });
      expect(
        within(heading.parentElement as HTMLElement).getByText("לפני ארבעה ימים"),
      ).toBeVisible();
    });

    it("puts older conversations under מוקדם יותר", async () => {
      stub([session({ id: 4, title: "לפני חודש", last_message_at: daysBefore(30) })]);
      renderSidebar();

      await screen.findByText("לפני חודש");
      const heading = screen.getByRole("heading", { name: "מוקדם יותר" });
      expect(within(heading.parentElement as HTMLElement).getByText("לפני חודש")).toBeVisible();
    });

    it("groups by calendar day, not by elapsed hours", async () => {
      /*
       * Ten minutes before midnight, read ten minutes after it. A rolling
       * twenty-four-hour window would call this "היום" - which is the one
       * thing the label promises it is not.
       */
      vi.setSystemTime(new Date("2026-09-08T00:10:00"));
      stub([
        session({
          id: 5,
          title: "רגע לפני חצות",
          last_message_at: new Date("2026-09-07T23:50:00").toISOString(),
        }),
      ]);
      renderSidebar();

      await screen.findByText("רגע לפני חצות");
      const heading = screen.getByRole("heading", { name: "אתמול" });
      expect(within(heading.parentElement as HTMLElement).getByText("רגע לפני חצות")).toBeVisible();
    });

    it("shows only the groups that have conversations", async () => {
      stub([session({ id: 6, title: "רק היום", last_message_at: daysBefore(0) })]);
      renderSidebar();

      await screen.findByText("רק היום");
      expect(screen.queryByRole("heading", { name: "אתמול" })).not.toBeInTheDocument();
      expect(screen.queryByRole("heading", { name: "מוקדם יותר" })).not.toBeInTheDocument();
    });
  });

  describe("search", () => {
    it("asks the backend rather than filtering a partial page", async () => {
      const urls: string[] = [];
      stub(
        [session({ id: 1, title: "מה מצב השירות" }), session({ id: 2, title: "תקלות פתוחות" })],
        (url) => urls.push(url),
      );
      renderSidebar();
      await screen.findByText("מה מצב השירות");

      await userEvent.type(screen.getByLabelText("חיפוש בשיחות קודמות"), "שירות");

      await waitFor(() => {
        expect(urls.some((url) => url.includes("q=") && url.includes("/ai/sessions"))).toBe(true);
      });
    });

    it("waits for a pause before sending a request", async () => {
      /*
       * The debounce, measured rather than asserted in prose. Typing six
       * characters must not be six requests: the sidebar reloads on every one
       * of them, and a person typing a word would see the list flicker
       * through five wrong answers on the way to the right one.
       */
      const searches: string[] = [];
      stub([session({ id: 1, title: "מה מצב השירות" })], (url) => {
        if (url.includes("q=")) {
          searches.push(url);
        }
      });
      renderSidebar();
      await screen.findByText("מה מצב השירות");

      await userEvent.type(screen.getByLabelText("חיפוש בשיחות קודמות"), "שירות");
      expect(searches).toHaveLength(0);

      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS + 10);
      await waitFor(() => expect(searches.length).toBeGreaterThan(0));
      expect(searches.length).toBeLessThan(3);
    });

    it("says nothing matched rather than looking empty", async () => {
      stub([session({ id: 1, title: "מה מצב השירות" })]);
      renderSidebar();
      await screen.findByText("מה מצב השירות");

      await userEvent.type(screen.getByLabelText("חיפוש בשיחות קודמות"), "זזזזז");
      vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS + 10);

      expect(await screen.findByText("לא נמצאו שיחות תואמות.")).toBeInTheDocument();
    });
  });

  describe("opening", () => {
    it("opens the conversation that was clicked", async () => {
      stub([session({ id: 42, title: "שיחה קודמת" })]);
      const { props } = renderSidebar();

      await userEvent.click(await openButton("שיחה קודמת"));

      expect(props.onOpenSession).toHaveBeenCalledWith(42);
    });

    it("does not create anything when history is opened", async () => {
      const methods: (string | undefined)[] = [];
      stub([session({ id: 42, title: "שיחה קודמת" })], (_url, init) => methods.push(init?.method));
      renderSidebar();

      await userEvent.click(await openButton("שיחה קודמת"));

      expect(methods.every((method) => method === undefined || method === "GET")).toBe(true);
    });
  });

  describe("renaming", () => {
    it("closes the actions menu after a click elsewhere on the page", async () => {
      stub([session({ id: 3, title: "שם ישן" })]);
      renderSidebar();

      await userEvent.click(await screen.findByRole("button", { name: /פעולות לשיחה שם ישן/ }));
      expect(screen.getByRole("button", { name: "שינוי שם" })).toBeInTheDocument();
      await userEvent.click(screen.getByRole("heading", { name: "היסטוריית שיחות" }));
      expect(screen.queryByRole("button", { name: "שינוי שם" })).toBeNull();
    });

    it("sends the new title", async () => {
      const requests: { url: string; init?: RequestInit }[] = [];
      stub([session({ id: 3, title: "שם ישן" })], (url, init) => requests.push({ url, init }));
      renderSidebar();

      await userEvent.click(await screen.findByRole("button", { name: /פעולות לשיחה שם ישן/ }));
      await userEvent.click(screen.getByRole("button", { name: "שינוי שם" }));
      const input = screen.getByLabelText("שם חדש לשיחה שם ישן");
      await userEvent.clear(input);
      await userEvent.type(input, "שם חדש{Enter}");

      await waitFor(() => {
        const patch = requests.find((item) => item.init?.method === "PATCH");
        expect(patch?.url).toContain("/ai/sessions/3");
        expect(String(patch?.init?.body)).toContain("שם חדש");
      });
    });

    it("keeps the old name when the new one is blank", async () => {
      const requests: RequestInit[] = [];
      stub([session({ id: 3, title: "שם ישן" })], (_url, init) => {
        if (init) {
          requests.push(init);
        }
      });
      renderSidebar();

      await userEvent.click(await screen.findByRole("button", { name: /פעולות לשיחה שם ישן/ }));
      await userEvent.click(screen.getByRole("button", { name: "שינוי שם" }));
      const input = screen.getByLabelText("שם חדש לשיחה שם ישן");
      await userEvent.clear(input);
      await userEvent.type(input, "   {Enter}");

      expect(requests.some((init) => init.method === "PATCH")).toBe(false);
    });
  });

  describe("deleting", () => {
    it("takes two deliberate steps", async () => {
      /*
       * Never one click on the row. The row opens a conversation; removing one
       * takes the menu, then the confirmation - because what is being removed
       * is a record of what was asked and answered.
       */
      const methods: (string | undefined)[] = [];
      stub([session({ id: 5, title: "למחיקה" })], (_url, init) => methods.push(init?.method));
      renderSidebar();

      await userEvent.click(await openButton("למחיקה"));
      expect(methods.includes("DELETE")).toBe(false);

      await userEvent.click(screen.getByRole("button", { name: /פעולות לשיחה למחיקה/ }));
      await userEvent.click(screen.getByRole("button", { name: "מחיקה" }));
      expect(methods.includes("DELETE")).toBe(false);

      const dialog = screen.getByRole("alertdialog", { name: "אישור מחיקה" });
      await userEvent.click(within(dialog).getByRole("button", { name: "מחיקה" }));

      await waitFor(() => expect(methods.includes("DELETE")).toBe(true));
    });

    it("can be cancelled", async () => {
      const methods: (string | undefined)[] = [];
      stub([session({ id: 5, title: "למחיקה" })], (_url, init) => methods.push(init?.method));
      renderSidebar();

      await userEvent.click(await screen.findByRole("button", { name: /פעולות לשיחה למחיקה/ }));
      await userEvent.click(screen.getByRole("button", { name: "מחיקה" }));
      const dialog = screen.getByRole("alertdialog", { name: "אישור מחיקה" });
      await userEvent.click(within(dialog).getByRole("button", { name: "ביטול" }));

      expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
      expect(methods.includes("DELETE")).toBe(false);
    });

    it("clears the view when the conversation on screen is deleted", async () => {
      stub([session({ id: 5, title: "למחיקה" })]);
      const { props } = renderSidebar({ activeSessionId: 5 });

      await userEvent.click(await screen.findByRole("button", { name: /פעולות לשיחה למחיקה/ }));
      await userEvent.click(screen.getByRole("button", { name: "מחיקה" }));
      const dialog = screen.getByRole("alertdialog", { name: "אישור מחיקה" });
      await userEvent.click(within(dialog).getByRole("button", { name: "מחיקה" }));

      await waitFor(() => expect(props.onActiveSessionDeleted).toHaveBeenCalled());
    });

    it("removes a deleted conversation from the list", async () => {
      /*
       * The list is refetched after a delete, and the backend excludes hidden
       * conversations - so the row disappears because the server no longer
       * offers it, not because the browser hid it.
       */
      let deleted = false;
      vi.mocked(fetch).mockImplementation(
        async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
          const url = String(input);
          if (init?.method === "DELETE") {
            deleted = true;
            return new Response(null, { status: 204 });
          }
          if (url.includes("/ai/sessions")) {
            return jsonResponse(listOf(deleted ? [] : [session({ id: 5, title: "למחיקה" })]));
          }
          return jsonResponse({});
        },
      );
      renderSidebar();

      await userEvent.click(await screen.findByRole("button", { name: /פעולות לשיחה למחיקה/ }));
      await userEvent.click(screen.getByRole("button", { name: "מחיקה" }));
      const dialog = screen.getByRole("alertdialog", { name: "אישור מחיקה" });
      await userEvent.click(within(dialog).getByRole("button", { name: "מחיקה" }));

      await waitFor(() => expect(screen.queryByText("למחיקה")).not.toBeInTheDocument());
    });
  });

  describe("keyboard", () => {
    it("reaches the new chat button, the search box and a conversation by tab", async () => {
      stub([session({ id: 1, title: "דוח שבועי" })]);
      renderSidebar();
      await screen.findByText("דוח שבועי");

      await userEvent.tab();
      expect(screen.getByRole("button", { name: /שיחה חדשה/ })).toHaveFocus();

      await userEvent.tab();
      expect(screen.getByLabelText("חיפוש בשיחות קודמות")).toHaveFocus();

      await userEvent.tab();
      expect(await openButton("דוח שבועי")).toHaveFocus();
    });

    it("labels the icon-only actions menu", async () => {
      stub([session({ id: 1, title: "דוח שבועי" })]);
      renderSidebar();

      expect(
        await screen.findByRole("button", { name: "פעולות לשיחה דוח שבועי" }),
      ).toBeInTheDocument();
    });
  });
});
