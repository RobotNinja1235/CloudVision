import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import { SendIcon } from "./icons";
import type { TurnOrigin } from "./motion";

/**
 * The multiline composer.
 *
 * Enter sends; Shift+Enter adds a line. That is the convention every chat
 * surface people already use follows, and doing something else here would be
 * novelty rather than design.
 *
 * The button is disabled while a turn is running and for empty input, so a
 * double Enter cannot open a second turn against the same conversation.
 */
export function Composer({
  onSend,
  busy,
}: {
  /** `origin` is the bar the question leaves from, so the bubble can lift out of it. */
  onSend: (message: string, origin?: TurnOrigin) => void;
  busy: boolean;
}) {
  const [value, setValue] = useState("");
  const [launching, setLaunching] = useState(false);
  const form = useRef<HTMLFormElement | null>(null);
  const input = useRef<HTMLTextAreaElement | null>(null);
  const wasBusy = useRef(false);

  // While an answer is on its way the field is disabled, and a disabled field gives up focus. When
  // the turn ends it takes it back, so the next question can be typed without reaching for the
  // mouse.
  useEffect(() => {
    if (wasBusy.current && !busy) input.current?.focus({ preventScroll: true });
    wasBusy.current = busy;
  }, [busy]);
  const canSend = value.trim().length > 0 && !busy;

  // The send mark flies off and the bar pulses once, then both settle: the question has left.
  useEffect(() => {
    if (!launching) return;
    const timer = window.setTimeout(() => setLaunching(false), 700);
    return () => window.clearTimeout(timer);
  }, [launching]);

  function submit() {
    const message = value.trim();
    if (message.length === 0 || busy) {
      return;
    }
    const rect = form.current?.getBoundingClientRect();
    setLaunching(true);
    onSend(message, rect ? { kind: "composer", rect } : undefined);
    setValue("");
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    submit();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      submit();
    }
  }

  return (
    <form
      ref={form}
      className={launching ? "composer composer--launch" : "composer"}
      onSubmit={handleSubmit}
    >
      <label className="visually-hidden" htmlFor="composer-input">
        שאלה לעוזר
      </label>
      <textarea
        id="composer-input"
        ref={input}
        className="composer__input"
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="שאל על הפעילויות, התקלות, הטיקטים והבקשות שלך…"
        rows={1}
        disabled={busy}
      />
      <button type="submit" className="composer__send" aria-label="שלח" disabled={!canSend}>
        <SendIcon className="composer__send-icon" />
      </button>
    </form>
  );
}
