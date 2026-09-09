/**
 * The opening of the AI page: what the assistant is, and four ways to start.
 *
 * Shown only while a conversation is empty. Once there are turns on screen the
 * hero would be pushing the answer the user is reading off the top of the page,
 * and the suggestions would be offering to start something they have started.
 *
 * The suggestions are questions CloudVision can actually answer from the data
 * it holds - a team's activity, open faults, a service's state, a customer's
 * tickets. A suggestion that produced "אין לי מספיק מידע" would teach a first
 * time visitor the wrong thing about the product in the first click they make.
 */

export interface Suggestion {
  /** What the button says. */
  label: string;
  /** What gets asked. The same text, so nothing is sent that was not offered. */
  question: string;
  icon: string;
}

export const SUGGESTIONS: readonly Suggestion[] = [
  {
    label: "סכם לי את הפעילויות של צוות Software",
    question: "סכם לי את הפעילויות של צוות Software בשבוע האחרון",
    icon: "👥",
  },
  {
    label: "אילו תקלות פתוחות כרגע?",
    question: "אילו תקלות פתוחות כרגע?",
    icon: "⚠",
  },
  {
    label: "מה מצב הטיקטים של הלקוחות?",
    question: "מה מצב הטיקטים של הלקוחות בשבוע האחרון?",
    icon: "☁",
  },
  {
    label: "אילו בקשות ממתינות לטיפול?",
    question: "אילו בקשות ממתינות לטיפול?",
    icon: "📄",
  },
] as const;

interface Props {
  onAsk: (question: string) => void;
  busy: boolean;
}

export function AiHero({ onAsk, busy }: Props) {
  return (
    <div className="ai-hero">
      <section className="ai-hero__banner" aria-labelledby="ai-hero-title">
        <h1 id="ai-hero-title" className="ai-hero__title">
          <span className="ai-hero__sparkle" aria-hidden="true">
            ✦
          </span>
          AI
        </h1>
        <p className="ai-hero__lead">
          העוזר החכם שלכם, מבוסס על נתוני החברה וידע מקצועי בענן.
        </p>
        <p className="ai-hero__sub">
          שאלו שאלות, קבלו תשובות, וקבלו החלטות מהירות ומבוססות נתונים.
        </p>
      </section>

      <section className="ai-suggestions" aria-labelledby="ai-suggestions-title">
        <h2 id="ai-suggestions-title" className="ai-suggestions__title">
          <span aria-hidden="true">💡</span>
          דוגמאות לשאלות שכדאי לנסות
        </h2>
        <ul className="ai-suggestions__list">
          {SUGGESTIONS.map((suggestion) => (
            <li key={suggestion.label}>
              <button
                type="button"
                className="ai-suggestions__card"
                disabled={busy}
                onClick={() => onAsk(suggestion.question)}
              >
                <span className="ai-suggestions__icon" aria-hidden="true">
                  {suggestion.icon}
                </span>
                <span className="ai-suggestions__label">{suggestion.label}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
