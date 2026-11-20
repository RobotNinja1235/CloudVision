import type { RecordColumn } from "./RecordsDialog";

/**
 * The lists of requests: no name column - a request's name is the catalogue item's, the same on
 * every row of the budget lists - and the project where the team was, with the cluster (the
 * request's catalogue variable) after it (the cluster 2026-11-03; the project in the team's place
 * 2026-11-20). (The service is on the request's dialog, not in a table.)
 */
export const REQUEST_LIST: (layout: readonly RecordColumn[]) => readonly RecordColumn[] = (
  layout,
) =>
  layout
    .filter((column) => column !== "name")
    .flatMap((column) => (column === "team" ? (["project", "cluster"] as const) : [column]))
    .filter((column, index, all) => all.indexOf(column) === index);

/**
 * Every list of tickets - the stages of the rail and the bars of the charts - has the project
 * column (2026-10-23), after the team. Added to the usual columns, so a list that names its own
 * (False Urgent) is not touched.
 */
export const TICKET_LIST: (layout: readonly RecordColumn[]) => readonly RecordColumn[] = (
  layout,
) =>
  layout.includes("project")
    ? layout
    : layout.flatMap((column) => (column === "team" ? [column, "project" as const] : [column]));

/**
 * The columns with the status in them: a list that names no status column gets one, right after the
 * name (or after the number, on the lists with no name column). The owner asked for it on every list
 * of records on every page (2026-11-20); the page's own lists that already have one are untouched.
 * An activity's status is its `u_state`, drawn in the colours the activity pages use.
 */
export function withStatus(
  layout: readonly RecordColumn[],
  isActivity: boolean,
): readonly RecordColumn[] {
  if (layout.includes("status") || layout.includes("activity_status")) return layout;
  const status: RecordColumn = isActivity ? "activity_status" : "status";
  const anchor = layout.includes("name") ? layout.indexOf("name") : layout.indexOf("number");
  return [...layout.slice(0, anchor + 1), status, ...layout.slice(anchor + 1)];
}

/**
 * Every list of activities has the planned start and the planned end (2026-11-20), whatever else
 * the list shows. A list that is ordered by its planned start would draw the same moment twice, so
 * its own date column gives way to the two.
 */
export function withPlannedDates(
  layout: readonly RecordColumn[],
  dateKind: string,
): readonly RecordColumn[] {
  if (layout.includes("planned_start") && layout.includes("planned_end")) return layout;
  const rest = layout.filter(
    (column) =>
      column !== "planned_start" &&
      column !== "planned_end" &&
      !(column === "date" && dateKind === "planned_start"),
  );
  const at = rest.indexOf("date");
  const dates = ["planned_start", "planned_end"] as const;
  return at === -1 ? [...rest, ...dates] : [...rest.slice(0, at), ...dates, ...rest.slice(at)];
}
