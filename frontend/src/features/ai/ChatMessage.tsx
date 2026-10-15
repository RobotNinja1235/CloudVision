import type { CSSProperties } from "react";

import type { AssistantSource, ChatTurn } from "@/types/assistant";
import { useUiConfig, FALLBACK_TIMEZONE } from "@/api/uiConfig";

import { AnswerText } from "./AnswerText";
import { messageTimeLabel } from "./grouping";
import { AlertIcon, ChevronIcon, InfoIcon, LayersIcon, SparkIcon, UserIcon } from "./icons";
import { RecordResultsTable } from "./RecordResultsTable";
import { listedRows, splitAnswer } from "./recordResults";
import { sourceSummary } from "./sourceSummary";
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
 *
 * The layout is the conversation's, not a card's: a round avatar at the start of every turn, the
 * question as a pale bubble beside it, and the answer as open text on the page - with the table,
 * the notice and the sources as the only boxes - so a long answer reads as a document and not as a
 * stack of panels.
 *
 * How the answer was produced - from the database, by search, as a question back - is not written
 * beside its name any more: it is the reader's question and the assistant's answer, and the way it
 * was made is in the sources underneath, for whoever wants to check it.
 */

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

export function ChatMessage({ turn, index = 0 }: { turn: ChatTurn; index?: number }) {
  const isUser = turn.role === "user";
  const sources = turn.sources ?? [];
  const listedSources = isUser ? [] : sources.filter((source) => listedRows(source).length > 0);
  // The line that presents a table stays above it and the summary stays below it.
  const answerText = isUser
    ? { before: turn.content, after: "" }
    : splitAnswer(turn.content, listedSources);
  // The numbers in an answer the database computed are the answer, so they are set apart.
  const computed = String(turn.route) === "structured";
  // Fall back to the generic notice only when the backend sent no status -
  // an older stored turn, or a client running ahead of the API.
  const notice =
    (turn.status ? STATUS_NOTICES[String(turn.status)] : undefined) ??
    (turn.insufficientEvidence ? STATUS_NOTICES.no_evidence : undefined);
  const written = turn.createdAt ? messageTimeLabel(turn.createdAt, new Date()) : "";

  return (
    <article
      className={`chat-message chat-message--${isUser ? "user" : "assistant"}${
        turn.fresh ? " chat-message--fresh" : ""
      }`}
      aria-label={isUser ? "הודעת משתמש" : "תשובת העוזר"}
      data-turn={turn.key}
      // The turn's place in the transcript, so a conversation opened from history can arrive one
      // turn after another (`ai-motion.css`).
      style={{ "--i": Math.min(index, 8) } as CSSProperties}
    >
      <span className="chat-message__avatar" aria-hidden="true">
        {isUser ? <UserIcon /> : <SparkIcon />}
      </span>

      <div className="chat-message__content">
        {isUser ? (
          <>
            {/* A question needs no label: where it sits and how it looks say who asked. */}
            <div className="chat-message__bubble">{turn.content}</div>
            {written ? (
              <time className="chat-message__time" dateTime={turn.createdAt ?? undefined}>
                {written}
              </time>
            ) : null}
          </>
        ) : (
          <>
            <header className="chat-message__header">
              <span className="chat-message__role">CloudVision AI</span>
            </header>

            <AnswerText
              text={answerText.before}
              lead={listedSources.length > 0}
              figures={computed}
            />

            {listedSources.length > 0 ? (
              <ListedResults
                sources={listedSources}
                conversationId={turn.conversationId ?? null}
                messageId={turn.messageId ?? null}
              />
            ) : null}

            <AnswerText text={answerText.after} figures={computed} />

            {notice ? (
              <div
                className={`chat-message__notice chat-message__notice--${notice.tone}`}
                role="note"
              >
                <span className="chat-message__notice-icon" aria-hidden="true">
                  {notice.tone === "warn" ? <AlertIcon /> : <InfoIcon />}
                </span>
                <p>{notice.text}</p>
              </div>
            ) : null}

            {sources.length > 0 ? (
              <details className="answer-sources">
                <summary className="answer-sources__summary">
                  <LayersIcon className="answer-sources__icon" />
                  <span>פירוט מקורות לבדיקה: {sourceSummary(sources)}</span>
                  <ChevronIcon className="answer-sources__chevron" />
                </summary>
                <ul className="source-list">
                  {sources.map((source) => (
                    <SourceCard key={source.evidence_id} source={source} />
                  ))}
                </ul>
              </details>
            ) : null}
          </>
        )}
      </div>
    </article>
  );
}

function ListedResults({
  sources,
  conversationId,
  messageId,
}: {
  sources: AssistantSource[];
  conversationId: number | null;
  messageId: number | null;
}) {
  const config = useUiConfig();
  return sources.map((source) => (
    <RecordResultsTable
      key={source.evidence_id}
      source={source}
      timezone={config.data?.timezone ?? FALLBACK_TIMEZONE}
      serviceNowBaseUrl={config.data?.servicenow_base_url ?? null}
      conversationId={conversationId}
      messageId={messageId}
    />
  ));
}
