/**
 * Links into the ServiceNow list view, matching what CloudVision counted.
 *
 * These are navigation for a person, not an integration. CloudVision never
 * writes to ServiceNow; a link the user clicks opens in their own session,
 * under their own permissions, and carries no credential of ours. The base URL
 * comes from `/api/ui-config`, which allow-lists the public host and nothing
 * else.
 *
 * The query is built to mirror the CloudVision predicate it sits beside, so a
 * count and the list behind it describe the same activities:
 *
 * - the clicked `u_state`;
 * - `assignment_group` by *display value*, because that is what CloudVision
 *   stores - there is no sys_id to filter by and inventing one would produce a
 *   list that silently matched nothing;
 * - the same date window, on the same field the count used.
 */

/** The list view CloudVision links into. */
const CHANGE_TABLE = "change_request";

export interface ServiceNowLinkOptions {
  baseUrl: string | null;
  uState: number;
  team: string | null;
  /** The window CloudVision counted, as the exact ISO instants it used. */
  from: string | undefined;
  to: string | undefined;
  /** The zone those instants are read in - the application timezone. */
  timezone: string;
  /** The field the window applies to, matching the CloudVision predicate. */
  dateField: string;
}

/**
 * One range boundary as ServiceNow reads a datetime: `YYYY-MM-DD HH:MM:SS`.
 *
 * Seconds are kept, and that is the whole point. The dashboard's rolling
 * presets end at the instant the question was asked, so truncating to a
 * calendar date asks ServiceNow a different question - a wider one - and the
 * count beside the link and the list behind it stop describing the same
 * activities.
 *
 * Formatted in the application zone rather than sliced off the ISO string: the
 * ISO form is UTC, and slicing it moves the day whenever the offset pushes
 * midnight across a date boundary. `en-CA` gives `YYYY-MM-DD`, and `hourCycle`
 * `h23` keeps midnight as `00` rather than `24`.
 */
export function sourceDateTime(iso: string | undefined, timeZone: string): string {
  if (!iso) return "";
  const moment = new Date(iso);
  if (Number.isNaN(moment.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).formatToParts(moment);
  const at = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return `${at("year")}-${at("month")}-${at("day")} ${at("hour")}:${at("minute")}:${at("second")}`;
}

/**
 * A ServiceNow encoded query.
 *
 * `^` joins conditions. A reference field compared with a plain `=` expects a
 * sys_id, so the team uses the dotted form `assignment_group.name`, which
 * compares against the referenced record's name - the value CloudVision
 * actually holds.
 *
 * Dates use `>=` and `<`, the same half-open bracket the CloudVision range
 * uses, so a record on the boundary is counted once and appears in one list -
 * and they are compared at second resolution, because that is the resolution
 * the dashboard's own predicate works at.
 */
export function buildEncodedQuery(options: Omit<ServiceNowLinkOptions, "baseUrl">): string {
  const { uState, team, from, to, timezone, dateField } = options;
  const conditions = [`u_state=${uState}`];

  if (team) {
    conditions.push(`assignment_group.name=${team}`);
  }
  const lower = sourceDateTime(from, timezone);
  const upper = sourceDateTime(to, timezone);
  if (lower) conditions.push(`${dateField}>=${lower}`);
  if (upper) conditions.push(`${dateField}<${upper}`);

  return conditions.join("^");
}

/**
 * The full list URL, or null when no instance is configured.
 *
 * Null rather than a guessed host: a link to nowhere is worse than no link,
 * because it looks like it should work.
 */
export function buildServiceNowListUrl(options: ServiceNowLinkOptions): string | null {
  const { baseUrl } = options;
  if (!baseUrl) return null;

  const query = buildEncodedQuery(options);
  // `encodeURIComponent` on the whole query: it contains `^`, `=` and spaces
  // from team names, all of which need escaping inside a query parameter.
  return `${baseUrl.replace(/\/$/, "")}/${CHANGE_TABLE}_list.do?sysparm_query=${encodeURIComponent(query)}`;
}

/**
 * The unfiltered `change_request` list, or null when no instance is configured.
 *
 * Deliberately carries no `sysparm_query`. Every other link on this page
 * mirrors a CloudVision predicate so a count and the list behind it describe
 * the same activities; this one is the opposite affordance - the page title's
 * mark, meaning "all of them, in ServiceNow" - and a filter would make it
 * quietly answer a narrower question than it appears to.
 */
export function buildServiceNowTableUrl(baseUrl: string | null): string | null {
  if (!baseUrl) return null;
  return `${baseUrl.replace(/\/$/, "")}/${CHANGE_TABLE}_list.do`;
}

/**
 * The single record a Top-table row describes, or null when no instance is
 * configured.
 *
 * By `sys_id` rather than by number. The number is what the reader sees and
 * what they would search for, but it is not the key: `sysparm_query=number=…`
 * opens a filtered list a click away from the record, and a record that has
 * been renumbered would not be found at all. `sys_id` is immutable and
 * addresses the form directly.
 *
 * Same reasoning as the list links above - navigation for a person, opened in
 * their own session under their own permissions, carrying no credential of
 * ours.
 */
export function buildServiceNowRecordUrl(baseUrl: string | null, sysId: string): string | null {
  if (!baseUrl || !sysId) return null;
  return `${baseUrl.replace(/\/$/, "")}/${CHANGE_TABLE}.do?sys_id=${encodeURIComponent(sysId)}`;
}
