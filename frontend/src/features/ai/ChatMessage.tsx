import type { ChatTurn } from "@/types/assistant";

import { SourceCard } from "./SourceCard";

/**
 * One turn in the conversation.
 *
 * Two things this component insists on.
 *
 * **A no-evidence answer is marked, not styled away.** When CloudVision held
 * nothing, the answer says so and the turn carries a visible notice. An answer
 * that looks identical whether or not it rested on evidence is the failure
 * this whole feature is built to avoid.
 *
 * **Technical terms stay readable.** Hebrew runs right to left and
 * `CHG0012345` does not. Identifiers are wrapped with an explicit direction so
 * the bidirectional algorithm cannot reorder them mid-sentence.
 */

const ROUTE_LABELS: Record<string, string> = {
  structured: "חישוב מהמסד",
  semantic: "חיפוש סמנטי",
  hybrid: "משולב",
  clarification: "בקשת הבהרה",
};

/**
 * What each outcome means, in the user's terms.
 *
 * Kept distinct rather than collapsed into one "no answer" notice. Telling
 * someone CloudVision found nothing when the index simply has not been built
 * is a false statement about their data, and it points them at the wrong
 * problem entirely.
 *
 * `tone` drives the styling: `warn` for "this is not a complete answer",
 * `info` for "this is an answer, with a caveat".
 */
const STATUS_NOTICES: Record<string, { tone: "warn" | "info"; text: string }> = {
  no_evidence: {
    tone: "warn",
    text: "אין ל-CloudVision מידע מבוסס שעונה על השאלה הזו.",
  },
  record_not_found: {
    tone: "warn",
    text: "הרשומה שביקשת אינה קיימת בנתונים הקיימים. לא הוצגו רשומות אחרות במקומה.",
  },
  retrieval_unavailable: {
    tone: "warn",
    text: "החיפוש הסמנטי אינו זמין כרגע — אין אינדקס פעיל. זו אינה אמירה שאין נתונים.",
  },
  partial: {
    tone: "info",
    text: "תשובה חלקית: המספר חושב ממסד הנתונים, אך החיפוש הסמנטי אינו זמין כרגע.",
  },
  gateway_unavailable: {
    tone: "warn",
    text: "שירות ה-AI אינו זמין כרגע. שאר מערכות CloudVision אינן מושפעות.",
  },
  invalid_model_response: {
    tone: "warn",
    text: "שירות ה-AI החזיר תשובה לא תקינה, ולכן היא לא הוצגה.",
  },
};

export function ChatMessage({ turn }: { turn: ChatTurn }) {
  const isUser = turn.role === "user";
  const sources = turn.sources ?? [];
  const routeLabel = turn.route ? ROUTE_LABELS[String(turn.route)] : undefined;
  // Fall back to the generic notice only when the backend sent no status -
  // an older stored turn, or a client running ahead of the API.
  const notice =
    (turn.status ? STATUS_NOTICES[String(turn.status)] : undefined) ??
    (turn.insufficientEvidence ? STATUS_NOTICES.no_evidence : undefined);

  return (
    <article
      className={`chat-message chat-message--${isUser ? "user" : "assistant"}`}
      aria-label={isUser ? "הודעת משתמש" : "תשובת העוזר"}
    >
      <header className="chat-message__header">
        <span className="chat-message__role">{isUser ? "אתה" : "CloudVision"}</span>
        {!isUser && routeLabel ? <span className="chat-message__route">{routeLabel}</span> : null}
      </header>

      <div className="chat-message__body">{turn.content}</div>

      {!isUser && notice ? (
        <p className={`chat-message__notice chat-message__notice--${notice.tone}`} role="note">
          {notice.text}
        </p>
      ) : null}

      {!isUser && sources.length > 0 ? (
        <section className="chat-message__sources">
          <h3 className="chat-message__sources-title">מקורות ({sources.length})</h3>
          <ul className="source-list">
            {sources.map((source) => (
              <SourceCard key={source.evidence_id} source={source} />
            ))}
          </ul>
        </section>
      ) : null}
    </article>
  );
}
