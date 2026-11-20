import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";

import { clearReturnToDialog, isReturnToDialog } from "./dialogReturn";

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
 *   selection, not a dismissal. A dialog that has a way back to the one before it
 *   (a record opened from a list, a precedent opened from a record) has no close
 *   button - its way out is the way back - and a press beside it is that same way
 *   back (`onOutsidePress`): the reader is returned to the dialog that was there, and
 *   that dialog is put back without an entrance (`dialogReturn`);
 * - the page behind does not scroll: with the mouse over the dim overlay, the
 *   wheel (or a finger) moves nothing - the page is held where it was until the
 *   last dialog is closed.
 */

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
].join(",");

/** The class on `<html>` that holds the page still (global.css) for as long as any dialog is open. */
const SCROLL_LOCK_CLASS = "modal-open";

/** How many dialogs are open: the page is released only when the last of them closes. */
let openDialogs = 0;

export interface ModalDialogProps {
  titleId: string;
  onClose: () => void;
  className?: string;
  /**
   * What a press on the dim area outside the dialog does. By default it closes the dialog; a dialog
   * that has a way back to the one before it (and so no close button) gives that way here, so a press
   * beside it goes back instead of throwing the reader out of everything.
   */
  onOutsidePress?: () => void;
  children: ReactNode;
}

export function ModalDialog({
  titleId,
  onClose,
  className,
  onOutsidePress,
  children,
}: ModalDialogProps) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const pressedOnOverlay = useRef(false);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  // A dialog that mounts as the one being returned to is born without motion, and keeps it: it is put
  // back where it was, not opened (`dialogReturn`).
  const [returned] = useState(isReturnToDialog);
  // The way back has arrived: a dialog opened from this one a moment later is opened as any dialog is.
  useEffect(() => {
    if (returned) clearReturnToDialog();
  }, [returned]);

  // The page behind stays where it is: the wheel over the dim overlay scrolls nothing. A list that is
  // replaced by the record opened from it (and back) mounts and unmounts dialogs one after the other, so
  // the lock is counted and the page is let go only when none is left.
  useEffect(() => {
    openDialogs += 1;
    document.documentElement.classList.add(SCROLL_LOCK_CLASS);
    return () => {
      openDialogs -= 1;
      if (openDialogs <= 0) {
        openDialogs = 0;
        document.documentElement.classList.remove(SCROLL_LOCK_CLASS);
      }
    };
  }, []);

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
    if (pressedOnOverlay.current && event.target === event.currentTarget) {
      (onOutsidePress ?? onClose)();
    }
    pressedOnOverlay.current = false;
  };

  return createPortal(
    <div
      className={returned ? "modal-overlay modal-overlay--silent" : "modal-overlay"}
      onMouseDown={onOverlayDown}
      onMouseUp={onOverlayUp}
    >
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
