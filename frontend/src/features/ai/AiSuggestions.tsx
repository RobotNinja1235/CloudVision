import type { ReactElement } from "react";

import { SUGGESTIONS, type SuggestionIcon } from "./AiHero";
import type { TurnOrigin } from "./motion";
import { AlertIcon, ChevronIcon, CloudIcon, DocumentIcon, HelmIcon, TeamIcon } from "./icons";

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
 *
 * One list, two looks. On an empty page they are cards with a drawing each, an invitation; once a
 * conversation is under way they are a single row of pills that takes a line of the page rather
 * than three. The drawing and the heading stay in the markup either way - only the stylesheet
 * decides which is shown - so the structure a reader navigates does not change with the look.
 */

const DRAWINGS: Record<SuggestionIcon, () => ReactElement> = {
  team: () => <TeamIcon />,
  alert: () => <AlertIcon />,
  cloud: () => <CloudIcon />,
  document: () => <DocumentIcon />,
  helm: () => <HelmIcon />,
};

export function AiSuggestions({
  onAsk,
  busy,
}: {
  /** `origin` is the card pressed, so the question can travel from it. */
  onAsk: (question: string, origin?: TurnOrigin) => void;
  busy: boolean;
}) {
  return (
    <section className="ai-suggestions" aria-labelledby="ai-suggestions-title">
      <h2 id="ai-suggestions-title" className="ai-suggestions__title">
        דוגמאות לשאלות שכדאי לנסות
      </h2>
      <ul className="ai-suggestions__list">
        {SUGGESTIONS.map((suggestion) => (
          <li key={suggestion.label}>
            <button
              type="button"
              className="ai-suggestions__card"
              disabled={busy}
              onClick={(event) =>
                onAsk(suggestion.question, {
                  kind: "suggestion",
                  rect: event.currentTarget.getBoundingClientRect(),
                })
              }
            >
              <span className="ai-suggestions__icon" aria-hidden="true">
                {DRAWINGS[suggestion.icon]()}
              </span>
              <span className="ai-suggestions__label">{suggestion.label}</span>
              <ChevronIcon className="ai-suggestions__chevron" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
