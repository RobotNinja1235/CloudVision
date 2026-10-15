/**
 * How a question travels from where it was asked to where it is read.
 *
 * Four things start a conversation or continue one, and each has a different origin on screen, so
 * each gets a movement that begins *there*:
 *
 * - **suggestion** - a card or pill was pressed. The card itself becomes the question: the bubble
 *   starts as the card's rectangle, at the card's position and size, and settles into the
 *   transcript, so the thing you pressed is visibly the thing that was asked.
 * - **typed** - a first question written in the bar. The bubble lifts out of the composer, rising
 *   in a short arc with a small overshoot, as a message leaves an input.
 * - **followup** - a question in a conversation already under way. The same lift, quicker and
 *   flatter: it happens constantly, so it must stay out of the way.
 * - **history** - an old conversation opened from the list. Nothing is asked; the transcript
 *   slides in from the list it came from, turn after turn. That one is pure CSS
 *   (`ai-motion.css`), because there is no source rectangle to travel from.
 *
 * The first three are measured, not guessed: the bubble is moved from the *source rectangle* to its
 * own, with the Web Animations API, so it lands exactly where the layout put it whatever the
 * window's size. Where `animate` does not exist (a test environment) nothing moves and nothing
 * breaks.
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

const SPRING = "cubic-bezier(0.22, 1, 0.36, 1)";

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
    bubble.animate(
      [
        {
          transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`,
          opacity: 0.35,
          backgroundColor: "#ffffff",
          boxShadow: "0 18px 38px -16px rgba(22, 104, 220, 0.55)",
        },
        {
          offset: 0.55,
          opacity: 1,
          backgroundColor: "#ffffff",
          boxShadow: "0 22px 40px -18px rgba(22, 104, 220, 0.45)",
        },
        { transform: "translate(0, 0) scale(1, 1)", opacity: 1, boxShadow: "0 0 0 rgba(0,0,0,0)" },
      ],
      { duration: 760, easing: SPRING, fill: "backwards" },
    );
    return;
  }

  if (kind === "typed") {
    bubble.animate(
      [
        {
          transform: `translate(${dx}px, ${dy}px) scale(${sx}, ${sy})`,
          opacity: 0,
          borderRadius: "2rem",
        },
        {
          offset: 0.3,
          transform: `translate(${dx * 0.4}px, ${dy * 0.4 - 18}px) scale(${(1 + sx) / 2}, ${(1 + sy) / 2})`,
          opacity: 1,
        },
        { offset: 0.78, transform: "translate(0, -5px) scale(1.025, 1.025)" },
        { transform: "translate(0, 0) scale(1, 1)" },
      ],
      { duration: 680, easing: SPRING, fill: "backwards" },
    );
    return;
  }

  bubble.animate(
    [
      {
        transform: `translate(${dx}px, ${dy}px) scale(${Math.min(sx, 1.3)}, ${Math.min(sy, 1.3)}) rotate(-1.2deg)`,
        opacity: 0,
      },
      { offset: 0.55, opacity: 1 },
      { transform: "translate(0, 0) scale(1, 1) rotate(0deg)", opacity: 1 },
    ],
    { duration: 480, easing: SPRING, fill: "backwards" },
  );
}
