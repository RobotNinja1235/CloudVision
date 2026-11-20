/**
 * Going back to a dialog is not opening one.
 *
 * A record opened from a list takes the list's place, and "back" - the button, or a press beside the
 * record - puts the list back. The list that comes back is the one the reader had a moment ago, so it
 * must not make an entrance (the veil and the rise every dialog opened for the first time makes): it is
 * put back where it was.
 *
 * The one who leaves by the way back says so (`markReturnToDialog`), and the dialog that mounts a
 * moment later asks (`isReturnToDialog`) and is born without motion. A moment, not a flag taken once,
 * because a render may be repeated; and the dialog that was returned to takes the mark away when it is
 * on the page (`clearReturnToDialog`), so a dialog opened from it a moment later is opened as any is.
 */

/** How long after the way back was taken a dialog that mounts is the one that was returned to. */
const RETURN_WINDOW_MS = 400;

let returnedAt = Number.NEGATIVE_INFINITY;

/** The reader is leaving a dialog by its way back: the dialog that appears next is put back, not opened. */
export function markReturnToDialog(): void {
  returnedAt = performance.now();
}

/** Whether a dialog that is mounting now is one being returned to. */
export function isReturnToDialog(): boolean {
  return performance.now() - returnedAt < RETURN_WINDOW_MS;
}

/** The dialog that was returned to is on the page: the way back has arrived, and nothing waits for it. */
export function clearReturnToDialog(): void {
  returnedAt = Number.NEGATIVE_INFINITY;
}
