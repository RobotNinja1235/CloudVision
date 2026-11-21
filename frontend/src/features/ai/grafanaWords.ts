import type { GrafanaCapture, GrafanaOverview, GrafanaSummary } from "@/types/sessions";

/**
 * What the "Grafana" category says, in words: what a request was for, how it ended, and the short
 * report of the *shape* of what Grafana returned.
 *
 * Kept apart from the components so that the sentences can be read - and held to - without a render.
 */

/** The class of a failure, as a person says it. A class nobody named shows as it is. */
export const ERROR_WORDS: Record<string, string> = {
  authentication_failed: "הטוקן נדחה",
  authorization_failed: "אין הרשאה",
  tls_error: "שגיאת תעודה",
  timeout: "חריגת זמן",
  connection_error: "אין חיבור",
  rate_limited: "הגבלת קצב",
  source_http_error: "שגיאת שרת",
  dashboard_not_found: "הלוח לא נמצא",
  datasource_not_found: "מקור הנתונים לא נמצא",
  query_invalid: "השאילתה לא תקינה",
  response_malformed: "תשובה לא צפויה",
  partial_source_failure: "חלק מהשאילתות נכשלו",
  not_asked: "לא נשלחה",
};

export function errorWords(kind: string | null): string | null {
  return kind === null ? null : (ERROR_WORDS[kind] ?? kind);
}

/** What a request was for: its title, and one line on what the answer is. */
export function purposeInfo(purpose: string): {
  title: string;
  hint: string;
  panel: number | null;
} {
  switch (purpose) {
    case "health":
      return {
        title: "בדיקת תקינות",
        hint: "הגרסה ש־Grafana אומר שהיא, ומצב מסד הנתונים שלו",
        panel: null,
      };
    case "search":
      return {
        title: "חיפוש לוחות",
        hint: "הלוחות שהטוקן רואה, עם התיקייה והתגיות של כל אחד",
        panel: null,
      };
    case "datasources":
      return {
        title: "מקורות נתונים",
        hint: "מקורות הנתונים ש־Grafana מחובר אליהם, לפי שם וסוג",
        panel: null,
      };
    case "dashboard":
      return {
        title: "הגדרת הלוח",
        hint: "הפאנלים, השאילתות והמשתנים של הלוח",
        panel: null,
      };
    default: {
      const match = /^panel:(\d+)$/.exec(purpose);
      if (match) {
        const panel = Number(match[1]);
        return {
          title: `פאנל ${panel}`,
          hint: "מה שהשאילתות של הפאנל החזירו",
          panel,
        };
      }
      return { title: purpose, hint: "", panel: null };
    }
  }
}

export type Tone = "ok" | "warn" | "bad" | "quiet";

/** Whether an answer that was a 200 still holds a query that failed. */
function queryFailed(summary: GrafanaSummary): boolean {
  return (
    summary.kind === "query" &&
    summary.results.some(
      (result) => Boolean(result.error) || (result.status !== null && result.status >= 400),
    )
  );
}

/** How a request ended, in a word and a colour (the word is never left to the colour). */
export function outcome(capture: GrafanaCapture): {
  tone: Tone;
  label: string;
  detail: string | null;
} {
  if (capture.error_kind === "not_asked") {
    return { tone: "quiet", label: "לא נשלחה", detail: capture.error_message };
  }
  if (capture.status_code === null) {
    return {
      tone: "bad",
      label: "אין תשובה",
      detail: errorWords(capture.error_kind) ?? capture.error_message,
    };
  }
  if (capture.status_code >= 400) {
    return {
      tone: "bad",
      label: String(capture.status_code),
      detail:
        capture.summary.kind === "error" && capture.summary.message
          ? capture.summary.message
          : errorWords(capture.error_kind),
    };
  }
  if (queryFailed(capture.summary)) {
    return { tone: "warn", label: String(capture.status_code), detail: "שאילתה אחת נכשלה" };
  }
  return { tone: "ok", label: String(capture.status_code), detail: null };
}

/** What a refusal means for whoever must fix it - the one sentence worth saying. */
export function refusalHint(status: number): string | null {
  switch (status) {
    case 401:
      return "הטוקן לא תקף: חסר, פג תוקף או נמחק. צריך טוקן חדש של Service Account.";
    case 403:
      return "אין לטוקן הרשאה לקרוא את זה. אם זה הדשבורד או מקור הנתונים - מבקשים מ־Grafana להרחיב את התפקיד (Viewer מספיק לדשבורד).";
    case 404:
      return "אין דבר בכתובת הזאת: המזהה שגוי, או שהמשאב נמחק.";
    case 429:
      return "Grafana מגביל את קצב הבקשות.";
    default:
      return null;
  }
}

export function everyWords(minutes: number): string {
  if (minutes === 1) {
    return "כל דקה";
  }
  if (minutes < 60) {
    return `כל ${minutes} דקות`;
  }
  const hours = minutes / 60;
  if (Number.isInteger(hours)) {
    return hours === 1 ? "כל שעה" : `כל ${hours} שעות`;
  }
  return `כל ${minutes} דקות`;
}

function trimmed<T extends object>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

/**
 * The shape of what Grafana returned, as text that can be pasted into a message: the address, which
 * dashboards and panels there are, which fields every query returned and of what type, and which of
 * the fields the source needs were found. No row, no value, no credential - so that it can leave a
 * closed network without anyone reading a line of the company's data first.
 */
export function schemaReport(data: GrafanaOverview): string {
  const dashboards = data.captures.flatMap((capture) =>
    capture.summary.kind === "dashboard"
      ? [
          {
            phase: capture.phase,
            title: capture.summary.title,
            uid: capture.summary.uid,
            version: capture.summary.version,
            folder: capture.summary.folder,
            variables: capture.summary.variables.map((item) => ({
              name: item.name,
              type: item.type,
            })),
            panels: capture.summary.panels.map((panel) => ({
              id: panel.id,
              type: panel.type,
              title: panel.title,
              datasource: panel.datasource,
              queries: panel.query_details.map((query) => ({
                ref_id: query.ref_id,
                datasource: query.datasource,
                text: query.text,
              })),
            })),
          },
        ]
      : [],
  );
  const queries = data.captures.flatMap((capture) =>
    capture.summary.kind === "query"
      ? [
          {
            phase: capture.phase,
            purpose: capture.purpose,
            status: capture.status_code,
            results: capture.summary.results.map((result) => ({
              ref_id: result.ref_id,
              error: result.error,
              frames: result.frames.map((frame) => ({
                name: frame.name,
                rows: frame.rows,
                fields: frame.fields.map((field) => ({ name: field.name, type: field.type })),
              })),
            })),
          },
        ]
      : [],
  );
  const searched = data.captures.flatMap((capture) =>
    capture.summary.kind === "search"
      ? capture.summary.dashboards.map((item) => ({
          title: item.title,
          uid: item.uid,
          folder: item.folder,
        }))
      : [],
  );
  const refused = data.captures
    .filter((capture) => (capture.status_code ?? 0) >= 400 || capture.status_code === null)
    .map((capture) => ({
      phase: capture.phase,
      purpose: capture.purpose,
      path: capture.path,
      status: capture.status_code,
      error: capture.error_kind,
      message: capture.summary.kind === "error" ? capture.summary.message : capture.error_message,
    }));
  const report = {
    grafana_host: data.config.host,
    state: data.config.state,
    dashboard_uid: data.config.dashboard_uid,
    configured_panels: data.config.panel_ids,
    configured_fields: data.config.fields,
    contract: data.contract.map((row) => ({
      role: row.role,
      field: row.field,
      required: row.required,
      found: row.found,
    })),
    fields_seen: data.fields_seen.map((item) => ({ name: item.name, type: item.type })),
    dashboards_visible: searched,
    dashboards,
    queries,
    refused,
  };
  return JSON.stringify(trimmed(report), null, 2);
}
