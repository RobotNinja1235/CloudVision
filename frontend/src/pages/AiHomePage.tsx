import { useCallback, useState } from "react";

import { AssistantChat } from "@/features/ai/AssistantChat";
import { KnowledgeLibraryDialog } from "@/features/ai/KnowledgeLibraryDialog";
import { ReadinessBanner } from "@/features/ai/ReadinessBanner";
import { SessionSidebar } from "@/features/ai/SessionSidebar";

/**
 * The AI page: chat history beside one conversation.
 *
 * The page owns the conversation identity because two things change it - the
 * sidebar, by opening a session, and the assistant, by starting one from a
 * question. Holding it here is what lets those agree without either knowing
 * about the other.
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
  const [sessionId, setSessionId] = useState<number | null>(null);

  const openSession = useCallback((id: number) => setSessionId(id), []);
  const newChat = useCallback(() => setSessionId(null), []);
  const conversationStarted = useCallback((id: number) => setSessionId(id), []);

  return (
    <main className="page page--ai" dir="rtl" lang="he">
      <SessionSidebar
        activeSessionId={sessionId}
        onOpenSession={openSession}
        onNewChat={newChat}
        // Deleting the conversation on screen leaves the reader looking at a
        // transcript that is no longer in their history. Returning to a new
        // chat is the only state that is still true.
        onActiveSessionDeleted={newChat}
      />

      <KnowledgeLibraryDialog />

      <div className="ai-main">
        {/* Above the conversation, because the answer to "why did it say
            that" has to arrive before the answer that prompts the question. */}
        <ReadinessBanner />
        <AssistantChat sessionId={sessionId} onConversationStarted={conversationStarted} />
      </div>
    </main>
  );
}
