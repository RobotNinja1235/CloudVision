import type { AttachmentFile } from "@/types/coordination";

import { formatInstant } from "./text";

/**
 * What CloudVision says about a file's local copy, in words.
 *
 * Files are stored in PostgreSQL and opened from there; a file is not always stored in its
 * current version, and the page must not present an old copy as the latest one - or a file
 * that is not stored at all as one that can be opened.
 */

/** The largest file CloudVision stores (25 MiB), as it is said. */
export const LIMIT_LABEL = "25MB";

export type NoteTone = "info" | "warn";

/** What to say about a file that is not simply "stored and current", or nothing. */
export function fileNote(file: AttachmentFile): { text: string; tone: NoteTone } | null {
  switch (file.content_state) {
    case "available":
      return null;
    case "outdated":
      if (file.update_state === "failed") {
        return { tone: "warn", text: "עדכון הקובץ נכשל; מוצגת הגרסה האחרונה שנשמרה" };
      }
      if (file.update_state === "too_large") {
        return {
          tone: "warn",
          text: `הגרסה החדשה של הקובץ גדולה מהמגבלה הנתמכת (${LIMIT_LABEL}); מוצגת הגרסה האחרונה שנשמרה`,
        };
      }
      return { tone: "info", text: "הקובץ המקומי הוא מגרסה קודמת; הגרסה החדשה ממתינה לסנכרון" };
    case "pending":
      return { tone: "info", text: "ממתין לסנכרון הקובץ" };
    case "failed":
      return { tone: "warn", text: "סנכרון הקובץ נכשל; ייעשה ניסיון נוסף בסנכרון הבא" };
    case "too_large":
      return {
        tone: "warn",
        text: `הקובץ גדול מהמגבלה הנתמכת (${LIMIT_LABEL}) ולכן אינו נשמר במערכת`,
      };
  }
}

/** Whether there are stored bytes to open: the current version, or an earlier one. */
export function isOpenable(file: AttachmentFile): boolean {
  return (
    (file.content_state === "available" || file.content_state === "outdated") &&
    file.version !== null
  );
}

/**
 * The moments that are easy to confuse, kept apart for a person who hovers: when the
 * source last changed the file, which source version the stored bytes are, and when they
 * were put here. Not shown by default - the dialog is not a dashboard.
 */
export function versionTitle(file: AttachmentFile, timeZone: string): string | undefined {
  const moments: [string, string | null][] = [
    ["עודכן במקור", file.source_updated_at],
    ["הגרסה השמורה", file.stored_updated_at],
    ["נשמר במערכת", file.stored_published_at],
  ];
  const parts = moments.flatMap(([label, value]) => {
    const when = formatInstant(value, timeZone);
    return when ? [`${label}: ${when}`] : [];
  });
  return parts.length > 0 ? parts.join(" · ") : undefined;
}
