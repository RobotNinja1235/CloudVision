import { useAIReadiness } from "@/api/assistant";
import type { AIReadiness, ComponentReadiness } from "@/types/assistant";

/**
 * What the assistant can and cannot do right now, before anyone asks.
 *
 * Without this the page looked completely healthy until the first question
 * came back "שירות ה-AI אינו זמין כרגע" - a sentence that covers four
 * unrelated situations and points at none of them. In a demo that is the worst
 * possible moment to find out, and the person watching cannot tell whether
 * they are seeing an outage or a system nobody finished configuring.
 *
 * Two things this deliberately does not do.
 *
 * **It does not block the composer.** Readiness is a statement about
 * configuration, and the chat endpoint remains the authority on whether a
 * given question can be answered - structured questions are still answered
 * from PostgreSQL with no model involved. Disabling input on a readiness flag
 * would take away a working half of the feature.
 *
 * **It does not name an endpoint.** The backend does not send one and this
 * would not render it if it did.
 */

/** What each reason code means to the person reading the screen. */
const REASON_TEXT: Record<string, string> = {
  llm_not_configured: "לא הוגדר שירות מודל שפה, ולכן אין ניסוח תשובות.",
  assistant_model_not_configured: "לא הוגדר מודל לעוזר, ולכן אין ניסוח תשובות.",
  embedding_not_configured: "לא הוגדר מנוע הטמעות, ולכן אין חיפוש סמנטי.",
  embedding_backend_not_production_ready:
    "מנוע ההטמעות הנוכחי הוא מנוע בדיקה שאינו סמנטי — תוצאות החיפוש אינן מדורגות לפי משמעות.",
  embedding_backend_misconfigured: "הגדרות מנוע ההטמעות אינן שלמות.",
  rag_index_unavailable: "לא נבנה אינדקס חיפוש, ולכן אין אחזור מסמכים.",
  rag_index_incompatible: "האינדקס נבנה עם מודל הטמעות אחר, ולכן אי אפשר לחפש בו.",
  database_unavailable: "מסד הנתונים אינו זמין.",
};

const COMPONENT_LABELS: Record<string, string> = {
  llm: "מודל שפה",
  embedding: "מנוע הטמעות",
  rag_index: "אינדקס חיפוש",
};

const STATE_LABELS: Record<string, string> = {
  ready: "מוכן",
  degraded: "מוגבל",
  not_configured: "לא מוגדר",
  unavailable: "לא זמין",
};

/**
 * Whether the payload is actually a readiness report.
 *
 * A diagnostic must never be the thing that takes the page down. This is the
 * one component whose whole job is to render when something else is wrong, so
 * it treats an unrecognised body the same way it treats a failed request:
 * it says nothing.
 */
function isReadiness(value: unknown): value is AIReadiness {
  const candidate = value as Partial<AIReadiness> | null | undefined;
  return (
    typeof candidate?.assistant_ready === "boolean" &&
    Array.isArray(candidate.reasons) &&
    Array.isArray(candidate.components)
  );
}

/** Whether anything at all is worth telling the reader. */
function hasNotice(readiness: AIReadiness): boolean {
  return !readiness.assistant_ready || readiness.reasons.length > 0;
}

function ComponentChip({ component }: { component: ComponentReadiness }) {
  const label = COMPONENT_LABELS[component.name] ?? component.name;
  return (
    <li className={`ai-readiness__chip ai-readiness__chip--${component.state}`}>
      <span className="ai-readiness__chip-name">{label}</span>
      <span className="ai-readiness__chip-state">
        {STATE_LABELS[component.state] ?? component.state}
      </span>
    </li>
  );
}

export function ReadinessBanner() {
  const readiness = useAIReadiness();

  // Nothing is claimed while the answer is unknown, and nothing is claimed if
  // the diagnostic itself failed. A banner that guessed would be the one piece
  // of this page allowed to state something it had not checked.
  if (readiness.isPending || readiness.isError || !isReadiness(readiness.data)) {
    return null;
  }
  if (!hasNotice(readiness.data)) {
    return null;
  }

  const { assistant_ready: ready, reasons, components } = readiness.data;

  return (
    <section
      className={`ai-readiness ai-readiness--${ready ? "degraded" : "blocked"}`}
      aria-label="מצב שירותי ה-AI"
      role="status"
    >
      <p className="ai-readiness__headline">
        {ready
          ? "העוזר פעיל, אך באיכות מופחתת."
          : "העוזר אינו יכול להשיב תשובות מנוסחות כרגע. שאר מערכות CloudVision אינן מושפעות."}
      </p>

      <ul className="ai-readiness__reasons">
        {reasons.map((reason) => (
          <li key={reason} className="ai-readiness__reason">
            {/* The code itself is shown beside the sentence. An operator greps
                for it, and a demo audience ignores it. */}
            {REASON_TEXT[reason] ?? reason}
            <code className="ai-readiness__code" dir="ltr">
              {reason}
            </code>
          </li>
        ))}
      </ul>

      <ul className="ai-readiness__components">
        {components.map((component) => (
          <ComponentChip key={component.name} component={component} />
        ))}
      </ul>
    </section>
  );
}
