/**
 * A deletion asked for twice.
 *
 * Two deliberate acts, because the thing being removed does not come back: a
 * customer takes its systems with it, and a system takes what it declared it
 * used. The same shape the conversation sidebar uses - an `alertdialog` that
 * appears in place rather than a browser `confirm()`, which cannot be styled,
 * cannot be read in Hebrew, and cannot say what is about to be lost.
 *
 * The confirm button takes focus on open, so the keyboard path is the same as
 * the pointer one and Escape is not the only way out.
 */

import { useEffect, useRef } from "react";

export function ConfirmDelete({
  label,
  detail,
  busy = false,
  onConfirm,
  onCancel,
}: {
  /** What is being deleted, named. */
  label: string;
  /** What else goes with it, when something does. */
  detail?: string;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const confirm = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    confirm.current?.focus();
  }, []);

  return (
    <div
      className="knowledge-confirm"
      role="alertdialog"
      aria-label={`אישור מחיקה: ${label}`}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.stopPropagation();
          onCancel();
        }
      }}
    >
      <p className="knowledge-confirm__question">למחוק את {label}?</p>
      {detail ? <p className="knowledge-confirm__detail">{detail}</p> : null}
      <div className="knowledge-confirm__actions">
        <button
          ref={confirm}
          type="button"
          className="knowledge-button knowledge-button--danger"
          onClick={onConfirm}
          disabled={busy}
        >
          {busy ? "מוחק…" : "מחיקה"}
        </button>
        <button type="button" className="knowledge-button" onClick={onCancel} disabled={busy}>
          ביטול
        </button>
      </div>
    </div>
  );
}
