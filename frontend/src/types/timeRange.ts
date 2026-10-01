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

/**
 * `last_week` and `last_month` are **rolling** windows - the seven and thirty
 * days ending today - not the previous calendar week or month. The identifiers
 * always said "last"; until now the resolver read them as "previous", and the
 * labels said so too. Both were changed together, deliberately: a preset whose
 * label and semantics disagree is a filter nobody can check.
 */
export type TimePreset =
  | "custom"
  | "last_hour"
  | "last_3_hours"
  | "last_12_hours"
  | "today"
  | "yesterday"
  | "last_week"
  | "last_month"
  | "last_2_months"
  | "last_3_months"
  | "last_6_months"
  | "last_year";

/**
 * The presets the three-hour-and-shorter question needs, which only the DCI page
 * has. A line that fell an hour ago is a question about the last hour; no
 * dashboard of tickets or Changes asks it, so the shared list below does not
 * offer it and a selection made here is never carried to one of them.
 */
export const HOUR_PRESETS = ["last_hour", "last_3_hours", "last_12_hours"] as const;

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

/** The DCI page's presets: the hour ones first, then everything the others offer. */
export const DCI_TIME_PRESETS: readonly TimePreset[] = [...HOUR_PRESETS, ...TIME_PRESETS];

/** Hebrew labels for the product UI. English identifiers stay in code. */
export const TIME_PRESET_LABELS: Record<TimePreset, string> = {
  last_hour: "שעה אחרונה",
  last_3_hours: "3 שעות אחרונות",
  last_12_hours: "12 שעות אחרונות",
  today: "היום",
  yesterday: "אתמול",
  last_week: "שבוע אחרון",
  last_month: "חודש אחרון",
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
