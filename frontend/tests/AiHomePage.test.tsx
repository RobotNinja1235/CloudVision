import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AiHomePage } from "@/pages/AiHomePage";
import type { ChatResponse } from "@/types/assistant";

import { jsonResponse, renderWithProviders } from "./testUtils";

function chatResponse(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    conversation_id: 11,
    message_id: 22,
    answer: "היו ארבעה שינויים החודש.",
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
  operation: "count_records",
  source_table: "change_request",
  value: 4,
  contributing_count: 4,
  time_range: { label: "החודש", start: null, end: null, axis: "created" },
};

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

      expect(screen.getByText(/שאל שאלה על הנתונים של CloudVision/)).toBeInTheDocument();
      expect(vi.mocked(fetch)).not.toHaveBeenCalled();
    });
  });

  describe("asking a question", () => {
    it("shows the question immediately and the answer when it arrives", async () => {
      vi.mocked(fetch).mockResolvedValue(jsonResponse(chatResponse()));

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      expect(await screen.findByText("היו ארבעה שינויים החודש.")).toBeInTheDocument();
      expect(screen.getByText("כמה שינויים היו החודש?")).toBeInTheDocument();
    });

    it("posts the question to the chat endpoint", async () => {
      vi.mocked(fetch).mockResolvedValue(jsonResponse(chatResponse()));

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalled());
      const [url, init] = vi.mocked(fetch).mock.calls[0]!;
      expect(String(url)).toMatch(/\/api\/ai\/chat$/);
      expect(init?.method).toBe("POST");
      expect(JSON.parse(String(init?.body))).toMatchObject({
        message: "כמה שינויים היו החודש?",
      });
    });

    it("shows a loading state while the turn runs", async () => {
      vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      expect(await screen.findByRole("status")).toHaveTextContent("מחפש תשובה מבוססת…");
    });

    it("clears the composer after sending", async () => {
      vi.mocked(fetch).mockResolvedValue(jsonResponse(chatResponse()));

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      await screen.findByText("היו ארבעה שינויים החודש.");
      expect(screen.getByLabelText("שאלה לעוזר")).toHaveValue("");
    });

    it("refuses to send an empty question", () => {
      renderWithProviders(<AiHomePage />);

      expect(screen.getByRole("button", { name: "שלח" })).toBeDisabled();
    });

    it("sends on Enter and adds a line on Shift+Enter", async () => {
      vi.mocked(fetch).mockResolvedValue(jsonResponse(chatResponse()));
      const user = userEvent.setup();

      renderWithProviders(<AiHomePage />);
      const input = screen.getByLabelText("שאלה לעוזר");

      await user.type(input, "שורה אחת{Shift>}{Enter}{/Shift}שורה שנייה");
      expect(input).toHaveValue("שורה אחת\nשורה שנייה");
      expect(vi.mocked(fetch)).not.toHaveBeenCalled();

      await user.type(input, "{Enter}");
      await waitFor(() => expect(vi.mocked(fetch)).toHaveBeenCalledTimes(1));
    });
  });

  describe("evidence", () => {
    it("renders a source card for a retrieved record", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(chatResponse({ route: "semantic", sources: [recordSource] })),
      );

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0012345?");

      expect(await screen.findByText("מקורות (1)")).toBeInTheDocument();
      expect(screen.getByText("S1")).toBeInTheDocument();
      expect(screen.getByText("database migration")).toBeInTheDocument();
    });

    it("keeps a record number readable inside the Hebrew line", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(chatResponse({ route: "semantic", sources: [recordSource] })),
      );

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0012345?");

      // Explicit direction, so the bidirectional algorithm cannot reorder an
      // identifier that is meaningless when reversed.
      const reference = await screen.findByText("CHG0012345");
      expect(reference).toHaveAttribute("dir", "ltr");
    });

    it("hides source detail until it is asked for", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(chatResponse({ route: "semantic", sources: [recordSource] })),
      );

      renderWithProviders(<AiHomePage />);
      const user = await ask("מה קרה ב-CHG0012345?");

      const toggle = await screen.findByRole("button", { expanded: false });
      expect(screen.queryByText("דור אינדקס")).not.toBeVisible();

      await user.click(toggle);
      expect(await screen.findByText("דור אינדקס")).toBeVisible();
      expect(screen.getByText("7")).toBeInTheDocument();
    });

    it("presents a computed number as a database result", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(chatResponse({ route: "structured", sources: [structuredSource] })),
      );

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      expect(await screen.findByText("תוצאת מסד נתונים")).toBeInTheDocument();
      expect(screen.getByText("Q1")).toBeInTheDocument();
    });

    it("labels which subsystem answered", async () => {
      vi.mocked(fetch).mockResolvedValue(jsonResponse(chatResponse({ route: "structured" })));

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      expect(await screen.findByText("חישוב מהמסד")).toBeInTheDocument();
    });
  });

  describe("outcome states", () => {
    it("marks an answer CloudVision could not support", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(
          chatResponse({
            answer: "אין ל-CloudVision מידע שעונה על השאלה.",
            route: "semantic",
            status: "no_evidence",
            sources: [],
            insufficient_evidence: true,
          }),
        ),
      );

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
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(
          chatResponse({
            answer: "החיפוש הסמנטי אינו זמין כרגע.",
            route: "semantic",
            status: "retrieval_unavailable",
            insufficient_evidence: true,
          }),
        ),
      );

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה בשינויים האחרונים?");

      const note = await screen.findByRole("note");
      expect(note).toHaveTextContent("החיפוש הסמנטי אינו זמין כרגע");
      expect(note).toHaveTextContent("זו אינה אמירה שאין נתונים");
      expect(note).not.toHaveTextContent("אין ל-CloudVision מידע מבוסס");
    });

    it("shows a partial hybrid answer as partial, not as a failure", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(
          chatResponse({
            answer: "שלושה שינויים.",
            route: "hybrid",
            status: "partial",
            sources: [structuredSource],
            insufficient_evidence: false,
          }),
        ),
      );

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים עשה צוות פלטפורמה ומה קרה בהם?");

      const note = await screen.findByRole("note");
      expect(note).toHaveTextContent("תשובה חלקית");
      // The authoritative half survives and is still shown as evidence.
      expect(screen.getByText("תוצאת מסד נתונים")).toBeInTheDocument();
    });

    it("says a named record does not exist rather than showing another", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(
          chatResponse({
            answer: "לא מצאתי את CHG0099999 בנתונים הקיימים.",
            route: "semantic",
            status: "record_not_found",
            sources: [],
            insufficient_evidence: true,
          }),
        ),
      );

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0099999?");

      expect(await screen.findByRole("note")).toHaveTextContent("אינה קיימת בנתונים הקיימים");
      expect(screen.queryByText(/^מקורות/)).not.toBeInTheDocument();
    });

    it("reports an unusable model reply without showing it", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(
          chatResponse({
            answer: "קיבלתי תשובה לא תקינה משירות ה-AI.",
            route: "semantic",
            status: "invalid_model_response",
            sources: [],
            insufficient_evidence: true,
          }),
        ),
      );

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה בשינויים האחרונים?");

      expect(await screen.findByRole("note")).toHaveTextContent("תשובה לא תקינה");
    });

    it("renders a deterministic structured answer as a normal answer", async () => {
      /*
       * The model was unavailable and PostgreSQL answered anyway. The number
       * is authoritative and complete, so the turn must not be dressed up as
       * a failure - no warning, and the structured evidence still shown.
       */
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(
          chatResponse({
            answer: "כמות השינויים: 17",
            route: "structured",
            status: "answered",
            sources: [structuredSource],
            insufficient_evidence: false,
          }),
        ),
      );

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו היום?");

      expect(await screen.findByText("כמות השינויים: 17")).toBeInTheDocument();
      expect(screen.queryByRole("note")).not.toBeInTheDocument();
      expect(screen.getByText("תוצאת מסד נתונים")).toBeInTheDocument();
    });

    it("shows no notice at all on a fully grounded answer", async () => {
      vi.mocked(fetch).mockResolvedValue(
        jsonResponse(chatResponse({ status: "answered", sources: [recordSource] })),
      );

      renderWithProviders(<AiHomePage />);
      await ask("מה קרה ב-CHG0012345?");

      await screen.findByText("היו ארבעה שינויים החודש.");
      expect(screen.queryByRole("note")).not.toBeInTheDocument();
    });
  });

  describe("failure", () => {
    it("keeps the question and offers a retry when the request fails", async () => {
      vi.mocked(fetch).mockRejectedValue(new TypeError("Failed to fetch"));

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      const alert = await screen.findByRole("alert");
      expect(alert).toHaveTextContent("לא הצלחתי לשלוח את השאלה");
      expect(within(alert).getByRole("button", { name: "נסה שוב" })).toBeInTheDocument();
    });

    it("treats an unreadable success body as a failure rather than crashing", async () => {
      // A 2xx whose body is not JSON parses to nothing. That has to land on
      // the error path, not in the success handler with undefined in hand.
      vi.mocked(fetch).mockResolvedValue(
        new Response("not json at all", {
          status: 200,
          headers: { "Content-Type": "text/plain" },
        }),
      );

      renderWithProviders(<AiHomePage />);
      await ask("כמה שינויים היו החודש?");

      expect(await screen.findByRole("alert")).toHaveTextContent("לא הצלחתי לשלוח את השאלה");
    });

    it("answers the retried question without duplicating it", async () => {
      vi.mocked(fetch).mockRejectedValueOnce(new TypeError("Failed to fetch"));

      renderWithProviders(<AiHomePage />);
      const user = await ask("כמה שינויים היו החודש?");

      vi.mocked(fetch).mockResolvedValue(jsonResponse(chatResponse()));
      await user.click(await screen.findByRole("button", { name: "נסה שוב" }));

      expect(await screen.findByText("היו ארבעה שינויים החודש.")).toBeInTheDocument();
      expect(screen.getAllByText("כמה שינויים היו החודש?")).toHaveLength(1);
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  describe("follow-up", () => {
    it("continues the same conversation on the next question", async () => {
      vi.mocked(fetch)
        .mockResolvedValueOnce(
          jsonResponse(chatResponse({ conversation_id: 42, answer: "תשובה ראשונה" })),
        )
        .mockResolvedValueOnce(
          jsonResponse(chatResponse({ conversation_id: 42, answer: "תשובה שנייה" })),
        );

      renderWithProviders(<AiHomePage />);
      const user = await ask("מה קרה ב-CHG0012345?");
      await screen.findByText("תשובה ראשונה");

      await user.type(screen.getByLabelText("שאלה לעוזר"), "ומה הסטטוס שלו עכשיו?");
      await user.click(screen.getByRole("button", { name: "שלח" }));
      await screen.findByText("תשובה שנייה");

      expect(vi.mocked(fetch)).toHaveBeenCalledTimes(2);
      const first = JSON.parse(String(vi.mocked(fetch).mock.calls[0]![1]?.body));
      const second = JSON.parse(String(vi.mocked(fetch).mock.calls[1]![1]?.body));

      // The first turn opens the conversation; the second must join it, or
      // every question would be read with no idea what "שלו" referred to.
      expect(first.conversation_id).toBeNull();
      expect(second.conversation_id).toBe(42);
    });

    it("keeps both turns on screen", async () => {
      vi.mocked(fetch)
        .mockResolvedValueOnce(jsonResponse(chatResponse({ answer: "תשובה ראשונה" })))
        .mockResolvedValueOnce(jsonResponse(chatResponse({ answer: "תשובה שנייה" })));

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
});
