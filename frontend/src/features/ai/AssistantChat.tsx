import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useChat } from "@/api/assistant";
import { SESSION_DETAIL_QUERY_KEY, SESSION_LIST_QUERY_KEY, useSession } from "@/api/sessions";
import type { ChatTurn } from "@/types/assistant";

import { AiHero } from "./AiHero";
import { AiSuggestions } from "./AiSuggestions";
import { ChatMessage } from "./ChatMessage";
import { Composer } from "./Composer";
import { flyBubble, type PendingFlight, type TurnOrigin } from "./motion";

/**
 * The conversation view.
 *
 * The user's turn is shown immediately and the assistant's is appended when it
 * arrives. That is optimistic about *display* only - nothing about the answer
 * is guessed at, and a failed turn leaves the question on screen with a retry
 * rather than silently discarding what the user typed.
 *
 * Since Phase 15.2 the conversation identity is owned by the page rather than
 * by this component, because the sidebar can change it: opening history means
 * loading a different conversation into the same view. What has not changed is
 * how a turn is taken. Continuing a session is `POST /ai/chat` with the id -
 * the same call the first question makes - so there is exactly one path that
 * plans, retrieves, generates and writes provenance.
 *
 * A restored conversation renders from what the backend returns, sources
 * included, so a reopened answer shows the evidence *it* cited rather than
 * whatever the conversation cited most recently.
 */

interface Props {
  /** The conversation on screen, or null for a new chat. */
  sessionId: number | null;
  /** A new conversation was created by asking something. */
  onConversationStarted: (id: number) => void;
}

export function AssistantChat({ sessionId, onConversationStarted }: Props) {
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null);
  /**
   * The conversation the turns on screen already belong to.
   *
   * This is what separates "the user opened history" from "the conversation
   * on screen just acquired an id by being answered". Both change
   * `sessionId`; only the first should replace what is displayed. Without the
   * distinction, answering a first question would fetch the transcript back
   * and overwrite the answer the user is reading with a narrower stored
   * projection of it - a flash, a wasted request, and source cards that lose
   * detail on the way through.
   */
  const [displayedSessionId, setDisplayedSessionId] = useState<number | null>(null);
  /**
   * How the conversation on screen arrived, for the stylesheet: a transcript opened from history
   * slides in from the list (`history`); anything else is being written (`live`).
   */
  const [arrival, setArrival] = useState<"history" | "live">("live");
  /** The greeting is still on its way out: it is drawn over the transcript until it has faded. */
  const [heroLeaving, setHeroLeaving] = useState(false);
  /** A question that has been sent and whose bubble has not yet been drawn travelling. */
  const flight = useRef<PendingFlight | null>(null);
  const counter = useRef(0);
  const transcript = useRef<HTMLDivElement | null>(null);
  /** The key of the last turn the view was last moved for, so only a *new* turn moves it. */
  const lastTurnShown = useRef<string | null>(null);
  const chat = useChat();
  const client = useQueryClient();
  const needsRestore = sessionId !== null && sessionId !== displayedSessionId;
  const restored = useSession(needsRestore ? sessionId : null);

  const nextKey = useCallback((role: string) => {
    counter.current += 1;
    return `${role}-${counter.current}`;
  }, []);

  // A new chat is an empty view. Nothing is deleted to produce it: the history
  // is untouched and the previous conversation is still in the sidebar.
  useEffect(() => {
    if (sessionId === null) {
      setTurns([]);
      setFailedQuestion(null);
      setDisplayedSessionId(null);
    }
  }, [sessionId]);

  // A reopened conversation renders from the server's transcript rather than
  // from anything held here, so what is on screen is what was persisted.
  useEffect(() => {
    if (!needsRestore || !restored.data) {
      return;
    }
    const messages = restored.data.messages ?? [];
    setFailedQuestion(null);
    setArrival("history");
    setTurns(
      messages.map((message) => ({
        key: `stored-${message.message_id}`,
        role: message.role,
        content: message.content,
        createdAt: message.created_at,
        route: message.route,
        status: message.status,
        insufficientEvidence: message.insufficient_evidence,
        sources: message.sources,
        messageId: message.message_id,
        conversationId: sessionId,
      })),
    );
    setDisplayedSessionId(restored.data.id ?? sessionId);
  }, [needsRestore, restored.data, sessionId]);

  const send = useCallback(
    (message: string, origin?: TurnOrigin) => {
      setFailedQuestion(null);
      setArrival("live");
      const key = nextKey("user");
      if (origin) {
        // The first question starts from the card pressed or the bar typed in; later ones from the
        // bar alone.
        flight.current = {
          turnKey: key,
          rect: origin.rect,
          kind:
            origin.kind === "suggestion" ? "suggestion" : turns.length > 0 ? "followup" : "typed",
        };
      }
      setTurns((current) => [
        ...current,
        {
          key,
          role: "user",
          content: message,
          createdAt: new Date().toISOString(),
          fresh: true,
        },
      ]);

      chat.mutate(
        { message, conversation_id: sessionId },
        {
          onSuccess: (response) => {
            // Adopt the id without asking for the transcript back: these
            // turns already are the conversation.
            setDisplayedSessionId(response.conversation_id);
            if (sessionId === null) {
              onConversationStarted(response.conversation_id);
            }
            setTurns((current) => [
              ...current,
              {
                key: nextKey("assistant"),
                role: "assistant",
                content: response.answer,
                createdAt: new Date().toISOString(),
                route: response.route,
                status: response.status,
                insufficientEvidence: response.insufficient_evidence,
                sources: response.sources,
                messageId: response.message_id,
                conversationId: response.conversation_id,
                fresh: true,
              },
            ]);
            // The history's ordering and this conversation's transcript both
            // changed. Refetching keeps the sidebar's "last activity" honest
            // without this component knowing how that is computed.
            void client.invalidateQueries({ queryKey: [SESSION_LIST_QUERY_KEY] });
            void client.invalidateQueries({
              queryKey: [SESSION_DETAIL_QUERY_KEY, response.conversation_id],
            });
          },
          onError: () => {
            // Keep the question. Losing what someone typed because the
            // network blinked is a worse outcome than an error line.
            setFailedQuestion(message);
          },
        },
      );
    },
    [chat, client, nextKey, onConversationStarted, sessionId, turns.length],
  );

  const retry = useCallback(() => {
    if (failedQuestion === null) {
      return;
    }
    const question = failedQuestion;
    setFailedQuestion(null);
    // Drop the unanswered question before re-sending, so the retry does not
    // leave the same text on screen twice.
    setTurns((current) => {
      const last = current[current.length - 1];
      return last && last.role === "user" && last.content === question
        ? current.slice(0, -1)
        : current;
    });
    send(question);
  }, [failedQuestion, send]);

  // What is in view follows what was just said. Without it a new answer lands below the fold of a
  // long conversation and the reader has to hunt for it: a question is brought to the bottom, and
  // an answer is read from its first line, with the question that prompted it just above.
  useEffect(() => {
    const element = transcript.current;
    const previous = lastTurnShown.current;
    const last = turns[turns.length - 1];
    lastTurnShown.current = last?.key ?? null;
    if (!element || !last || last.key === previous) {
      return;
    }
    // A conversation opened from history appears at once; one being written moves gradually. It
    // is being written when the turn that was last on screen is still there, now with more after it.
    const continued = previous !== null && turns.some((turn) => turn.key === previous);
    const behavior = continued ? "smooth" : "auto";
    if (last.role === "assistant") {
      const articles = element.querySelectorAll<HTMLElement>(".chat-message");
      const answer = articles[articles.length - 1];
      const before = answer?.previousElementSibling;
      const start = before?.classList.contains("chat-message--user") ? before : answer;
      start?.scrollIntoView?.({ block: "start", behavior });
    } else {
      element.scrollTo?.({ top: element.scrollHeight, behavior });
    }
  }, [turns]);

  // The progress line is the last thing on the page, so it is brought into view when it appears.
  useEffect(() => {
    if (chat.isPending) {
      const element = transcript.current;
      element?.scrollTo?.({ top: element.scrollHeight, behavior: "smooth" });
    }
  }, [chat.isPending]);

  const empty = turns.length === 0 && !chat.isPending;

  // The greeting does not vanish the instant something is asked or opened: it is kept, drawn over the
  // top of the transcript, while it fades and rises away - and the conversation takes its place at once.
  const wasEmpty = useRef(true);
  useEffect(() => {
    if (wasEmpty.current && !empty) {
      setHeroLeaving(true);
      const timer = window.setTimeout(() => setHeroLeaving(false), 560);
      wasEmpty.current = false;
      return () => window.clearTimeout(timer);
    }
    wasEmpty.current = empty;
    return undefined;
  }, [empty]);

  // A sent question's bubble travels from where it was asked: measured after the layout has put it
  // in its place and before the browser paints, so it never shows at rest first.
  useLayoutEffect(() => {
    const pending = flight.current;
    const element = transcript.current;
    if (!pending || !element) return;
    const turn = Array.from(element.querySelectorAll<HTMLElement>("[data-turn]")).find(
      (candidate) => candidate.dataset.turn === pending.turnKey,
    );
    const bubble = turn?.querySelector<HTMLElement>(".chat-message__bubble");
    if (!bubble) return;
    flight.current = null;
    flyBubble(bubble, pending);
  }, [turns]);

  // A history transcript that has finished arriving is a plain one again, so a turn written next is
  // not given the slide of the ones before it.
  useEffect(() => {
    if (arrival !== "history") return;
    const timer = window.setTimeout(() => setArrival("live"), 1500);
    return () => window.clearTimeout(timer);
  }, [arrival, displayedSessionId]);

  return (
    <section className={`chat chat--${empty ? "empty" : "active"}`} aria-label="שיחה עם העוזר">
      <div className="chat__transcript" aria-live="polite" ref={transcript} data-arrival={arrival}>
        {/* The hero is the empty state. Once there are turns it would be
            pushing the answer somebody is reading off the top of the page. */}
        {empty ? <AiHero /> : heroLeaving ? <AiHero leaving /> : null}

        {needsRestore && restored.isError ? (
          <p className="chat__error" role="alert">
            השיחה הזו לא נטענה.
          </p>
        ) : null}

        {turns.map((turn, index) => (
          <ChatMessage key={turn.key} turn={turn} index={index} />
        ))}

        {chat.isPending ? (
          <p className="chat__pending" role="status">
            מחפש תשובה מבוססת…
            <span className="chat__dots" aria-hidden="true">
              <span />
              <span />
              <span />
            </span>
          </p>
        ) : null}

        {failedQuestion !== null ? (
          <div className="chat__error" role="alert">
            <p>השאלה לא נשלחה. כדאי לבדוק את החיבור ל-CloudVision.</p>
            <button type="button" className="chat__retry" onClick={retry}>
              נסה שוב
            </button>
          </div>
        ) : null}
      </div>

      {/*
        The dock. A sibling of the scrolling transcript rather than an overlay
        on top of it, which is what makes "no message is hidden underneath"
        structural instead of a padding value somebody has to keep in step with
        the dock's height. It belongs to this pane, so it never reaches across
        the history sidebar or the global navigation either.
      */}
      <div className="ai-dock">
        <AiSuggestions onAsk={send} busy={chat.isPending} />
        <Composer onSend={send} busy={chat.isPending} />
      </div>
    </section>
  );
}
