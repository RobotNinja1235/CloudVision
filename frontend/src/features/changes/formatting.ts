/**
 * The Change dashboard's values, as the page writes them.
 *
 * Separate from the components that render them, like every other feature's
 * `formatting` module: a duration is a pure function of a number of seconds and
 * is worth testing as one.
 */

/** Panel headings and Top-table titles, named once so tests can bind them. */
export const OVERRUN_TITLE = "חריגה ממוצעת מהזמן לפי צוות";
export const OVERRUN_SUBTITLE = "הצוותים שהפעילויות שלהם נמשכו הכי הרבה מהזמן המתוכנן.";
export const TOP_OVERRUN_TITLE = "הפעילויות עם החריגה הגדולה ביותר";

export const DELAY_TITLE = "איחור ממוצע לפי צוות";
export const DELAY_SUBTITLE = "הצוותים שסיימו את הפעילויות הכי הרבה זמן אחרי השעה המתוכננת.";
export const TOP_DELAY_TITLE = "הפעילויות עם האיחור הגדול ביותר";

/** Both Top tables name the same column the same way. */
export const ACTIVITY_NAME_HEADER = "שם הפעילות";

export const TYPES_TITLE = "מהות הפעילות לפי צוות";
export const TYPES_SUBTITLE =
  "מהות הפעילות לא מוזנת בServiceNow, מתבססת על פרטי הפעילות ונקבעת באמצעות מודל AI.";

/**
 * The teams a timing chart can draw: those with a bar.
 *
 * A team whose average is `null` has no measurement, and one whose average is
 * exactly zero has nothing to draw - no bar, and Recharts omits the label of a
 * zero-length bar - so either way the row is a team's name beside empty space,
 * taking a row's height and saying nothing. The owner marked those rows for
 * removal from both charts, and they are the same two teams in both: `null`
 * overrun and zero delay.
 *
 * Only the charts. The Top tables beneath them rank activities, not teams, and a
 * row of `0.00%` there is a real measurement that stays.
 */
export function teamsWithBar<T extends { value: number | null }>(teams: readonly T[]): T[] {
  return teams.filter((team) => team.value !== null && team.value > 0);
}

/**
 * What a chart with no bars at all should say.
 *
 * Two situations arrive at an empty chart and they are different facts. Every
 * team finished with nothing to show because every average was exactly zero is
 * good news, not missing data - saying "no data" would be wrong. No team
 * having a measurement at all is the ordinary empty range.
 */
export function emptyTimingMessage(
  teams: readonly { value: number | null }[],
  noneWord: string,
): string {
  return teams.some((team) => team.value === 0)
    ? `אין ${noneWord} בטווח שנבחר.`
    : "אין נתונים בטווח שנבחר.";
}

/** Seconds as a readable duration. The unit adapts; the value never rounds to nothing. */
export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "—";
  const total = Math.round(seconds);
  if (total === 0) return "0 דק׳";
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  // A day or more is said in days and hours: the minutes no longer matter.
  const dayWord = days === 1 ? "יום" : "ימים";
  if (days > 0) return hours > 0 ? `${days} ${dayWord} ${hours} ש׳` : `${days} ${dayWord}`;
  if (hours > 0) return minutes > 0 ? `${hours} ש׳ ${minutes} דק׳` : `${hours} ש׳`;
  return `${minutes} דק׳`;
}

/**
 * Seconds as hours, for an axis that is measured in them.
 *
 * One decimal: the reference labels a bar `2.9 ש׳`, and a whole number would
 * round a fifty-minute average up to an hour and a five-minute one away
 * entirely.
 */
export function formatHours(seconds: number | null): string {
  if (seconds === null) return "—";
  // The unit first, then the number: at the end of a bar in a left-to-right plot a Hebrew
  // label then reads the Hebrew way, the number on the reader's right.
  return `ש׳ ${(Math.round((seconds / 3600) * 10) / 10).toFixed(1)}`;
}

export function formatPercent(value: string | number | null): string {
  if (value === null) return "—";
  const numeric = typeof value === "string" ? Number(value) : value;
  return Number.isFinite(numeric) ? `${numeric.toFixed(2)}%` : "—";
}

/**
 * How the Change tables render an instant.
 *
 * The same shape the incident and request dashboards already use - a Hebrew
 * locale, two-digit parts, and the **application** timezone rather than the
 * browser's. That last part is the whole reason this is not `new
 * Date(iso).toLocaleString()`: the API returns an instant, every other number
 * on the page was bucketed in the application zone, and a reader in a different
 * zone would otherwise see a completion time that disagrees with the window it
 * was counted in.
 *
 * The zone is never printed beside the value. `Asia/Jerusalem` is a database
 * key, and the filter card already names the clock in words.
 */
export function formatDateTime(iso: string | null, timeZone: string): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "—";

  // Assembled from parts rather than taken from `toLocaleString`, for one
  // reason: the locale's own joiner is a comma, and a comma between two runs of
  // digits inside an RTL cell is a neutral character - the bidi algorithm puts
  // the time before the date and the reader sees `15:17 ,04.09.2026`. Joined
  // with a single space and rendered inside a `<bdi>`, the stamp keeps the
  // order it was written in.
  const parts = new Intl.DateTimeFormat("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(parsed);
  const read = (type: Intl.DateTimeFormatPartTypes): string =>
    parts.find((part) => part.type === type)?.value ?? "";

  const day = read("day");
  const month = read("month");
  const year = read("year");
  const hour = read("hour");
  const minute = read("minute");
  if (!day || !month || !year) return "—";
  return `${day}/${month}/${year} ${hour}:${minute}`;
}

/**
 * `formatDateTime` without the year: `08/09 20:46`.
 *
 * For the Top-delay table, where two full stamps took more than a third of the
 * row and left the activity's name the narrowest column. The full stamp, year
 * included, stays one hover away as the cell's title.
 */
export function formatDayMonthTime(iso: string | null, timeZone: string): string {
  const full = formatDateTime(iso, timeZone);
  return full === "—" ? full : full.replace(/^(\d{2}\/\d{2})\/\d{4}/, "$1");
}

/**
 * The date-only half of `formatDateTime`, for a table cell that has no use
 * for a time of day - a planned start/end column, say.
 *
 * Same reasoning, same application timezone, same explicit `Intl` parts. A
 * caller that wants the browser's zone instead should not exist; every date
 * on a CloudVision dashboard is bucketed in the application zone so it agrees
 * with the window every other number on the page was counted in, regardless
 * of which timezone the workstation viewing it happens to be set to.
 */
export function formatDate(iso: string | null, timeZone: string): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "—";

  const parts = new Intl.DateTimeFormat("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  }).formatToParts(parsed);
  const read = (type: Intl.DateTimeFormatPartTypes): string =>
    parts.find((part) => part.type === type)?.value ?? "";

  const day = read("day");
  const month = read("month");
  const year = read("year");
  if (!day || !month || !year) return "—";
  return `${day}/${month}/${year}`;
}
