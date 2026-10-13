import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AiHomePage } from "@/pages/AiHomePage";
import type { AIReadiness, ChatResponse } from "@/types/assistant";

import { jsonResponse, readsAs, renderWithProviders } from "./testUtils";

function chatResponse(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    conversation_id: 11,
    message_id: 22,
    answer: "היו ארבע פעילויות החודש.",
    route: "structured",
    status: "answered",
    sources: [],
    insufficient_evidence: false,
    model: { name: "stub-assistant", version: null },
    timings_ms: { planning: 1, structured: 2, retrieval: 0, generation: 3, total: 6 },
    ...overrides,
  };
}

const recordSource = {
  evidence_id: "S1",
  evidence_type: "semantic",
  source_kind: "servicenow",
  source_table: "change_request",
  source_identity: "a".repeat(32),
  source_reference: "CHG0012345",
  title: "database migration",
  source_timestamp: "2026-08-01T09:00:00+00:00",
  search_generation_id: 7,
  search_document_id: 3,
  chunk_indexes: [0],
  score: 0.12,
  metadata: { team: "פלטפורמה" },
};

const structuredSource = {
  evidence_id: "Q1",
  evidence_type: "structured",
  display_label: "CloudVision · חישוב מהמסד",
  operation: "count_records",
  source_table: "change_request",
  value: 4,
  contributing_count: 4,
  time_range: { label: "החודש", start: null, end: null, axis: "created" },
};

function readinessResponse(overrides: Partial<AIReadiness> = {}): AIReadiness {
  return {
    assistant_ready: true,
    database: "ok",
    reasons: [],
    components: [
      { name: "llm", state: "ready" },
      { name: "embedding", state: "ready" },
      { name: "rag_index", state: "ready" },
    ],
    ...overrides,
  };
}

/**
 * The page asks two endpoints, and only one of them is the conversation.
 *
 * These helpers exist so a test can keep asserting about *chat* - how many
 * questions were sent, what the second one carried - without the readiness
 * request shifting every index by one. Counting raw `fetch` calls would make
 * every one of those assertions depend on a request that has nothing to do
 * with what is being tested.
 */
function chatCalls() {
  return vi.mocked(fetch).mock.calls.filter(([url]) => String(url).includes("/ai/chat"));
}

/** An empty chat history, which is what a fresh deployment has. */
export const NO_SESSIONS = {
  sessions: [],
  total: 0,
  limit: 30,
  offset: 0,
  has_more: false,
};

/** Route readiness away from the chat answers, which may be a queue. */
function stubChat(
  answers: [Response | Error, ...(Response | Error)[]],
  readiness = readinessResponse(),
) {
  const queue = [...answers];
  vi.mocked(fetch).mockImplementation(async (input: RequestInfo | URL): Promise<Response> => {
    if (String(input).includes("/ai/readiness")) {
      return jsonResponse(readiness);
    }
    // The sidebar reads history on open. Routing it away from the queue keeps
    // every chat assertion counting questions rather than page furniture.
    if (String(input).includes("/ai/sessions")) {
      return jsonResponse(NO_SESSIONS);
    }
    // The last answer repeats, so a test that stubs one response can send as
    // many questions as it likes without the queue running dry.
    const next = queue.length > 1 ? queue.shift()! : queue[0]!;
    if (next instanceof Error) {
      throw next;
    }
    return next;
  });
}

async function ask(question: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("שאלה לעוזר"), question);
  await user.click(screen.getByRole("button", { name: "שלח" }));
  return user;
}

describe("AI/Home", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("Hebrew and direction", () => {
    it("renders the page right to left and in Hebrew", () => {
      renderWithProviders(<AiHomePage />);

      const main = screen.getByRole("main");
      expect(main).toHaveAttribute("dir", "rtl");
      expect(main).toHaveAttribute("lang", "he");
    });

    it("invites a question before anything has been asked", () => {
      renderWithProviders(<AiHomePage />);

      expect(screen.getByText(/העוזר החכם שלכם, מבוסס על נתוני החברה/)).toBeInTheDocument();
      // No *question* is sent. The page does ask for readiness on open, which
      // is what lets it explain itself before anyone types anything.
      expect(chatCalls()).toHaveLength(0);
    });
  });

  describe("asking a question", () => {
    it("shows the question immediately and the answer when it arrives", async () => {
      stubChat([jsonResponse(chatResponse())]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      expect(await screen.findByText("היו ארבע פעילויות החודש.")).toBeInTheDocument();
      expect(screen.getByText("כמה פעילויות היו החודש?")).toBeInTheDocument();
    });

    it("posts the question to the chat endpoint", async () => {
      stubChat([jsonResponse(chatResponse())]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      await waitFor(() => expect(chatCalls()).toHaveLength(1));
      const [url, init] = chatCalls()[0]!;
      expect(String(url)).toMatch(/\/api\/ai\/chat$/);
      expect(init?.method).toBe("POST");
      expect(JSON.parse(String(init?.body))).toMatchObject({
        message: "כמה פעילויות היו החודש?",
      });
    });

    it("shows a loading state while the turn runs", async () => {
      vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      expect(await screen.findByRole("status")).toHaveTextContent("מחפש תשובה מבוססת…");
    });

    it("clears the composer after sending", async () => {
      stubChat([jsonResponse(chatResponse())]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      await screen.findByText("היו ארבע פעילויות החודש.");
      expect(screen.getByLabelText("שאלה לעוזר")).toHaveValue("");
    });

    it("refuses to send an empty question", () => {
      renderWithProviders(<AiHomePage />);

      expect(screen.getByRole("button", { name: "שלח" })).toBeDisabled();
    });

    it("sends on Enter and adds a line on Shift+Enter", async () => {
      stubChat([jsonResponse(chatResponse())]);
      const user = userEvent.setup();

      renderWithProviders(<AiHomePage />);
      const input = screen.getByLabelText("שאלה לעוזר");

      await user.type(input, "שורה אחת{Shift>}{Enter}{/Shift}שורה שנייה");
      expect(input).toHaveValue("שורה אחת\nשורה שנייה");
      expect(chatCalls()).toHaveLength(0);

      await user.type(input, "{Enter}");
      await waitFor(() => expect(chatCalls()).toHaveLength(1));
    });
  });

  describe("evidence", () => {
    it("renders a source card for a retrieved record", async () => {
      stubChat([jsonResponse(chatResponse({ route: "semantic", sources: [recordSource] }))]);

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0012345?");

      expect(await screen.findByText("פירוט מקורות לבדיקה: 1 רשומה תפעולית")).toBeInTheDocument();
      // The origin and the record, not the citation token. "S1" is what the
      // answer text points at; as a card heading it names nothing.
      expect(screen.getByText("ServiceNow", { exact: false })).toBeInTheDocument();
      expect(screen.getByText("CHG0012345")).toBeInTheDocument();
      expect(screen.queryByText("S1")).not.toBeInTheDocument();
      expect(screen.getByText("database migration")).toBeInTheDocument();
    });

    it("keeps a record number readable inside the Hebrew line", async () => {
      stubChat([jsonResponse(chatResponse({ route: "semantic", sources: [recordSource] }))]);

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0012345?");

      // Explicit direction, so the bidirectional algorithm cannot reorder an
      // identifier that is meaningless when reversed.
      const reference = await screen.findByText("CHG0012345");
      expect(reference).toHaveAttribute("dir", "ltr");
    });

    it("hides source detail until it is asked for", async () => {
      stubChat([jsonResponse(chatResponse({ route: "semantic", sources: [recordSource] }))]);

      renderWithProviders(<AiHomePage />);
      const user = await ask("מה קרה ב-CHG0012345?");

      const sourcesSummary = await screen.findByText("פירוט מקורות לבדיקה: 1 רשומה תפעולית");
      expect(screen.queryByText("דור אינדקס")).not.toBeVisible();

      await user.click(sourcesSummary);
      const toggle = await screen.findByRole("button", { expanded: false });
      await user.click(toggle);
      expect(await screen.findByText("דור אינדקס")).toBeVisible();
      expect(screen.getByText("7")).toBeInTheDocument();
    });

    it("presents a computed number as a database result", async () => {
      stubChat([jsonResponse(chatResponse({ route: "structured", sources: [structuredSource] }))]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      expect(await screen.findByText("תוצאת מסד נתונים")).toBeInTheDocument();
      // A computed number has no record number to show, so its heading names
      // what produced it: the database, not the citation token "Q1".
      expect(screen.getByText("CloudVision · חישוב מהמסד")).toBeInTheDocument();
      expect(screen.queryByText("Q1")).not.toBeInTheDocument();
    });

    it("does not write the internal route beside the answer's name", async () => {
      // The reader asked a question and gets an answer from CloudVision AI. How it was produced
      // is in the sources underneath, not in a label next to the signature.
      stubChat([jsonResponse(chatResponse({ route: "structured" }))]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      await screen.findByText("היו ארבע פעילויות החודש.");
      expect(screen.queryByText("חישוב מהמסד")).not.toBeInTheDocument();
      expect(document.querySelector(".chat-message__route")).toBeNull();
    });
  });

  describe("outcome states", () => {
    it("marks an answer CloudVision could not support", async () => {
      stubChat([
        jsonResponse(
          chatResponse({
            answer: "אין ל-CloudVision מידע שעונה על השאלה.",
            route: "semantic",
            status: "no_evidence",
            sources: [],
            insufficient_evidence: true,
          }),
        ),
      ]);

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה בתקלות האחרונות?");

      expect(await screen.findByRole("note")).toHaveTextContent(
        "אין ל-CloudVision מידע מבוסס שעונה על השאלה הזו.",
      );
      expect(screen.queryByText(/^מקורות/)).not.toBeInTheDocument();
    });

    it("distinguishes an unbuilt index from an empty result", async () => {
      /*
       * The correction that matters most here. Telling someone CloudVision
       * found nothing, when in fact nothing was searched, is a false statement
       * about their data and points them at the wrong problem.
       */
      stubChat([
        jsonResponse(
          chatResponse({
            answer: "החיפוש הסמנטי אינו זמין כרגע.",
            route: "semantic",
            status: "retrieval_unavailable",
            insufficient_evidence: true,
          }),
        ),
      ]);

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה בפעילויות האחרונות?");

      const note = await screen.findByRole("note");
      expect(note).toHaveTextContent("החיפוש הסמנטי אינו זמין כרגע");
      expect(note).toHaveTextContent("זו אינה אמירה שאין נתונים");
      expect(note).not.toHaveTextContent("אין ל-CloudVision מידע מבוסס");
    });

    it("shows a partial hybrid answer as partial, not as a failure", async () => {
      stubChat([
        jsonResponse(
          chatResponse({
            answer: "שלוש פעילויות.",
            route: "hybrid",
            status: "partial",
            sources: [structuredSource],
            insufficient_evidence: false,
          }),
        ),
      ]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות ביצע צוות פלטפורמה ומה קרה בהן?");

      const note = await screen.findByRole("note");
      expect(note).toHaveTextContent("תשובה חלקית");
      // The authoritative half survives and is still shown as evidence.
      expect(screen.getByText("תוצאת מסד נתונים")).toBeInTheDocument();
    });

    it("says a named record does not exist rather than showing another", async () => {
      stubChat([
        jsonResponse(
          chatResponse({
            answer: "לא מצאתי את CHG0099999 בנתונים הקיימים.",
            route: "semantic",
            status: "record_not_found",
            sources: [],
            insufficient_evidence: true,
          }),
        ),
      ]);

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0099999?");

      expect(await screen.findByRole("note")).toHaveTextContent("אינה קיימת בנתונים הקיימים");
      expect(screen.queryByText(/^מקורות/)).not.toBeInTheDocument();
    });

    it("reports an unusable model reply without showing it", async () => {
      stubChat([
        jsonResponse(
          chatResponse({
            answer: "קיבלתי תשובה לא תקינה משירות ה-AI.",
            route: "semantic",
            status: "invalid_model_response",
            sources: [],
            insufficient_evidence: true,
          }),
        ),
      ]);

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה בפעילויות האחרונות?");

      expect(await screen.findByRole("note")).toHaveTextContent("תשובה לא תקינה");
    });

    it("renders a deterministic structured answer as a normal answer", async () => {
      /*
       * The model was unavailable and PostgreSQL answered anyway. The number
       * is authoritative and complete, so the turn must not be dressed up as
       * a failure - no warning, and the structured evidence still shown.
       */
      stubChat([
        jsonResponse(
          chatResponse({
            answer: "כמות הפעילויות: 17",
            route: "structured",
            status: "answered",
            sources: [structuredSource],
            insufficient_evidence: false,
          }),
        ),
      ]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו היום?");

      expect(await screen.findByText(readsAs("כמות הפעילויות: 17"))).toBeInTheDocument();
      // The number is the answer, so it is set apart.
      expect(screen.getByText("17")).toHaveClass("answer-text__figure");
      expect(screen.queryByRole("note")).not.toBeInTheDocument();
      expect(screen.getByText("תוצאת מסד נתונים")).toBeInTheDocument();
    });

    it("shows no notice at all on a fully grounded answer", async () => {
      stubChat([jsonResponse(chatResponse({ status: "answered", sources: [recordSource] }))]);

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0012345?");

      await screen.findByText("היו ארבע פעילויות החודש.");
      expect(screen.queryByRole("note")).not.toBeInTheDocument();
    });
  });

  describe("failure", () => {
    it("keeps the question and offers a retry when the request fails", async () => {
      stubChat([new TypeError("Failed to fetch")]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("השאלה לא נשלחה");
      expect(within(alert).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
    });

    it("treats an unreadable success body as a failure rather than crashing", async () => {
      // A 2xx whose body is not JSON parses to nothing. That has to land on
      // the error path, not in the success handler with undefined in hand.
      stubChat([
        new Response("not json at all", {
          status: 200,
          headers: { "Content-Type": "text/plain" },
        }),
      ]);

      renderWithProviders(<AiHomePage />);
      await ask("כמה פעילויות היו החודש?");

      expect(await screen.findByRole("alert")).toHaveTextContent("השאלה לא נשלחה");
    });

    it("answers the retried question without duplicating it", async () => {
      stubChat([new TypeError("Failed to fetch")]);

      renderWithProviders(<AiHomePage />);
      const user = await ask("כמה פעילויות היו החודש?");

      stubChat([jsonResponse(chatResponse())]);
      await user.click(await screen.findByRole("button", { name: "נסה שוב" }));

      expect(await screen.findByText("היו ארבע פעילויות החודש.")).toBeInTheDocument();
      expect(screen.getAllByText("כמה פעילויות היו החודש?")).toHaveLength(1);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  describe("follow-up", () => {
    it("continues the same conversation on the next question", async () => {
      stubChat([
        jsonResponse(chatResponse({ conversation_id: 42, answer: "תשובה ראשונה" })),
        jsonResponse(chatResponse({ conversation_id: 42, answer: "תשובה שנייה" })),
      ]);

      renderWithProviders(<AiHomePage />);
      const user = await ask("מה קרה ב-CHG0012345?");
      await screen.findByText("תשובה ראשונה");

      await user.type(screen.getByLabelText("שאלה לעוזר"), "ומה הסטטוס שלו עכשיו?");
      await user.click(screen.getByRole("button", { name: "שלח" }));
      await screen.findByText("תשובה שנייה");

      expect(chatCalls()).toHaveLength(2);
      const first = JSON.parse(String(chatCalls()[0]![1]?.body));
      const second = JSON.parse(String(chatCalls()[1]![1]?.body));

      // The first turn opens the conversation; the second must join it, or
      // every question would be read with no idea what "שלו" referred to.
      expect(first.conversation_id).toBeNull();
      expect(second.conversation_id).toBe(42);
    });

    it("keeps both turns on screen", async () => {
      stubChat([
        jsonResponse(chatResponse({ answer: "תשובה ראשונה" })),
        jsonResponse(chatResponse({ answer: "תשובה שנייה" })),
      ]);

      renderWithProviders(<AiHomePage />);
      const user = await ask("שאלה ראשונה");
      await screen.findByText("תשובה ראשונה");

      await user.type(screen.getByLabelText("שאלה לעוזר"), "שאלה שנייה");
      await user.click(screen.getByRole("button", { name: "שלח" }));

      expect(await screen.findByText("תשובה שנייה")).toBeInTheDocument();
      expect(screen.getByText("תשובה ראשונה")).toBeInTheDocument();
      expect(screen.getByText("שאלה ראשונה")).toBeInTheDocument();
    });
  });

  describe("readiness", () => {
    /**
     * The page used to look completely healthy until the first question came
     * back "שירות ה-AI אינו זמין כרגע" - one sentence covering four unrelated
     * situations. These tests are about telling them apart, before anyone
     * asks anything.
     */

    function open(readiness: Partial<AIReadiness>) {
      stubChat([jsonResponse(chatResponse())], readinessResponse(readiness));
      renderWithProviders(<AiHomePage />);
    }

    it("says nothing at all when everything is ready", async () => {
      open({});

      await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
      // A banner that appeared when there was nothing to report would be
      // trained-away noise by the second demo.
      expect(screen.queryByLabelText("מצב שירותי ה-AI")).not.toBeInTheDocument();
    });

    it("explains a missing gateway before a question is asked", async () => {
      open({
        assistant_ready: false,
        reasons: ["llm_not_configured"],
        components: [{ name: "llm", state: "not_configured", reason: "llm_not_configured" }],
      });

      const banner = await screen.findByLabelText("מצב שירותי ה-AI");
      expect(within(banner).getByText(/לא הוגדר שירות מודל שפה/)).toBeInTheDocument();
      // The code is shown beside the sentence: an operator greps for it.
      expect(within(banner).getByText("llm_not_configured")).toBeInTheDocument();
    });

    it("distinguishes a missing index from a missing model", async () => {
      open({
        assistant_ready: false,
        reasons: ["rag_index_unavailable"],
        components: [{ name: "rag_index", state: "unavailable", reason: "rag_index_unavailable" }],
      });

      const banner = await screen.findByLabelText("מצב שירותי ה-AI");
      expect(within(banner).getByText(/לא נבנה אינדקס חיפוש/)).toBeInTheDocument();
      expect(within(banner).queryByText(/לא הוגדר שירות מודל שפה/)).not.toBeInTheDocument();
    });

    it("warns that the deterministic backend is not semantic", async () => {
      open({
        assistant_ready: true,
        reasons: ["embedding_backend_not_production_ready"],
        components: [{ name: "embedding", state: "degraded" }],
      });

      const banner = await screen.findByLabelText("מצב שירותי ה-AI");
      // Ready, and still worth saying: the answers will be grounded in
      // records retrieved in an order that means nothing.
      expect(within(banner).getByText(/העוזר פעיל, אך באיכות מופחתת/)).toBeInTheDocument();
      expect(within(banner).getByText(/אינו סמנטי/)).toBeInTheDocument();
    });

    it("never blocks the composer on readiness", async () => {
      open({ assistant_ready: false, reasons: ["llm_not_configured"] });

      await screen.findByLabelText("מצב שירותי ה-AI");
      // Structured questions are still answered from PostgreSQL with no model
      // involved, so disabling input would remove a working half of the page.
      const input = screen.getByLabelText("שאלה לעוזר");
      expect(input).toBeEnabled();

      await userEvent.setup().type(input, "כמה פעילויות היו החודש?");

      // Send is gated on there being something to send, and on nothing else.
      expect(screen.getByRole("button", { name: "שלח" })).toBeEnabled();
    });

    it("says nothing when the readiness call itself fails", async () => {
      vi.mocked(fetch).mockImplementation(async (input: RequestInfo | URL) => {
        if (String(input).includes("/ai/readiness")) {
          throw new TypeError("Failed to fetch");
        }
        return jsonResponse(chatResponse());
      });
      renderWithProviders(<AiHomePage />);

      await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
      // The one component whose job is to render when something else is
      // wrong must never be the thing that breaks the page.
      expect(screen.queryByLabelText("מצב שירותי ה-AI")).not.toBeInTheDocument();
      expect(screen.getByLabelText("שאלה לעוזר")).toBeEnabled();
    });
  });
});
