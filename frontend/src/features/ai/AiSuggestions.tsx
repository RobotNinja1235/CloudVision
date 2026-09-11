import { SUGGESTIONS } from "./AiHero";

/**
 * The questions worth trying, docked at the bottom of the AI pane.
 *
 * They used to live inside the hero, which meant they existed only while the
 * conversation was empty — the moment somebody asked anything, the examples
 * that taught them what to ask disappeared. The reference puts them where a
 * chat product puts them: directly above the composer, in reach whatever is on
 * screen above it.
 *
 * The list itself still belongs to `AiHero`, which is where it was written and
 * where its reasoning is recorded: these are questions CloudVision can
 * actually answer from the data it holds. Only the placement moved.
 *
 * Real buttons in a real list. A row of cards is a set of choices, and a
 * reader using the keyboard has to be able to reach each one and know how many
 * there are; a div with a click handler would give them neither.
 */
export function AiSuggestions({
  onAsk,
  busy,
}: {
  onAsk: (question: string) => void;
  busy: boolean;
}) {
  return (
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
  );
}
