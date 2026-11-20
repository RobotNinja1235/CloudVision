/**
 * How a question travels from where it was asked to where it is read.
 *
 * Four things start a conversation or continue one, and each has a different origin on screen, so
 * each gets a movement that begins *there*:
 *
 * - **suggestion** - a card or pill was pressed. The card itself becomes the question: the bubble
 *   starts as the card's rectangle, at the card's position and size, and settles into the
 *   transcript, so the thing you pressed is visibly the thing that was asked.
 * - **typed** - a first question written in the bar. The bubble lifts out of the composer and
 *   settles, as a message leaves an input.
 * - **followup** - a question in a conversation already under way. The same lift, quicker: it
 *   happens constantly, so it must stay out of the way.
 * - **history** - an old conversation opened from the list. Nothing is asked; the transcript
 *   slides in from the list it came from, turn after turn. That one is pure CSS
 *   (`ai-motion.css`), because there is no source rectangle to travel from.
 *
 * The first three are measured, not guessed: the bubble is moved from the *source rectangle* to its
 * own, with the Web Animations API, so it lands exactly where the layout put it whatever the
 * window's size. Where `animate` does not exist (a test environment) nothing moves and nothing
 * breaks.
 *
 * Restrained on purpose: one easing, a third of a second to half of one, no overshoot, no spin and
 * no glow. A question is asked many times a day, and the movement has to say "it has gone" without
 * asking to be watched.
 */

export type TurnOrigin =
  { kind: "suggestion"; rect: DOMRect } | { kind: "composer"; rect: DOMRect };

/** What `AssistantChat` records between sending a question and drawing its bubble. */
export interface PendingFlight {
  /** The turn whose bubble flies. */
  turnKey: string;
  kind: "suggestion" | "typed" | "followup";
  rect: DOMRect;
}

const EASE = "cubic-bezier(0.22, 1, 0.36, 1)";

/** Moves `bubble` from `from` - a rectangle on the page - to where it is. */
export function flyBubble(bubble: HTMLElement, flight: PendingFlight): void {
  if (typeof bubble.animate !== "function") return;
  const to = bubble.getBoundingClientRect();
  if (to.width === 0 || to.height === 0) return;

  const { rect, kind } = flight;
  const dx = rect.left + rect.width / 2 - (to.left + to.width / 2);
  const dy = rect.top + rect.height / 2 - (to.top + to.height / 2);
  // A bubble is never drawn larger than its source: a long bar shrinking to a short question is the
  // movement; stretching a short question out to a bar would be a different, odder one.
  const sx = Math.min(1.6, Math.max(0.2, rect.width / to.width));
  const sy = Math.min(1.8, Math.max(0.3, rect.height / to.height));

  if (kind === "suggestion") {
    // The card becomes the question: it starts as the card and settles into place.
    bubble.animate(
      [
        { transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`, opacity: 0.5 },
        { offset: 0.5, opacity: 1 },
        { transform: "translate(0, 0) scale(1, 1)", opacity: 1 },
      ],
      { duration: 460, easing: EASE, fill: "backwards" },
    );
    return;
  }

  const quick = kind === "followup";
  bubble.animate(
    [
      {
        transform: `translate(${dx}px, ${dy}px) scale(${Math.min(sx, 1.3)}, ${Math.min(sy, 1.3)})`,
        opacity: 0,
      },
      { offset: 0.4, opacity: 1 },
      { transform: "translate(0, 0) scale(1, 1)", opacity: 1 },
    ],
    { duration: quick ? 320 : 420, easing: EASE, fill: "backwards" },
  );
}
