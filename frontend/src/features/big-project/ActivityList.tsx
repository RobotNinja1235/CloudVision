import { bidiDir } from "@/components/bidi";
import { formatDate } from "@/features/changes/formatting";
import { colourForType } from "@/features/changes/palette";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import { useRowSequence, type RowStepping } from "@/features/dashboards/recordSequence";
import { useOpenRecord } from "@/features/dashboards/useOpenRecord";
import type { ActivitySort, ActivitySortKey, ProjectActivity } from "@/types/bigProject";

import { HighlightedText } from "./highlight";

/**
 * The ServiceNow activity table - `פעילויות ServiceNow`.
 *
 * A real `<table>` with real headers, because it is tabular data and a grid of
 * divs is unreadable to a screen reader.
 *
 * **Every header sorts.** Clicking one sorts the whole list by that column,
 * descending; clicking it again reverses it. The sort is the server's - the table
 * is paged, so sorting the page the browser holds would reorder 25 rows of
 * thousands - and the header says which way it runs with `aria-sort`, which is
 * what a screen reader announces, and a mark, which is what everyone else sees.
 * A header is a button inside its `th`, so it is reachable and operable from the
 * keyboard and its name is still the column's name.
 *
 * Two reuses worth naming. The activity type swatch comes from the Phase 16.1
 * fixed semantic palette, keyed by category name - so `תחזוקה` is the same pink
 * here as on the Change dashboard, and a filter that narrows the population
 * cannot reassign anyone's colour. The record link comes from the accepted
 * Change link builder, which addresses by `sys_id` through the sanitised public
 * host and carries no credential.
 *
 * **No `מקור ההתאמה` column.** It printed the configured term that put each row
 * in the project, and with a single canonical phrase it printed the same value
 * on every row - a column of identical cells, taking width from the activity
 * name, which is the column a reader actually scans. The explanation it carried
 * has not been lost: the page states the project's terms once, above both
 * sections, which is where a fact that is the same for every row belongs.
 *
 * **The activity name is shown in full.** It used to clamp to two lines with the
 * rest behind a `title` tooltip - unreachable on a touch device, invisible to
 * anybody who does not think to hover, and absent from a printed page. A row is
 * as tall as its name needs.
 *
 * **The name is also the most prominent thing in its row**, and the phrase that
 * put the activity in the project - its `matched_terms` - is marked inside it,
 * so the reason for the row being here is visible in the row.
 *
 * **No value is truncated, and no cell runs over its neighbour.** Every value
 * cell wraps (see `.bp-table th, .bp-table td`); the two planned-window cells
 * carry `bp-table__when` so they wrap between the date and the time and never
 * inside either.
 *
 * **A row opens the activity.** Pressing a row (or Enter or Space on it) opens the activity in full:
 * the coordination page's own record dialog - the same fields, files and related lists, with the
 * arrows that step through this page's list - without the meeting's approval, which is decided on the
 * coordination page. The address becomes the activity's (`?activity=<sys_id>`), so it has a link and
 * Back is the way out. The number is still a link into ServiceNow, and following it does not open
 * the row.
 *
 * Planned start/end are rendered in the **application** timezone
 * (`formatDate`, from `changes/formatting`), never the browser's: a Change
 * planned for 08.09 at 23:30 Israel time must not read as 07.09 to a viewer
 * whose workstation is set to America/Los_Angeles.
 */

/**
 * The columns, in reading order, with the header the owner named for each.
 * "מצב" is "סטטוס"; the two dates say what they are; and the last is "מהות" - the
 * activity's nature (maintenance, upgrade, ...), which ChangeForge classifies. It is
 * not "סוג פעילות", ServiceNow's own `u_type` (a single coordination activity, an
 * incident procedure, a burst), which this table does not show.
 */
const ACTIVITY_COLUMNS: readonly {
  key: ActivitySortKey;
  label: string;
  className?: string;
}[] = [
  { key: "number", label: "מספר" },
  { key: "name", label: "שם הפעילות", className: "bp-table__name-col" },
  { key: "team", label: "צוות" },
  { key: "service", label: "שירות" },
  { key: "planned_start", label: "תאריך התחלה" },
  { key: "planned_end", label: "תאריך סיום" },
  { key: "state", label: "סטטוס" },
  { key: "nature", label: "מהות" },
];

/** What a header announces. `none` for a column the list is not sorted by. */
function ariaSort(
  sort: ActivitySort | null,
  key: ActivitySortKey,
): "ascending" | "descending" | "none" {
  if (sort?.key !== key) return "none";
  return sort.direction === "asc" ? "ascending" : "descending";
}

/**
 * The mark beside a header. Two faint chevrons say "this sorts"; the one the
 * list runs by is solid and points the way it runs - down for descending, up for
 * ascending. Decorative: `aria-sort` carries the meaning.
 */
function SortMark({ direction }: { direction: "asc" | "desc" | null }) {
  return (
    <svg
      className="bp-table__sort-mark"
      viewBox="0 0 10 14"
      aria-hidden="true"
      focusable="false"
      data-direction={direction ?? "none"}
    >
      <path
        className="bp-table__sort-up"
        d="M5 1.2 8.6 5.6H1.4Z"
        opacity={direction === "desc" ? 0.18 : 1}
      />
      <path
        className="bp-table__sort-down"
        d="M5 12.8 1.4 8.4H8.6Z"
        opacity={direction === "asc" ? 0.18 : 1}
      />
    </svg>
  );
}

/** The rows of the list, as a list the opened activity can be stepped through. */
const ACTIVITY_STEPPING: RowStepping<ProjectActivity> = {
  kind: "activity",
  describe: (activity) => ({ number: activity.number, title: activity.short_description }),
};

export function ActivityList({
  activities,
  serviceNowBaseUrl,
  timeZone,
  sort,
  onSort,
}: {
  activities: ProjectActivity[];
  serviceNowBaseUrl: string | null;
  timeZone: string;
  /** The column the list is sorted by, or null while it is in its default order. */
  sort: ActivitySort | null;
  onSort: (key: ActivitySortKey) => void;
}) {
  const openRecord = useOpenRecord();
  const raise = useRowSequence(activities, ACTIVITY_STEPPING);
  const open = (activity: ProjectActivity) => {
    raise();
    openRecord.open("activity", activity.sys_id, { title: activity.short_description });
  };
  return (
    <div className="bp-table__wrap">
      <table className="bp-table">
        <thead>
          <tr>
            {ACTIVITY_COLUMNS.map((column) => (
              <th
                key={column.key}
                scope="col"
                className={column.className}
                aria-sort={ariaSort(sort, column.key)}
              >
                <button type="button" className="bp-table__sort" onClick={() => onSort(column.key)}>
                  {column.label}
                  <SortMark direction={sort?.key === column.key ? sort.direction : null} />
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {activities.map((activity) => {
            const url = buildServiceNowRecordUrl(serviceNowBaseUrl, activity.sys_id);
            return (
              <tr
                key={activity.sys_id}
                className="bp-table__row"
                tabIndex={0}
                onClick={(event) => {
                  // The number is a link into ServiceNow: following it is not opening the row.
                  if ((event.target as HTMLElement).closest("a")) return;
                  open(activity);
                }}
                onKeyDown={(event) => {
                  if (event.target !== event.currentTarget) return;
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    open(activity);
                  }
                }}
              >
                <td>
                  {url ? (
                    <a href={url} target="_blank" rel="noopener noreferrer">
                      {activity.number ?? activity.sys_id}
                    </a>
                  ) : (
                    (activity.number ?? activity.sys_id)
                  )}
                </td>
                <td className="bp-table__name-col">
                  <span className="bp-table__name" dir={bidiDir(activity.short_description)}>
                    <HighlightedText
                      text={activity.short_description ?? "—"}
                      terms={activity.matched_terms}
                    />
                  </span>
                </td>
                <td>{activity.team}</td>
                <td>{activity.service}</td>
                <td className="bp-table__when">{formatDate(activity.planned_start, timeZone)}</td>
                <td className="bp-table__when">{formatDate(activity.planned_end, timeZone)}</td>
                <td>{activity.state_label}</td>
                <td>
                  <span className="bp-table__nature">
                    <span
                      className="bp-table__swatch"
                      style={{ backgroundColor: colourForType(activity.change_type) }}
                      aria-hidden="true"
                    />
                    {activity.change_type}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
