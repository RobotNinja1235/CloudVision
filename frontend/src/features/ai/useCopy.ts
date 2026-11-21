import { useEffect, useRef, useState } from "react";

import { copyText } from "@/components/copyText";

/** How long a confirmation stays, and how long a failure does (it carries an instruction). */
export const CONFIRMATION_MS = 1800;
export const FAILURE_MS = 6000;

export type CopyState = "idle" | "done" | "failed";

/**
 * A button's copy: the text goes to the clipboard, and the button says that it did - or, when the
 * browser refused, says what is left to do (select it and press Ctrl+C), with the text selected.
 *
 * ``select`` is the element whose text is selected when the clipboard is not available.
 */
export function useCopy(select?: { current: HTMLElement | null }) {
  const [state, setState] = useState<CopyState>("idle");
  const timer = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (timer.current !== null) {
        window.clearTimeout(timer.current);
      }
    },
    [],
  );

  async function copy(text: string) {
    const done = await copyText(text);
    if (!done && select?.current) {
      const selection = window.getSelection();
      if (selection) {
        const range = document.createRange();
        range.selectNodeContents(select.current);
        selection.removeAllRanges();
        selection.addRange(range);
      }
    }
    setState(done ? "done" : "failed");
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
    }
    timer.current = window.setTimeout(() => setState("idle"), done ? CONFIRMATION_MS : FAILURE_MS);
  }

  return { state, copy };
}
