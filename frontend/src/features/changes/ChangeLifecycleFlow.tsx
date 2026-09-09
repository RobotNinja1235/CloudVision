import { useChangeLifecycle } from "@/api/changeDashboard";
import { useUiConfig } from "@/api/uiConfig";

import { buildServiceNowListUrl } from "./serviceNowLinks";
import type { ChangeFilters } from "./useChangeFilters";

/**
 * The lifecycle strip: how many activities sit at each stage.
 *
 * Four arrows and a circle, drawn left to right. The page is RTL, so the
 * direction is set explicitly on this one container rather than inherited -
 * the sequence is a process running from start to finish, and mirroring it
 * would make the arrows point backwards through it. Only the arrangement is
 * LTR; the labels inside stay Hebrew and read normally.
 *
 * Deliberately not completed-only. Counting the stages that are *not* finished
 * is the entire purpose, and the backend applies its own predicate for this
 * endpoint - the planned start, which is the date an unfinished activity
 * actually has.
 *
 * Canceled is absent. It is an exit from the path rather than a stage on it,
 * and drawing it as a sixth shape would suggest activities pass through it.
 */

/** The strip's stages, in the order they are drawn. */
const SEQUENCE = [
  // The parenthetical gloss is gone and the footnote is singular, both to
  // the Phase 15.6 contract. "(חדשות)" said nothing the count and the label
  // did not already say, and it read as a second status beside "נפתח".
  { uState: -5, label: "נפתח", footnote: "לא הועבר למנכ״ל" },
  { uState: -2, label: "ממתין לאישור" },
  { uState: -3, label: "ממתין לביצוע" },
  { uState: -1, label: "בביצוע" },
  { uState: 3, label: "הסתיימו", terminal: true },
] as const;

/** The calendar date a range boundary falls on, for the ServiceNow query. */
function calendarDate(iso: string | undefined, timezone: string): string {
  if (!iso) return "";
  // Formatted in the application zone rather than sliced off the ISO string:
  // the ISO form is UTC, and slicing it moves the day whenever the zone offset
  // pushes midnight across a date boundary.
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date(iso));
  return parts;
}

export function ChangeLifecycleFlow({ filters }: { filters: ChangeFilters }) {
  const lifecycle = useChangeLifecycle(filters.range, filters.team);
  const { data: config } = useUiConfig();

  const counts = new Map(
    (lifecycle.data?.statuses ?? []).map((status) => [status.u_state, status.count]),
  );
  // The field the backend counted on, so the link and the count agree.
  const dateField = lifecycle.data?.axis_field ?? "start_date";
  const from = calendarDate(filters.range?.from, filters.timezone);
  const to = calendarDate(filters.range?.to, filters.timezone);

  return (
    <section className="lifecycle" aria-label="מצב הפעילויות">
      {lifecycle.isError ? (
        <p className="panel__state panel__state--error" role="alert">
          לא הצלחתי לטעון את מצב הפעילויות.
        </p>
      ) : (
        <ol className="lifecycle__flow">
          {SEQUENCE.map((stage) => {
            const count = counts.get(stage.uState) ?? 0;
            const href = buildServiceNowListUrl({
              baseUrl: config?.servicenow_base_url ?? null,
              uState: stage.uState,
              team: filters.team,
              from,
              to,
              dateField,
            });

            const body = (
              <>
                <span className="lifecycle__count">{count}</span>
                <span className="lifecycle__label">{stage.label}</span>
                {"footnote" in stage && stage.footnote ? (
                  <span className="lifecycle__footnote">{stage.footnote}</span>
                ) : null}
              </>
            );

            const shapeClass = `lifecycle__shape lifecycle__shape--${
              "terminal" in stage && stage.terminal ? "circle" : "arrow"
            }`;

            return (
              <li key={stage.uState} className="lifecycle__stage">
                {href ? (
                  <a
                    className={shapeClass}
                    href={href}
                    target="_blank"
                    // `noopener` matters: without it the opened tab gets a
                    // handle back to this one and can navigate it.
                    rel="noopener noreferrer"
                    data-u-state={stage.uState}
                    aria-label={`${stage.label}: ${count} פעילויות. פתיחה ב-ServiceNow`}
                  >
                    {body}
                  </a>
                ) : (
                  // No instance configured. Plain text rather than a link to
                  // nowhere, which would look like it should work.
                  <div className={shapeClass} data-u-state={stage.uState}>
                    {body}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
