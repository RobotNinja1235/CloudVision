/**
 * Links into the ServiceNow `problem` table.
 *
 * Navigation for a person, not an integration. CloudVision never writes to
 * ServiceNow; a link the user clicks opens in their own session, under their
 * own permissions, and carries no credential of ours. The base URL comes from
 * `/api/ui-config`, which allow-lists the public host and nothing else — any
 * path, query or embedded credential in the configured value is discarded
 * before it reaches the browser.
 *
 * Written here rather than reused from the Changes feature: that module's
 * builders bind `change_request` as a constant and its query mirrors Change
 * predicates that have no Problem equivalent. Generalising it would mean
 * editing a Phase 15 module that is under review; when that review closes, the
 * two are worth folding into one table-parameterised helper.
 */

/** The list view these links point into. */
const PROBLEM_TABLE = "problem";

function origin(baseUrl: string): string {
  return baseUrl.replace(/\/$/, "");
}

/**
 * The single record a table row describes, or null when no instance is
 * configured.
 *
 * By `sys_id` rather than by number. The number is what the reader sees and
 * what they would search for, but it is not the key: `sysparm_query=number=…`
 * opens a filtered list a click away from the record, and a record that has
 * been renumbered would not be found at all. `sys_id` is immutable and
 * addresses the form directly.
 *
 * Null rather than a guessed host: a link to nowhere is worse than no link,
 * because it looks like it should work.
 */
export function buildProblemRecordUrl(baseUrl: string | null, sysId: string): string | null {
  if (!baseUrl || !sysId) return null;
  return `${origin(baseUrl)}/${PROBLEM_TABLE}.do?sys_id=${encodeURIComponent(sysId)}`;
}

/**
 * The unfiltered `problem` list, or null when no instance is configured.
 *
 * Deliberately carries no `sysparm_query`. It is the page title's affordance —
 * "all of them, in ServiceNow" — and a filter would make it quietly answer a
 * narrower question than it appears to.
 */
export function buildProblemTableUrl(baseUrl: string | null): string | null {
  if (!baseUrl) return null;
  return `${origin(baseUrl)}/${PROBLEM_TABLE}_list.do`;
}
