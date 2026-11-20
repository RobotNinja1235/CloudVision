import type { GeneralSyncState, GeneralSyncTable, GeneralTableStatus } from "@/types/sessions";

/**
 * The words of the general sync's category: what a table's state is called, how the whole pass is
 * called, and the one sentence a table says of what it did (2026-11-10).
 */

/** The word a table's state is said in, and how it is drawn (the same chips as an answer's status). */
export const TABLE_STATUS: Record<GeneralTableStatus, { label: string; tone: string }> = {
  pending: { label: "ממתינה לתורה", tone: "quiet" },
  running: { label: "נטענת עכשיו", tone: "rows" },
  loaded: { label: "נטענה", tone: "ok" },
  handed_over: { label: "נמסרה לסנכרון השעתי", tone: "ok" },
  failed: { label: "נכשלה", tone: "bad" },
  skipped: { label: "לא נקראה", tone: "quiet" },
};

/** How the whole pass is said. */
export const STATE_TEXT: Record<GeneralSyncState, string> = {
  not_run: "עוד לא הורץ",
  running: "רץ עכשיו",
  succeeded: "הסתיים בהצלחה",
  partial: "הסתיים חלקית",
  failed: "נכשל",
};

export const STATE_TONE: Record<GeneralSyncState, string> = {
  not_run: "quiet",
  running: "rows",
  succeeded: "ok",
  partial: "bad",
  failed: "bad",
};

export const RUN_COMMAND = "python -m app.jobs.servicenow_general_sync --confirm";

function count(value: number): string {
  return value.toLocaleString("he-IL");
}

function requestsText(requests: number): string {
  return requests === 1 ? "בקשה אחת" : `${count(requests)} בקשות`;
}

function rowsText(rows: number): string {
  return rows === 1 ? "רשומה אחת" : `${count(rows)} רשומות`;
}

/** What a table of the pass did, in one sentence on the line under its address. */
export function tableSentence(table: GeneralSyncTable): string {
  switch (table.status) {
    case "pending":
      return table.reason
        ? `הטבלה עוד לא נקראה בסנכרון הכללי: ${table.reason}.`
        : "הטבלה עוד לא נקראה בסנכרון הכללי.";
    case "skipped":
      return `לא נקראה בסנכרון הכללי: ${table.reason ?? "אין מה לקרוא"}.`;
    case "failed":
      return `הקריאה נכשלה${table.failure ? `: ${table.failure}` : ""}. הרצה חוזרת תמשיך מהמקום שבו נעצרה.`;
    default: {
      const of =
        table.expected_rows !== null && table.expected_rows !== table.rows_received
          ? ` מתוך ${count(table.expected_rows)}`
          : "";
      const taken = `נקראו ${rowsText(table.rows_received)}${of} ב${requestsText(table.requests)}`;
      const kept =
        table.rows_written !== table.rows_received ? `, ${count(table.rows_written)} נשמרו` : "";
      const failed = table.rows_failed > 0 ? `, ${count(table.rows_failed)} לא נקלטו` : "";
      return `${taken}${kept}${failed}.`;
    }
  }
}
