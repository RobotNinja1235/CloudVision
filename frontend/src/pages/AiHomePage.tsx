import { useCallback } from "react";
import { Navigate, matchPath, useLocation, useNavigate } from "react-router-dom";

import { AssistantChat } from "@/features/ai/AssistantChat";
import { ReadinessBanner } from "@/features/ai/ReadinessBanner";
import { SessionSidebar } from "@/features/ai/SessionSidebar";
import { AI_PATH, sessionPath } from "@/features/ai/sessionPath";

/**
 * The AI page: chat history beside one conversation.
 *
 * **The conversation on screen is the address.** `/ai` is the new chat and `/ai/12` is
 * conversation 12, so every conversation in the history can be opened in a tab, bookmarked, sent
 * to somebody, and reached again with the back button. Two things change it - the sidebar, by
 * opening a session (a link, so it is also an address a person can copy), and the assistant, by
 * starting one from a question - and both do it by moving the address, which is what lets them
 * agree without either knowing about the other.
 *
 * A first question moves `/ai` to `/ai/12` by *replacing* the entry, not adding one: the empty chat
 * it left is not a place the back button should return to. An address that names no conversation
 * (`/ai/abc`) is sent to the new chat; one that names a conversation that is gone is shown the
 * assistant's own "השיחה הזו לא נטענה".
 *
 * `null` is the new chat: an empty view with the history intact beside it.
 * Nothing is written when a new chat begins. A conversation exists once
 * somebody asks something, which is what keeps the sidebar free of empty
 * threads a visitor opened and never used.
 *
 * `dir="rtl"` is set on the page rather than the document, matching how this
 * page has declared its direction since Phase 11.
 */
export function AiHomePage() {
  const { pathname } = useLocation();
  const navigate = useNavigate();

  const named = matchPath(`${AI_PATH}/:sessionId`, pathname)?.params.sessionId;
  const sessionId = named !== undefined && /^[1-9]\d*$/.test(named) ? Number(named) : null;

  const newChat = useCallback(() => navigate(AI_PATH), [navigate]);
  const conversationStarted = useCallback(
    (id: number) => navigate(sessionPath(id), { replace: true }),
    [navigate],
  );
  const conversationDeleted = useCallback(() => navigate(AI_PATH, { replace: true }), [navigate]);

  if (named !== undefined && sessionId === null) {
    return <Navigate to={AI_PATH} replace />;
  }

  return (
    <main className="page page--ai" dir="rtl" lang="he">
      <SessionSidebar
        activeSessionId={sessionId}
        onNewChat={newChat}
        // Deleting the conversation on screen leaves the reader looking at a
        // transcript that is no longer in their history. Returning to a new
        // chat is the only state that is still true.
        onActiveSessionDeleted={conversationDeleted}
      />

      <div className="ai-main">
        {/* Above the conversation, because the answer to "why did it say
            that" has to arrive before the answer that prompts the question. */}
        <ReadinessBanner />
        <AssistantChat sessionId={sessionId} onConversationStarted={conversationStarted} />
      </div>
    </main>
  );
}
