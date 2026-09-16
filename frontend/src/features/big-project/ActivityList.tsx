import { formatDate } from "@/features/changes/formatting";
import { colourForType } from "@/features/changes/palette";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type { ProjectActivity } from "@/types/bigProject";

/**
 * The ServiceNow activity table - `פעילויות ServiceNow`.
 *
 * A real `<table>` with real headers, because it is tabular data and a grid of
 * divs is unreadable to a screen reader.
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
 * **No value is truncated, and no cell runs over its neighbour.** Every value
 * cell wraps (see `.bp-table th, .bp-table td`); the two planned-window cells
 * carry `bp-table__when` so they wrap between the date and the time and never
 * inside either.
 *
 * Planned start/end are rendered in the **application** timezone
 * (`formatDate`, from `changes/formatting`), never the browser's: a Change
 * planned for 08.09 at 23:30 Israel time must not read as 07.09 to a viewer
 * whose workstation is set to America/Los_Angeles.
 */

export function ActivityList({
  activities,
  serviceNowBaseUrl,
  timeZone,
}: {
  activities: ProjectActivity[];
  serviceNowBaseUrl: string | null;
  timeZone: string;
}) {
  return (
    <div className="bp-table__wrap">
      <table className="bp-table">
        <thead>
          <tr>
            <th scope="col">מספר</th>
            <th scope="col" className="bp-table__name-col">
              שם הפעילות
            </th>
            <th scope="col">צוות</th>
            <th scope="col">שירות</th>
            <th scope="col">התחלה מתוכננת</th>
            <th scope="col">סיום מתוכנן</th>
            <th scope="col">מצב</th>
            <th scope="col">סוג פעילות</th>
          </tr>
        </thead>
        <tbody>
          {activities.map((activity) => {
            const url = buildServiceNowRecordUrl(serviceNowBaseUrl, activity.sys_id);
            return (
              <tr key={activity.sys_id}>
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
                  <span className="bp-table__name">{activity.short_description ?? "—"}</span>
                </td>
                <td>{activity.team}</td>
                <td>{activity.service}</td>
                <td className="bp-table__when">{formatDate(activity.planned_start, timeZone)}</td>
                <td className="bp-table__when">{formatDate(activity.planned_end, timeZone)}</td>
                <td>{activity.state_label}</td>
                <td>
                  <span className="bp-table__type">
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
