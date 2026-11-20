/**
 * The AI page's design, as far as a test without a browser can hold it.
 *
 * jsdom does not load the stylesheet or lay anything out, so what a page *looks* like is checked
 * in a real browser. What these pin is what that look rests on, which is where the design is
 * actually decided and where it quietly regresses: the structure the stylesheet is written
 * against (an avatar and a bubble per turn, the empty page and the conversation as two states of
 * one layout), the behaviour that makes a long conversation usable (the view follows the latest
 * answer), and the one thing the owner's reference replaced outright - the wallpaper - which a
 * future edit could bring back without any test noticing.
 */

import { readFileSync } from "node:fs";
import { join } from "node:path";

import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AiHomePage } from "@/pages/AiHomePage";
import type { ChatResponse } from "@/types/assistant";

import { jsonResponse, renderWithProviders } from "./testUtils";

const STYLESHEET = readFileSync(join(__dirname, "..", "src", "styles", "global.css"), "utf8");

function answer(overrides: Partial<ChatResponse> = {}): ChatResponse {
  return {
    conversation_id: 11,
    message_id: 22,
    answer: "היו ארבע פעילויות החודש.",
    route: "semantic",
    status: "answered",
    sources: [],
    insufficient_evidence: false,
    model: { name: "stub", version: null },
    timings_ms: { planning: 1, structured: 0, retrieval: 1, generation: 1, total: 3 },
    ...overrides,
  };
}

function stubServer(chat: ChatResponse = answer()) {
  vi.mocked(fetch).mockImplementation(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/ai/readiness")) {
      return jsonResponse({ assistant_ready: true, database: "ok", reasons: [], components: [] });
    }
    if (url.includes("/ai/sessions")) {
      return jsonResponse({ sessions: [], total: 0, limit: 30, offset: 0, has_more: false });
    }
    return jsonResponse(chat);
  });
}

async function ask(question: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("שאלה לעוזר"), question);
  await user.click(screen.getByRole("button", { name: "שלח" }));
  return user;
}

describe("the stylesheet", () => {
  /** The declarations of the rule whose selector is exactly `selector`, comments aside. */
  function declarationsOf(selector: string): string {
    const source = STYLESHEET.replace(/\/\*[\s\S]*?\*\//g, "");
    const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const match = new RegExp(`(?:^|[}\\n])\\s*${escaped}\\s*\\{([^}]*)\\}`).exec(source);
    expect(match?.[1], `no rule for ${selector}`).toBeDefined();
    return match?.[1] ?? "";
  }

  it("keeps the old wallpaper off the page frame and the history column", () => {
    // The artwork of Phases 16.1 and 17.1 is gone. The frame stays a flat surface; the only
    // picture is the owner's soft pastel wash, and it sits behind the conversation pane alone.
    const page = declarationsOf(".page--ai");
    expect(page).not.toMatch(/background-image/);
    expect(page).not.toMatch(/url\(/);
    expect(STYLESHEET).not.toContain("ai-background.png");
  });

  it("puts the owner's soft background behind the conversation pane", () => {
    const main = declarationsOf(".ai-main");
    expect(main).toMatch(/url\("\.\.\/assets\/backgrounds\/ai-background\.jpg"\)/);
    expect(main).toMatch(/cover/);
  });

  it("is a calm, light surface", () => {
    expect(declarationsOf(".page--ai")).toMatch(/background-color:\s*var\(--ai-surface\)/);
    expect(STYLESHEET).toMatch(/--ai-surface:\s*#ffffff/);
  });

  it("never reads the reduced-motion setting, because the owner asked for the motion to run", () => {
    const aiPart = STYLESHEET.slice(STYLESHEET.indexOf("The AI page\n"));
    expect(aiPart.slice(0, aiPart.indexOf("The Big Project page"))).not.toMatch(
      /prefers-reduced-motion/,
    );
  });
});

describe("the AI page", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  describe("one layout, two states", () => {
    it("is a greeting before anything is asked and a conversation after", async () => {
      stubServer();
      renderWithProviders(<AiHomePage />);

      expect(document.querySelector(".chat")).toHaveClass("chat--empty");

      await ask("מה קרה החודש?");
      await screen.findByText("היו ארבע פעילויות החודש.");

      expect(document.querySelector(".chat")).toHaveClass("chat--active");
      expect(document.querySelector(".chat")).not.toHaveClass("chat--empty");
    });

    it("offers five example questions, the last about the technology rather than the company", () => {
      stubServer();
      renderWithProviders(<AiHomePage />);

      const labels = [...document.querySelectorAll(".ai-suggestions__label")].map(
        (element) => element.textContent,
      );
      expect(labels).toHaveLength(5);
      expect(labels.at(-1)).toBe("מה זה Kubernetes?");
    });

    it("asks the Kubernetes example as written", async () => {
      stubServer();
      renderWithProviders(<AiHomePage />);

      await userEvent.click(screen.getByRole("button", { name: /מה זה Kubernetes/ }));

      await waitFor(() => {
        const sent = vi
          .mocked(fetch)
          .mock.calls.filter(([url]) => String(url).includes("/ai/chat"))
          .map(([, init]) => JSON.parse(String(init?.body)).message);
        expect(sent).toEqual(["מה זה Kubernetes?"]);
      });
    });

    it("does not show the removed answer quality control", () => {
      stubServer();
      renderWithProviders(<AiHomePage />);
      expect(document.querySelector(".ai-quality")).toBeNull();
    });
  });

  describe("a turn", () => {
    it("starts with an avatar, for the person and for the assistant", async () => {
      stubServer();
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      await screen.findByText("היו ארבע פעילויות החודש.");

      const [question, reply] = [...document.querySelectorAll(".chat-message")];
      expect(question).toHaveClass("chat-message--user");
      expect(reply).toHaveClass("chat-message--assistant");
      for (const turn of [question, reply]) {
        const avatar = turn?.querySelector(".chat-message__avatar");
        expect(avatar).not.toBeNull();
        expect(avatar).toHaveAttribute("aria-hidden", "true");
        expect(avatar?.querySelector("svg")).not.toBeNull();
      }
    });

    it("says when a question was asked, under the question", async () => {
      stubServer();
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      await screen.findByText("היו ארבע פעילויות החודש.");

      const time = document.querySelector(".chat-message--user time") as HTMLElement;
      expect(time).not.toBeNull();
      expect(time).toHaveTextContent(/^היום, \d{2}:\d{2}$/);
      expect(Number.isNaN(Date.parse(time.getAttribute("datetime") ?? ""))).toBe(false);
    });

    it("signs the answer as CloudVision AI", async () => {
      stubServer();
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      await screen.findByText("היו ארבע פעילויות החודש.");

      expect(
        document.querySelector(".chat-message--assistant .chat-message__role"),
      ).toHaveTextContent("CloudVision AI");
    });

    it("asks nobody to rate the answer: no stars, no helpful line, no correctness form", async () => {
      // The rating feature was removed from the page and API.
      stubServer();
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      await screen.findByText("היו ארבע פעילויות החודש.");

      expect(screen.queryByText("התשובה עזרה?")).not.toBeInTheDocument();
      expect(screen.queryByText("הוסף משוב על נכונות התשובה")).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: /דירוג \d מתוך 5/ })).not.toBeInTheDocument();
      expect(screen.queryByText("★")).not.toBeInTheDocument();
      expect(document.querySelector(".chat-message__rating")).toBeNull();
    });

    it("does not label the person's own question", async () => {
      stubServer();
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      await screen.findByText("היו ארבע פעילויות החודש.");

      expect(document.querySelector(".chat-message--user .chat-message__header")).toBeNull();
      expect(screen.queryByText("אתה")).not.toBeInTheDocument();
    });

    it("shows a notice as a callout with a drawing, still announced as a note", async () => {
      stubServer(
        answer({
          answer: "אין מידע.",
          status: "no_evidence",
          insufficient_evidence: true,
        }),
      );
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      const note = await screen.findByRole("note");

      expect(note).toHaveClass("chat-message__notice--warn");
      expect(note.querySelector(".chat-message__notice-icon svg")).not.toBeNull();
    });

    it("draws no list of the sources under the answer (the owner, 2026-11-09)", async () => {
      stubServer(
        answer({
          sources: [
            {
              evidence_id: "S1",
              evidence_type: "semantic",
              source_kind: "servicenow",
              source_table: "incident",
              source_reference: "INC0012345",
            },
          ],
        }),
      );
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      await screen.findByText("היו ארבע פעילויות החודש.");

      expect(document.querySelector("details.answer-sources")).toBeNull();
    });
  });

  describe("following the conversation", () => {
    let scrolledIntoView: Element[];
    let scrolledTo: Array<{ element: Element; options: ScrollToOptions }>;

    beforeEach(() => {
      scrolledIntoView = [];
      scrolledTo = [];
      // jsdom lays nothing out and implements neither.
      Element.prototype.scrollIntoView = function (this: Element) {
        scrolledIntoView.push(this);
      };
      Element.prototype.scrollTo = function (this: Element, options?: ScrollToOptions | number) {
        scrolledTo.push({ element: this, options: (options ?? {}) as ScrollToOptions });
      } as typeof Element.prototype.scrollTo;
    });

    afterEach(() => {
      // @ts-expect-error - removing what the test installed
      delete Element.prototype.scrollIntoView;
      // @ts-expect-error - removing what the test installed
      delete Element.prototype.scrollTo;
    });

    it("brings a new question to the foot of the page", async () => {
      vi.mocked(fetch).mockImplementation(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/ai/chat")) return new Promise<Response>(() => {});
        if (url.includes("/ai/readiness")) {
          return jsonResponse({
            assistant_ready: true,
            database: "ok",
            reasons: [],
            components: [],
          });
        }
        return jsonResponse({ sessions: [], total: 0, limit: 30, offset: 0, has_more: false });
      });
      renderWithProviders(<AiHomePage />);

      await ask("מה קרה החודש?");
      await screen.findByRole("status");

      expect(
        scrolledTo.some(({ element }) => element === document.querySelector(".chat__transcript")),
      ).toBe(true);
    });

    it("reads an answer from its first line, with the question that prompted it just above", async () => {
      // jsdom lays nothing out, so the geometry is given: the transcript starts at 100, the
      // question at 340 and the transcript has already been scrolled 500 - where the reader
      // is taken can then be computed instead of guessed from which method was called.
      const TRANSCRIPT_TOP = 100;
      const QUESTION_TOP = 340;
      const SCROLLED = 500;
      const ROOM_ABOVE_THE_QUESTION = 16;
      const measured = Element.prototype.getBoundingClientRect;
      const scrolledBy = Object.getOwnPropertyDescriptor(Element.prototype, "scrollTop");
      Element.prototype.getBoundingClientRect = function (this: Element) {
        const top = this.classList.contains("chat__transcript")
          ? TRANSCRIPT_TOP
          : this.classList.contains("chat-message--user")
            ? QUESTION_TOP
            : 0;
        return {
          top,
          bottom: top,
          left: 0,
          right: 0,
          width: 0,
          height: 0,
          x: 0,
          y: top,
        } as DOMRect;
      };
      Object.defineProperty(Element.prototype, "scrollTop", {
        configurable: true,
        get(this: Element) {
          return this.classList.contains("chat__transcript") ? SCROLLED : 0;
        },
      });
      try {
        stubServer();
        renderWithProviders(<AiHomePage />);

        await ask("מה קרה החודש?");
        await screen.findByText("היו ארבע פעילויות החודש.");

        // The answer is read from its first line, with the question just above it: the transcript
        // - and only the transcript - is moved so that the question sits a little below its top.
        const transcript = document.querySelector(".chat__transcript");
        await waitFor(() =>
          expect(scrolledTo.at(-1)?.options.top).toBe(
            QUESTION_TOP - TRANSCRIPT_TOP + SCROLLED - ROOM_ABOVE_THE_QUESTION,
          ),
        );
        expect(scrolledTo.at(-1)?.element).toBe(transcript);
        expect(scrolledTo.every(({ element }) => element === transcript)).toBe(true);
        // Nothing around it slides: the page frame does not scroll, and moving the question into
        // view would have moved every ancestor too.
        expect(scrolledIntoView).toEqual([]);
      } finally {
        Element.prototype.getBoundingClientRect = measured;
        if (scrolledBy) Object.defineProperty(Element.prototype, "scrollTop", scrolledBy);
        else delete (Element.prototype as { scrollTop?: number }).scrollTop;
      }
    });
  });
});
