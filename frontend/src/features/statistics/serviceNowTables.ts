/**
 * The ServiceNow list each statistics page is a view of.
 *
 * One table-parameterised builder, which `features/problems/serviceNowLinks.ts`
 * already predicted was the right shape: "when that review closes, the two are
 * worth folding into one table-parameterised helper". Phase 17.1 gives all four
 * dashboards the same header mark, so the alternative was a fourth and fifth
 * copy of the same three lines.
 *
 * Navigation for a person, not an integration. CloudVision never writes to
 * ServiceNow; a link the user clicks opens in their own session, under their own
 * permissions, and carries no credential of ours. The base URL comes from
 * `/api/ui-config`, which allow-lists the public host and nothing else - any
 * path, query or embedded credential in the configured value is discarded before
 * it reaches the browser.
 *
 * The record-level builders stay where they are. `change_request` links mirror
 * Change predicates that have no Problem equivalent, and folding those together
 * would mean one function with four callers and four different query dialects.
 */

/** The exact table each dashboard reads. Not a guess, and not interchangeable. */
export const STATISTICS_SOURCE_TABLES = {
  changes: "change_request",
  problems: "problem",
  tickets: "incident",
  requests: "sc_req_item",
} as const;

export type StatisticsSource = keyof typeof STATISTICS_SOURCE_TABLES;

/** The accessible label for each page's header mark. */
export const STATISTICS_SOURCE_LABELS: Record<StatisticsSource, string> = {
  changes: "פתח את כל הפעילויות ב-ServiceNow",
  problems: "פתח את כל התקלות ב-ServiceNow",
  tickets: "פתח את כל הטיקטים ב-ServiceNow",
  requests: "פתח את כל הבקשות ב-ServiceNow",
};

/**
 * The unfiltered list for one dashboard's table, or null when no instance is
 * configured.
 *
 * Deliberately carries no `sysparm_query`. It is the page title's affordance -
 * "all of them, in ServiceNow" - and a filter would make it quietly answer a
 * narrower question than it appears to.
 *
 * Null rather than a guessed host: a link to nowhere is worse than no link,
 * because it looks like it should work.
 */
export function buildStatisticsTableUrl(
  baseUrl: string | null,
  source: StatisticsSource,
): string | null {
  if (!baseUrl) return null;
  return `${baseUrl.replace(/\/$/, "")}/${STATISTICS_SOURCE_TABLES[source]}_list.do`;
}

/**
 * One record's form, or null when no instance is configured.
 *
 * By `sys_id` rather than by number, for the reason the Problem and Change
 * builders give: the number is what a reader sees, but it is not the key, and a
 * `sysparm_query=number=...` link opens a filtered list a click away from the
 * record. `sys_id` is immutable and addresses the form directly.
 */
export function buildStatisticsRecordUrl(
  baseUrl: string | null,
  source: StatisticsSource,
  sysId: string,
): string | null {
  if (!baseUrl || !sysId) return null;
  return `${baseUrl.replace(/\/$/, "")}/${STATISTICS_SOURCE_TABLES[source]}.do?sys_id=${encodeURIComponent(sysId)}`;
}
