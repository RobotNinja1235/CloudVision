import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation, useNavigationType } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AiHomePage } from "@/pages/AiHomePage";
import type { AIReadiness, ChatResponse } from "@/types/assistant";
import type { SessionDetail, SessionSummary } from "@/types/sessions";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The AI page as a whole: history beside a conversation.
 *
 * These are the behaviours that only exist once the two halves are together -
 * opening a conversation from history, continuing it, starting a new one - and
 * the one that matters most for trust: a reopened answer shows the evidence
 * *it* cited, not whatever the conversation cited last.
 */

const READINESS: AIReadiness = {
  assistant_ready: true,
  database: "ok",
  reasons: [],
  components: [{ name: "llm", state: "ready" }],
};

const SESSIONS: SessionSummary[] = [
  {
    id: 41,
    title: "סיכום פעילויות צוות Software",
    created_at: "2026-09-08T09:00:00+00:00",
    updated_at: "2026-09-08T09:00:00+00:00",
    last_message_at: "2026-09-08T09:00:00+00:00",
    message_count: 4,
  },
];

/** Two answers, each citing a different record. */
const DETAIL: SessionDetail = {
  id: 41,
  title: "סיכום פעילויות צוות Software",
  created_at: "2026-09-08T09:00:00+00:00",
  updated_at: "2026-09-08T09:00:00+00:00",
  last_message_at: "2026-09-08T09:00:00+00:00",
  messages: [
    {
      message_id: 1,
      role: "user",
      content: "מה קרה עם הפעילויות?",
      created_at: "2026-09-08T09:00:00+00:00",
      insufficient_evidence: false,
      sources: [],
    },
    {
      message_id: 2,
      role: "assistant",
      content: "התשובה הראשונה.",
      route: "semantic",
      status: "answered",
      created_at: "2026-09-08T09:00:01+00:00",
      insufficient_evidence: false,
      sources: [
        {
          evidence_id: "S1",
          evidence_type: "semantic",
          source_table: "change_request",
          source_reference: "CHG0030162",
        },
      ],
    },
    {
      message_id: 3,
      role: "user",
      content: "ומה עוד?",
      created_at: "2026-09-08T09:05:00+00:00",
      insufficient_evidence: false,
      sources: [],
    },
    {
      message_id: 4,
      role: "assistant",
      content: "התשובה השנייה.",
      route: "semantic",
      status: "answered",
      created_at: "2026-09-08T09:05:01+00:00",
      insufficient_evidence: false,
      sources: [
        {
          evidence_id: "S2",
          evidence_type: "semantic",
          source_table: "incident",
          source_reference: "INC0000456",
        },
      ],
    },
  ],
};

function chatResponse(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    conversation_id: 41,
    message_id: 99,
    answer: "תשובה חדשה.",
    route: "semantic",
    status: "answered",
    sources: [],
    insufficient_evidence: false,
    model: { name: "stub", version: null },
    timings_ms: { planning: 1, structured: 0, retrieval: 1, generation: 1, total: 3 },
    ...overrides,
  };
}

interface Recorded {
  url: string;
  init?: RequestInit;
}

function stub(options: { chat?: ChatResponse; detail?: SessionDetail } = {}) {
  const calls: Recorded[] = [];
  vi.mocked(fetch).mockImplementation(
    async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      calls.push({ url, init });
      if (url.includes("/ai/readiness")) {
        return jsonResponse(READINESS);
      }
      if (url.includes("/ai/chat")) {
        return jsonResponse(options.chat ?? chatResponse());
      }
      if (/\/ai\/sessions\/\d+/.test(url)) {
        return jsonResponse(options.detail ?? DETAIL);
      }
      if (url.includes("/ai/sessions")) {
        return jsonResponse({
          sessions: SESSIONS,
          total: SESSIONS.length,
          limit: 30,
          offset: 0,
          has_more: false,
        });
      }
      return jsonResponse({});
    },
  );
  return calls;
}

function chatCalls(calls: Recorded[]) {
  return calls.filter((call) => call.url.includes("/ai/chat"));
}

async function openHistory(title: string) {
  await userEvent.click(await screen.findByRole("link", { name: new RegExp(`^${title}`) }));
}

describe("AI page sessions", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("reopening", () => {
    it("restores the conversation's turns", async () => {
      stub();
      renderWithProviders(<AiHomePage />);

      await openHistory("סיכום פעילויות צוות Software");

      expect(await screen.findByText("התשובה הראשונה.")).toBeInTheDocument();
      expect(screen.getByText("התשובה השנייה.")).toBeInTheDocument();
      expect(screen.getByText("מה קרה עם הפעילויות?")).toBeInTheDocument();
    });

    it("replaces the hero once there is a conversation on screen", async () => {
      stub();
      renderWithProviders(<AiHomePage />);
      expect(await screen.findByText(/העוזר החכם שלכם/)).toBeInTheDocument();

      await openHistory("סיכום פעילויות צוות Software");

      await waitFor(() => expect(screen.queryByText(/העוזר החכם שלכם/)).not.toBeInTheDocument());
    });

    it("creates nothing and asks nothing of the assistant", async () => {
      const calls = stub();
      renderWithProviders(<AiHomePage />);

      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");

      expect(chatCalls(calls)).toHaveLength(0);
      expect(calls.every((call) => (call.init?.method ?? "GET") === "GET")).toBe(true);
    });

    it("does not fetch the same conversation twice for one open", async () => {
      const calls = stub();
      renderWithProviders(<AiHomePage />);

      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");

      const detailCalls = calls.filter((call) => /\/ai\/sessions\/\d+/.test(call.url));
      expect(detailCalls).toHaveLength(1);
    });
  });

  describe("evidence stays with its own answer", () => {
    it("keeps each answer its own text, and draws no source list under any (2026-11-09)", async () => {
      stub();
      renderWithProviders(<AiHomePage />);

      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");

      const first = screen.getByText("התשובה הראשונה.").closest("article") as HTMLElement;
      const second = screen.getByText("התשובה השנייה.").closest("article") as HTMLElement;

      expect(within(first).queryByText(/CHG0030162/)).not.toBeInTheDocument();
      expect(within(second).queryByText(/INC0000456/)).not.toBeInTheDocument();
      expect(first.querySelector("details.answer-sources")).toBeNull();
      expect(second.querySelector("details.answer-sources")).toBeNull();
    });
  });

  describe("continuing", () => {
    it("sends the follow-up with the conversation it belongs to", async () => {
      const calls = stub();
      renderWithProviders(<AiHomePage />);
      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");

      await userEvent.type(screen.getByLabelText("שאלה לעוזר"), "ומה עכשיו?");
      await userEvent.click(screen.getByRole("button", { name: "שלח" }));

      await waitFor(() => expect(chatCalls(calls)).toHaveLength(1));
      expect(String(chatCalls(calls)[0]?.init?.body)).toContain('"conversation_id":41');
    });

    it("keeps the earlier turns on screen", async () => {
      stub();
      renderWithProviders(<AiHomePage />);
      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");

      await userEvent.type(screen.getByLabelText("שאלה לעוזר"), "ומה עכשיו?");
      await userEvent.click(screen.getByRole("button", { name: "שלח" }));

      expect(await screen.findByText("תשובה חדשה.")).toBeInTheDocument();
      expect(screen.getByText("התשובה הראשונה.")).toBeInTheDocument();
    });
  });

  describe("a new chat", () => {
    it("clears the view without touching the history", async () => {
      const calls = stub();
      renderWithProviders(<AiHomePage />);
      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");

      await userEvent.click(screen.getByRole("button", { name: /שיחה חדשה/ }));

      await waitFor(() => expect(screen.queryByText("התשובה הראשונה.")).not.toBeInTheDocument());
      expect(screen.getByText("סיכום פעילויות צוות Software")).toBeInTheDocument();
      expect(calls.every((call) => (call.init?.method ?? "GET") === "GET")).toBe(true);
    });

    it("brings the hero back", async () => {
      stub();
      renderWithProviders(<AiHomePage />);
      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");

      await userEvent.click(screen.getByRole("button", { name: /שיחה חדשה/ }));

      expect(await screen.findByText(/העוזר החכם שלכם/)).toBeInTheDocument();
    });

    it("starts a fresh conversation rather than continuing the old one", async () => {
      const calls = stub();
      renderWithProviders(<AiHomePage />);
      await openHistory("סיכום פעילויות צוות Software");
      await screen.findByText("התשובה הראשונה.");
      await userEvent.click(screen.getByRole("button", { name: /שיחה חדשה/ }));

      await userEvent.type(screen.getByLabelText("שאלה לעוזר"), "שאלה חדשה");
      await userEvent.click(screen.getByRole("button", { name: "שלח" }));

      await waitFor(() => expect(chatCalls(calls)).toHaveLength(1));
      expect(String(chatCalls(calls)[0]?.init?.body)).toContain('"conversation_id":null');
    });
  });

  describe("every conversation has an address of its own", () => {
    /** Where the router is, and how it got there, written on the page so a test can read it. */
    function Here() {
      const { pathname } = useLocation();
      const how = useNavigationType();
      return <output data-testid="here">{`${pathname} ${how}`}</output>;
    }

    function renderPage(route = "/ai") {
      return renderWithProviders(
        <>
          <AiHomePage />
          <Here />
        </>,
        { route },
      );
    }

    const here = () => screen.getByTestId("here").textContent;

    it("makes each row of the history a link to /ai/<id>", async () => {
      stub();
      renderPage();

      const row = await screen.findByRole("link", { name: /^סיכום פעילויות צוות Software/ });

      expect(row).toHaveAttribute("href", "/ai/41");
    });

    it("moves the address to the conversation that was opened", async () => {
      stub();
      renderPage();

      await openHistory("סיכום פעילויות צוות Software");

      expect(await screen.findByText("התשובה הראשונה.")).toBeInTheDocument();
      expect(here()).toBe("/ai/41 PUSH");
    });

    it("opens a conversation straight from its address", async () => {
      const calls = stub();
      renderPage("/ai/41");

      expect(await screen.findByText("התשובה הראשונה.")).toBeInTheDocument();
      expect(screen.getByText("התשובה השנייה.")).toBeInTheDocument();
      expect(chatCalls(calls)).toHaveLength(0);
      const row = await screen.findByRole("link", { name: /^סיכום פעילויות צוות Software/ });
      expect(row).toHaveAttribute("aria-current", "true");
    });

    it("says so when the address names a conversation that cannot be loaded", async () => {
      vi.mocked(fetch).mockImplementation(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/ai/readiness")) return jsonResponse(READINESS);
        if (/\/ai\/sessions\/\d+/.test(url)) return jsonResponse({ detail: "gone" }, 404);
        return jsonResponse({
          sessions: [],
          total: 0,
          limit: 30,
          offset: 0,
          has_more: false,
        });
      });
      renderPage("/ai/999");

      expect(await screen.findByText("השיחה הזו לא נטענה.")).toBeInTheDocument();
      expect(here()).toBe("/ai/999 POP");
    });

    it("sends an address that names no conversation to the new chat", async () => {
      stub();
      renderPage("/ai/abc");

      await waitFor(() => expect(here()).toBe("/ai REPLACE"));
      expect(await screen.findByText(/העוזר החכם שלכם/)).toBeInTheDocument();
    });

    it("moves a new chat to the address of the conversation its first question started", async () => {
      stub({ chat: chatResponse({ conversation_id: 77, answer: "התשובה לשאלה הראשונה." }) });
      renderPage();
      expect(here()).toBe("/ai POP");

      await userEvent.type(await screen.findByLabelText("שאלה לעוזר"), "שאלה ראשונה");
      await userEvent.click(screen.getByRole("button", { name: "שלח" }));

      expect(await screen.findByText("התשובה לשאלה הראשונה.")).toBeInTheDocument();
      // Replaced, not added: the empty chat it left is not a place the back button returns to.
      expect(here()).toBe("/ai/77 REPLACE");
    });

    it("does not fetch back the answer it has just been given", async () => {
      const calls = stub({ chat: chatResponse({ conversation_id: 77 }) });
      renderPage();

      await userEvent.type(await screen.findByLabelText("שאלה לעוזר"), "שאלה ראשונה");
      await userEvent.click(screen.getByRole("button", { name: "שלח" }));
      await screen.findByText("תשובה חדשה.");

      expect(calls.filter((call) => /\/ai\/sessions\/77/.test(call.url))).toHaveLength(0);
    });

    it("goes back to /ai for a new chat", async () => {
      stub();
      renderPage("/ai/41");
      await screen.findByText("התשובה הראשונה.");

      await userEvent.click(screen.getByRole("button", { name: /שיחה חדשה/ }));

      await waitFor(() => expect(here()).toBe("/ai PUSH"));
      expect(await screen.findByText(/העוזר החכם שלכם/)).toBeInTheDocument();
    });
  });

  describe("suggestions", () => {
    it("asks the question the card offered", async () => {
      const calls = stub();
      renderWithProviders(<AiHomePage />);

      await userEvent.click(await screen.findByRole("button", { name: /אילו תקלות פתוחות כרגע/ }));

      await waitFor(() => expect(chatCalls(calls)).toHaveLength(1));
      expect(String(chatCalls(calls)[0]?.init?.body)).toContain("אילו תקלות פתוחות כרגע?");
    });
  });
});
