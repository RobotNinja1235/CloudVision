import { AssistantChat } from "@/features/ai/AssistantChat";
import { ReadinessBanner } from "@/features/ai/ReadinessBanner";

/**
 * AI/Home - the assistant page.
 *
 * Focused on purpose. Phase 12 owns the global header, navigation and time
 * filter shell, and building a version of it here would be work Phase 12 has
 * to undo. What this page provides is the conversation and the room to wrap it
 * later.
 *
 * `dir="rtl"` is set on the page rather than the document so the rest of the
 * application - still English - is unaffected by this phase.
 */
export function AiHomePage() {
  return (
    <main className="page page--ai" dir="rtl" lang="he">
      <header className="page__header">
        <h1 className="page__title">CloudVision</h1>
        <p className="page__subtitle">שאל על הסביבה שלך. התשובות מבוססות על הנתונים הקיימים.</p>
      </header>
      {/* Above the conversation, because the answer to "why did it say that"
          has to arrive before the answer that prompts the question. */}
      <ReadinessBanner />
      <AssistantChat />
    </main>
  );
}
