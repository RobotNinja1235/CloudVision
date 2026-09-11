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

/** One second, in milliseconds. The resolution ServiceNow stores instants at. */
const SECOND_MS = 1000;

/**
 * A range boundary, moved to the whole second ServiceNow can actually express.
 *
 * ServiceNow stores `glide_date_time` to the second and its REST API renders
 * it `YYYY-MM-DD HH:MM:SS`; every one of the 722 mirrored instants in the
 * DEVELOPMENT instance lands on a whole second. The dashboard's rolling
 * presets, meanwhile, end at the millisecond the question was asked. So a
 * boundary has to lose its fraction somewhere, and the direction it loses it
 * in decides whether the count and the list still agree.
 *
 * **Up, not down.** Both bounds round up to the next whole second. For a
 * source instant `t` that lies on a whole second, and a boundary `b`:
 *
 * - `t >= b` exactly when `t >= ceil(b)` - the least whole second not before
 *   `b` is `ceil(b)`, so no whole second sits between them;
 * - `t < b` exactly when `t < ceil(b)` - the greatest whole second before `b`
 *   is `ceil(b) - 1s`, which is also the greatest one before `ceil(b)`.
 *
 * Both halves of the half-open bracket therefore select the same rows after
 * rounding as before it, and the link asks ServiceNow the question the
 * dashboard answered.
 *
 * Truncating instead - which is what `Intl` does if you let it, and what this
 * did until the parity was checked - breaks both halves. With a window of
 * `…52.666`, a row at `…52` is outside the dashboard's lower bound but inside
 * a floored `>= …52`, and inside the dashboard's upper bound but outside a
 * floored `< …52`. One row, wrong in opposite directions at each end.
 *
 * An instant already on a whole second is returned unmoved.
 */
function ceilToSecond(moment: Date): Date {
  return new Date(Math.ceil(moment.getTime() / SECOND_MS) * SECOND_MS);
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
 * Sub-second parts are normalised by `ceilToSecond` before formatting, which
 * is what keeps the two populations identical; see its note for the argument.
 *
 * Formatted in the application zone rather than sliced off the ISO string: the
 * ISO form is UTC, and slicing it moves the day whenever the offset pushes
 * midnight across a date boundary. `en-CA` gives `YYYY-MM-DD`, and `hourCycle`
 * `h23` keeps midnight as `00` rather than `24`.
 */
export function sourceDateTime(iso: string | undefined, timeZone: string): string {
  if (!iso) return "";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  const moment = ceilToSecond(parsed);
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
 * uses, so a record on the boundary is counted once and appears in one list.
 *
 * They are compared at second resolution because that is the resolution
 * ServiceNow *stores* at - not the resolution the dashboard works at, which is
 * the millisecond. `sourceDateTime` reconciles the two by rounding each bound
 * up, which leaves the selected population unchanged; the argument is written
 * out there.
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
