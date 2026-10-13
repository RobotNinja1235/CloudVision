import type { FilesWindow } from "@/types/coordination";

import { filesWindowMessage, type DisplayedRange } from "./filesWindow";

/** Where the files of the activities on the board stand: see {@link filesWindowMessage}. */
export function FilesWindowStatusLine({
  window,
  range,
  timeZone,
}: {
  window: FilesWindow | undefined;
  range: DisplayedRange | null;
  timeZone: string;
}) {
  const message = filesWindowMessage(window, range, timeZone);
  if (message === null) return null;
  return (
    <span
      className={`coord-files-status${message.problem ? " coord-files-status--problem" : ""}`}
      role="status"
      aria-live="polite"
    >
      {message.text}
    </span>
  );
}
