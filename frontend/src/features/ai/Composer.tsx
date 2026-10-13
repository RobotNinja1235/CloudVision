import { useState, type FormEvent, type KeyboardEvent } from "react";

import { SendIcon } from "./icons";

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
export function Composer({ onSend, busy }: { onSend: (message: string) => void; busy: boolean }) {
  const [value, setValue] = useState("");
  const canSend = value.trim().length > 0 && !busy;

  function submit() {
    const message = value.trim();
    if (message.length === 0 || busy) {
      return;
    }
    onSend(message);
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
    <form className="composer" onSubmit={handleSubmit}>
      <label className="visually-hidden" htmlFor="composer-input">
        שאלה לעוזר
      </label>
      <textarea
        id="composer-input"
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
