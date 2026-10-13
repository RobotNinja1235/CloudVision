import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { LibraryPanel } from "@/features/knowledge/LibraryPanel";

/** The read-only general knowledge library, opened from the AI sidebar. */
export function KnowledgeLibraryDialog() {
  const [open, setOpen] = useState(false);
  const titleId = useId();
  const trigger = useRef<HTMLButtonElement | null>(null);
  const closeButton = useRef<HTMLButtonElement | null>(null);
  const dialog = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    const triggerButton = trigger.current;
    document.body.style.overflow = "hidden";
    closeButton.current?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = dialog.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), input:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
      );
      if (!focusable?.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    }

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      triggerButton?.focus();
    };
  }, [open]);

  return (
    <>
      <div className="ai-library">
        <button
          ref={trigger}
          type="button"
          className="ai-library__trigger"
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => setOpen(true)}
        >
          ידע כללי
        </button>
      </div>
      {open
        ? createPortal(
            <div
              className="ai-library__overlay"
              dir="rtl"
              lang="he"
              onMouseDown={(event) => {
                if (event.target === event.currentTarget) setOpen(false);
              }}
            >
              <div
                ref={dialog}
                className="ai-library__dialog"
                role="dialog"
                aria-modal="true"
                aria-labelledby={titleId}
              >
                <button
                  ref={closeButton}
                  type="button"
                  className="ai-library__close"
                  aria-label="סגירת ידע כללי"
                  onClick={() => setOpen(false)}
                >
                  ×
                </button>
                <LibraryPanel headingId={titleId} />
              </div>
            </div>,
            document.body,
          )
        : null}
    </>
  );
}
