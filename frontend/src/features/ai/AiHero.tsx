import { SparkIcon } from "./icons";

/**
 * The opening of the AI page: what the assistant is.
 *
 * Shown only while a conversation is empty. Once there are turns on screen the
 * hero would be pushing the answer the user is reading off the top of the page.
 *
 * The suggestions used to render here too, and moved to the bottom dock: tied
 * to the hero they vanished the moment anybody asked anything, which took the
 * examples away exactly when a new reader had just learned what they were for.
 * The list itself still lives here, because the reasoning behind *which*
 * questions belongs with the questions.
 *
 * They are questions CloudVision can actually answer from the data it holds -
 * a team's activity, open faults, a service's state, a customer's tickets. A
 * suggestion that produced "אין לי מספיק מידע" would teach a first time
 * visitor the wrong thing about the product in the first click they make.
 */

/** Which drawing a suggestion carries. The drawings themselves live in `AiSuggestions`. */
export type SuggestionIcon = "team" | "alert" | "cloud" | "document" | "helm";

export interface Suggestion {
  /** What the button says. */
  label: string;
  /** What gets asked. The same text, so nothing is sent that was not offered. */
  question: string;
  icon: SuggestionIcon;
}

export const SUGGESTIONS: readonly Suggestion[] = [
  {
    label: "סכם לי את הפעילויות של צוות Software",
    question: "סכם לי את הפעילויות של צוות Software בשבוע האחרון",
    icon: "team",
  },
  {
    label: "אילו תקלות פתוחות כרגע?",
    question: "אילו תקלות פתוחות כרגע?",
    icon: "alert",
  },
  {
    label: "מה מצב הטיקטים של הלקוחות?",
    question: "מה מצב הטיקטים של הלקוחות בשבוע האחרון?",
    icon: "cloud",
  },
  {
    // "ממתינות לטיפול" until this was corrected. `sc_req_item` is the one
    // mirror whose state choices discovery never captured from the instance's
    // dictionary, so the assistant refuses a named state there rather than
    // guessing a code - which meant the example question on the front page was
    // one the product answers with a clarification. Open and closed it does
    // know, from `active`, which the source documents as "whether the record is
    // open".
    label: "אילו בקשות פתוחות כרגע?",
    question: "אילו בקשות פתוחות כרגע?",
    icon: "document",
  },
  {
    // The one example that is not about the company's own records: a question about the
    // technology itself, answered from the knowledge library and marked as general reference. It
    // shows a first-time reader that the assistant is also somebody to ask what a thing is.
    label: "מה זה Kubernetes?",
    question: "מה זה Kubernetes?",
    icon: "helm",
  },
] as const;

export function AiHero({ leaving = false }: { leaving?: boolean }) {
  return (
    <div
      className={leaving ? "ai-hero ai-hero--leaving" : "ai-hero"}
      // The greeting on its way out is a picture of what was there, not content to read again.
      aria-hidden={leaving ? true : undefined}
    >
      <section className="ai-hero__banner" aria-labelledby="ai-hero-title">
        <span className="ai-hero__badge" aria-hidden="true">
          <SparkIcon />
        </span>
        <h1 id="ai-hero-title" className="ai-hero__title">
          AI
        </h1>
        <p className="ai-hero__lead">העוזר החכם שלכם, מבוסס על נתוני החברה וידע מקצועי בענן.</p>
        <p className="ai-hero__sub">
          שאלו שאלות, קבלו תשובות, וקבלו החלטות מהירות ומבוססות נתונים.
        </p>
      </section>
    </div>
  );
}
