/**
 * The one time-range contract every dashboard consumes.
 *
 * A preset is presentation state: it says which button the user pressed. The
 * *resolved range* is what an API is asked for. Keeping those apart is what
 * stops "last week" being re-invented, slightly differently, on each future
 * dashboard page.
 *
 * The wire form is deliberately three fields and no more:
 *
 * ```json
 * { "from": "ISO-8601", "to": "ISO-8601", "timezone": "IANA" }
 * ```
 *
 * `from` is inclusive, `to` is exclusive, everywhere - frontend, API,
 * validation and SQL. A formatted display string is never sent as a
 * timestamp.
 */

export type TimePreset =
  | "custom"
  | "today"
  | "yesterday"
  | "last_week"
  | "last_month"
  | "last_2_months"
  | "last_3_months"
  | "last_6_months"
  | "last_year";

/** Every preset in the order the selector offers them. */
export const TIME_PRESETS: readonly TimePreset[] = [
  "today",
  "yesterday",
  "last_week",
  "last_month",
  "last_2_months",
  "last_3_months",
  "last_6_months",
  "last_year",
  "custom",
] as const;

/** Hebrew labels for the product UI. English identifiers stay in code. */
export const TIME_PRESET_LABELS: Record<TimePreset, string> = {
  today: "היום",
  yesterday: "אתמול",
  last_week: "השבוע שעבר",
  last_month: "החודש שעבר",
  last_2_months: "חודשיים אחרונים",
  last_3_months: "שלושה חודשים אחרונים",
  last_6_months: "שישה חודשים אחרונים",
  last_year: "שנה אחרונה",
  custom: "טווח מותאם",
};

/** Inclusive local calendar dates as the user picks them, `YYYY-MM-DD`. */
export interface CustomDateRange {
  start: string;
  end: string;
}

/**
 * A resolved range, ready to send.
 *
 * `from`/`to` are ISO-8601 instants. `timezone` records which zone the
 * boundaries were computed in, so a reader can tell what "yesterday" meant
 * without having to guess.
 */
export interface ResolvedTimeRange {
  from: string;
  to: string;
  timezone: string;
  /** Which preset produced this. Metadata for the UI, never a query value. */
  preset: TimePreset;
  /** Human-readable Hebrew description of the applied window. */
  label: string;
}

/** The query parameters a dashboard endpoint receives. */
export interface TimeRangeQuery {
  from: string;
  to: string;
  timezone: string;
}

/** Strip presentation metadata, leaving only what the API contract defines. */
export function toQuery(range: ResolvedTimeRange): TimeRangeQuery {
  return { from: range.from, to: range.to, timezone: range.timezone };
}
