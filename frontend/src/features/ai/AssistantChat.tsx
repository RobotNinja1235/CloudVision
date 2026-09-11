import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { useChat } from "@/api/assistant";
import { SESSION_DETAIL_QUERY_KEY, SESSION_LIST_QUERY_KEY, useSession } from "@/api/sessions";
import type { ChatTurn } from "@/types/assistant";

import { AiHero } from "./AiHero";
import { AiSuggestions } from "./AiSuggestions";
import { ChatMessage } from "./ChatMessage";
import { Composer } from "./Composer";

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
  const counter = useRef(0);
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
    setTurns(
      messages.map((message) => ({
        key: `stored-${message.message_id}`,
        role: message.role,
        content: message.content,
        route: message.route,
        status: message.status,
        insufficientEvidence: message.insufficient_evidence,
        sources: message.sources,
      })),
    );
    setDisplayedSessionId(restored.data.id ?? sessionId);
  }, [needsRestore, restored.data, sessionId]);

  const send = useCallback(
    (message: string) => {
      setFailedQuestion(null);
      setTurns((current) => [...current, { key: nextKey("user"), role: "user", content: message }]);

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
                route: response.route,
                status: response.status,
                insufficientEvidence: response.insufficient_evidence,
                sources: response.sources,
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
    [chat, client, nextKey, onConversationStarted, sessionId],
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

  const empty = turns.length === 0 && !chat.isPending;

  return (
    <section className="chat" aria-label="שיחה עם העוזר">
      <div className="chat__transcript" aria-live="polite">
        {/* The hero is the empty state. Once there are turns it would be
            pushing the answer somebody is reading off the top of the page. */}
        {empty ? <AiHero /> : null}

        {needsRestore && restored.isError ? (
          <p className="chat__error" role="alert">
            לא הצלחתי לטעון את השיחה הזו.
          </p>
        ) : null}

        {turns.map((turn) => (
          <ChatMessage key={turn.key} turn={turn} />
        ))}

        {chat.isPending ? (
          <p className="chat__pending" role="status">
            מחפש תשובה מבוססת…
          </p>
        ) : null}

        {failedQuestion !== null ? (
          <div className="chat__error" role="alert">
            <p>לא הצלחתי לשלוח את השאלה. בדוק את החיבור ל-CloudVision.</p>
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
