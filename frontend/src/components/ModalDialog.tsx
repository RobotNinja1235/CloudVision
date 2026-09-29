import { useEffect, useRef, type MouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

/**
 * A modal dialog that behaves like one.
 *
 * The application had no modal before Phase 18 - its two dialog-like panels are
 * deliberately non-modal - so this is the first, and it follows the WAI-ARIA
 * modal dialog pattern rather than approximating it:
 *
 * - rendered into `document.body`, and the application root is made `inert`
 *   while it is open, so nothing behind the overlay can be clicked, tabbed to
 *   or read by a screen reader;
 * - focus moves to the dialog's title when it opens, stays inside it while Tab
 *   and Shift+Tab cycle, and returns to whatever opened it when it closes;
 * - Escape closes it;
 * - a click on the dim overlay closes it, but only a click that *began* there.
 *   A drag that starts inside a table and is released over the overlay is a
 *   selection, not a dismissal.
 */

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

export interface ModalDialogProps {
  titleId: string;
  onClose: () => void;
  className?: string;
  children: ReactNode;
}

export function ModalDialog({ titleId, onClose, className, children }: ModalDialogProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const pressedOnOverlay = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const root = document.getElementById("root");
    const wasInert = root?.inert ?? false;
    if (root) root.inert = true;

    const title = document.getElementById(titleId);
    (title ?? dialogRef.current)?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !dialogRef.current) return;
      const focusable = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE));
      if (focusable.length === 0) {
        event.preventDefault();
        return;
      }
      const first = focusable[0]!;
      const last = focusable[focusable.length - 1]!;
      const active = document.activeElement;
      if (event.shiftKey && (active === first || !dialogRef.current.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !dialogRef.current.contains(active))) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);

    return () => {
      document.removeEventListener("keydown", onKeyDown);
      if (root) root.inert = wasInert;
      // Back to the card that opened it, if it is still on the page.
      if (opener && document.contains(opener)) opener.focus();
    };
  }, [titleId]);

  const onOverlayDown = (event: MouseEvent<HTMLDivElement>) => {
    pressedOnOverlay.current = event.target === event.currentTarget;
  };
  const onOverlayUp = (event: MouseEvent<HTMLDivElement>) => {
    if (pressedOnOverlay.current && event.target === event.currentTarget) onClose();
    pressedOnOverlay.current = false;
  };

  return createPortal(
    <div className="modal-overlay" onMouseDown={onOverlayDown} onMouseUp={onOverlayUp}>
      <div
        ref={dialogRef}
        className={className ? `modal-dialog ${className}` : "modal-dialog"}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        dir="rtl"
        lang="he"
        tabIndex={-1}
      >
        {children}
      </div>
    </div>,
    document.body,
  );
}
