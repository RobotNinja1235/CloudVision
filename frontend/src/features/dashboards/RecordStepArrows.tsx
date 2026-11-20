import { useEffect } from "react";

import type { RecordStepper } from "./recordSequence";

/**
 * The two arrows at the sides of a record's dialog, with which a reader steps through the list it
 * was opened from: the one on the right goes to the previous record, the one on the left to the
 * next, as a reader of Hebrew turns pages. The same arrows, in the same places, the Activities page
 * has always had (`coord-dialog__side`); the keyboard does the same - the right arrow key goes
 * back, the left one on.
 *
 * Drawn only when the record is in a list that holds more than it. A step is instant: the dialog
 * is not opened again, so nothing about it moves (see `setRecordPaging`).
 */

/** Whether a key press belongs to a field the reader is typing in. */
function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement
  );
}

export function RecordStepArrows({
  stepper,
  previousLabel = "הרשומה הקודמת ברשימה",
  nextLabel = "הרשומה הבאה ברשימה",
}: {
  stepper: RecordStepper;
  previousLabel?: string;
  nextLabel?: string;
}) {
  const { hasPrevious, hasNext, go } = stepper;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (
        event.defaultPrevented ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey
      )
        return;
      if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
      if (isTyping(event.target)) return;
      // Right is back and left is on: the page turns the way the text reads.
      const direction = event.key === "ArrowRight" ? -1 : 1;
      if (direction === -1 ? !hasPrevious : !hasNext) return;
      event.preventDefault();
      go(direction);
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [hasPrevious, hasNext, go]);

  return (
    <>
      <button
        type="button"
        className="coord-dialog__side coord-dialog__side--previous"
        aria-label={previousLabel}
        disabled={!hasPrevious}
        onClick={() => go(-1)}
      >
        <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true">
          <path
            d="M9 5l7 7-7 7"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>
      <button
        type="button"
        className="coord-dialog__side coord-dialog__side--next"
        aria-label={nextLabel}
        disabled={!hasNext}
        onClick={() => go(1)}
      >
        <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true">
          <path
            d="M15 5l-7 7 7 7"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.4"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      </button>
    </>
  );
}
