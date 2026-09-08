import { useCallback, useRef, useState } from "react";

import { useChat } from "@/api/assistant";
import type { ChatTurn } from "@/types/assistant";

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
 * `conversationId` is held here and sent with every subsequent question, which
 * is what makes a follow-up a follow-up. It is the only state carried between
 * turns: the records behind an answer are read again from the backend every
 * time, so an answer given a minute ago never becomes evidence for the next
 * one.
 */
export function AssistantChat() {
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [conversationId, setConversationId] = useState<number | null>(null);
  const [failedQuestion, setFailedQuestion] = useState<string | null>(null);
  const counter = useRef(0);
  const chat = useChat();

  const nextKey = useCallback((role: string) => {
    counter.current += 1;
    return `${role}-${counter.current}`;
  }, []);

  const send = useCallback(
    (message: string) => {
      setFailedQuestion(null);
      setTurns((current) => [...current, { key: nextKey("user"), role: "user", content: message }]);

      chat.mutate(
        { message, conversation_id: conversationId },
        {
          onSuccess: (response) => {
            setConversationId(response.conversation_id);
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
          },
          onError: () => {
            // Keep the question. Losing what someone typed because the
            // network blinked is a worse outcome than an error line.
            setFailedQuestion(message);
          },
        },
      );
    },
    [chat, conversationId, nextKey],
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
        {empty ? (
          <p className="chat__empty">
            שאל שאלה על הנתונים של CloudVision — פעילויות, תקלות, טיקטים, בקשות וצוותים.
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

      <Composer onSend={send} busy={chat.isPending} />
    </section>
  );
}
