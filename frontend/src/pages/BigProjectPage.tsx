import { useState } from "react";

import { useProjectActivities, useProjectTimeline, type ActivityFilters } from "@/api/bigProject";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { ActivityList } from "@/features/big-project/ActivityList";
import { ProgressTimeline } from "@/features/big-project/ProgressTimeline";
import { ACTIVITIES_AXIS_LABEL, TIMELINE_AXIS_LABEL } from "@/types/bigProject";

/**
 * The Big Project page.
 *
 * An evidence-backed history of one long-running initiative, in two sections
 * that answer different questions from different sources:
 *
 * **`ציר התקדמות`** - what was discussed, from the accepted Phase 09 WhatsApp
 * projection, grouped into conversations by Phase 09's own rule.
 *
 * **`פעילויות ServiceNow`** - what was planned and executed, from the Change
 * mirror.
 *
 * The sections are separate requests on purpose. A deployment that has never
 * imported a WhatsApp export still has a complete activity list, and a slow
 * activity query must not hold up the timeline. One failure is one failure.
 *
 * **There is no date filter, and that is a decision rather than an omission.**
 * This route is not opted into the Phase 12 shared toolbar, and adding one
 * because every other statistics page has one would impose a single time
 * contract on two sections whose natural clocks are genuinely different: a
 * conversation happens when it is written, and a Change is planned for a
 * window that may be months away. Each section states its own axis instead.
 *
 * Nothing here is model-generated. A timeline card's text is an excerpt of the
 * messages behind it, labelled as one.
 */

const PAGE_SIZE = 25;

/**
 * The one empty state this page has, said once so both sections say it
 * identically.
 *
 * It replaces a "no term is configured yet" notice. The Big Project phrase is
 * now a product decision with a canonical default, so the page always knows
 * what it is looking for - an empty result means the project genuinely has
 * nothing matching, which is an ordinary answer rather than a setup problem.
 */
const NO_DATA_MESSAGE = "לא נמצאו נתונים הקשורים לפרויקט הגדול";

function SectionState({
  isLoading,
  error,
  onRetry,
  isEmpty,
  emptyMessage,
  children,
}: {
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
  isEmpty: boolean;
  emptyMessage: string;
  children: React.ReactNode;
}) {
  if (isLoading) {
    return (
      <div className="bp-state" role="status">
        <span className="visually-hidden">טוען…</span>
        <span className="skeleton bp-state__bar" />
        <span className="skeleton bp-state__bar bp-state__bar--short" />
      </div>
    );
  }
  if (error) {
    // A failure is not a quiet period. Rendering an empty list here would make
    // "we could not ask" and "we asked and there was nothing" identical.
    return (
      <div className="bp-state bp-state--error" role="alert">
        <p>לא הצלחתי לטעון את הנתונים.</p>
        <button type="button" className="bp-state__retry" onClick={onRetry}>
          נסה שוב
        </button>
      </div>
    );
  }
  if (isEmpty) {
    return <p className="bp-state">{emptyMessage}</p>;
  }
  return <>{children}</>;
}

export function BigProjectPage() {
  const [newestFirst, setNewestFirst] = useState(true);
  const [timelineOffset, setTimelineOffset] = useState(0);
  const [filters, setFilters] = useState<ActivityFilters>({
    search: "",
    team: "",
    service: "",
    offset: 0,
  });

  const { data: config } = useUiConfig();
  const timeline = useProjectTimeline(newestFirst, PAGE_SIZE, timelineOffset);
  const activities = useProjectActivities(filters, PAGE_SIZE);

  const serviceNowBaseUrl = config?.servicenow_base_url ?? null;
  // The application timezone, never the browser's - every instant on this
  // page (a WhatsApp discussion, a planned Change window) must read the same
  // business date/time regardless of the viewer's workstation clock.
  const timeZone = config?.timezone ?? FALLBACK_TIMEZONE;
  // Either section can answer first; whichever has, its answer is authoritative
  // about the terms, because both read the same resolved set.
  const terms = timeline.data?.configuration.terms ?? activities.data?.configuration.terms ?? [];

  const total = activities.data?.total ?? 0;
  const offset = filters.offset;
  const shown = activities.data?.items.length ?? 0;

  const timelineTotal = timeline.data?.total ?? 0;
  const timelineShown = timeline.data?.items.length ?? 0;

  function narrow(change: Partial<ActivityFilters>) {
    // Any filter change returns to the first page. Staying on page four of a
    // narrower result would show an empty table the reader cannot explain.
    setFilters((current) => ({ ...current, ...change, offset: 0 }));
  }

  function reorder(next: boolean) {
    // Reversing the order reshuffles which events land on which page, so
    // staying on page three of the old order would show the reader an
    // arbitrary slice of the new one.
    setNewestFirst(next);
    setTimelineOffset(0);
  }

  return (
    <main className="page bp-page" aria-labelledby="big-project-title">
      <header className="page-head">
        <h1 id="big-project-title" className="page__title">
          הפרויקט הגדול
        </h1>
        <p className="page-head__lead">
          מעקב אחר התקדמות הפרויקט והפעילויות הקשורות אליו, מתוך WhatsApp ומתוך ServiceNow.
        </p>
        {terms.length > 0 ? (
          <p className="bp-terms">
            {"מונחי הפרויקט: "}
            <span className="bp-terms__value">{terms.join(", ")}</span>
          </p>
        ) : null}
      </header>

      <section className="panel bp-section" aria-labelledby="bp-timeline-title">
        <header className="panel__header">
          <h2 id="bp-timeline-title" className="panel__title">
            ציר התקדמות
          </h2>
          <span className="panel__axis">{TIMELINE_AXIS_LABEL}</span>
        </header>

        <div className="bp-controls">
          <label className="bp-controls__field">
            <span className="bp-controls__label">סדר כרונולוגי</span>
            <select
              className="bp-controls__select"
              value={newestFirst ? "newest" : "oldest"}
              onChange={(event) => reorder(event.target.value === "newest")}
            >
              <option value="newest">החדש ביותר קודם</option>
              <option value="oldest">הישן ביותר קודם</option>
            </select>
          </label>
        </div>

        <SectionState
          isLoading={timeline.isPending}
          error={timeline.error}
          onRetry={() => void timeline.refetch()}
          isEmpty={(timeline.data?.items.length ?? 0) === 0}
          emptyMessage={
            // The one distinction still worth drawing: nothing was ever
            // imported, versus an import that never discussed the project.
            timeline.data && !timeline.data.projection_available
              ? "לא יובא קובץ WhatsApp, ולכן אין ציר התקדמות להציג."
              : NO_DATA_MESSAGE
          }
        >
          <>
            <ProgressTimeline
              events={timeline.data?.items ?? []}
              serviceNowBaseUrl={serviceNowBaseUrl}
              timeZone={timeZone}
            />
            <div className="bp-paging">
              <button
                type="button"
                className="bp-paging__button"
                disabled={timelineOffset === 0}
                onClick={() => setTimelineOffset((current) => Math.max(0, current - PAGE_SIZE))}
              >
                הקודם
              </button>
              <span className="bp-paging__status">
                {`מוצגים ${timelineShown} מתוך ${timelineTotal} עדכונים`}
              </span>
              <button
                type="button"
                className="bp-paging__button"
                disabled={timelineOffset + timelineShown >= timelineTotal}
                onClick={() => setTimelineOffset((current) => current + PAGE_SIZE)}
              >
                הבא
              </button>
            </div>
          </>
        </SectionState>
      </section>

      <section className="panel bp-section" aria-labelledby="bp-activities-title">
        <header className="panel__header">
          <h2 id="bp-activities-title" className="panel__title">
            פעילויות ServiceNow
          </h2>
          <span className="panel__axis">{ACTIVITIES_AXIS_LABEL}</span>
        </header>

        <div className="bp-controls">
          <label className="bp-controls__field">
            <span className="bp-controls__label">חיפוש חופשי</span>
            <input
              type="search"
              className="bp-controls__input"
              value={filters.search}
              placeholder="בתוך פעילויות הפרויקט"
              onChange={(event) => narrow({ search: event.target.value })}
            />
          </label>
          <label className="bp-controls__field">
            <span className="bp-controls__label">צוות</span>
            <select
              className="bp-controls__select"
              value={filters.team}
              onChange={(event) => narrow({ team: event.target.value })}
            >
              <option value="">כל הצוותים</option>
              {(activities.data?.teams ?? []).map((team) => (
                <option key={team} value={team}>
                  {team}
                </option>
              ))}
            </select>
          </label>
          <label className="bp-controls__field">
            <span className="bp-controls__label">שירות</span>
            <select
              className="bp-controls__select"
              value={filters.service}
              onChange={(event) => narrow({ service: event.target.value })}
            >
              <option value="">כל השירותים</option>
              {(activities.data?.services ?? []).map((service) => (
                <option key={service} value={service}>
                  {service}
                </option>
              ))}
            </select>
          </label>
        </div>

        <SectionState
          isLoading={activities.isPending}
          error={activities.error}
          onRetry={() => void activities.refetch()}
          isEmpty={shown === 0}
          emptyMessage={NO_DATA_MESSAGE}
        >
          <>
            <ActivityList
              activities={activities.data?.items ?? []}
              serviceNowBaseUrl={serviceNowBaseUrl}
              timeZone={timeZone}
            />
            <div className="bp-paging">
              <button
                type="button"
                className="bp-paging__button"
                disabled={offset === 0}
                onClick={() =>
                  setFilters((current) => ({
                    ...current,
                    offset: Math.max(0, current.offset - PAGE_SIZE),
                  }))
                }
              >
                הקודם
              </button>
              <span className="bp-paging__status">{`מוצגות ${shown} מתוך ${total} פעילויות`}</span>
              <button
                type="button"
                className="bp-paging__button"
                disabled={offset + shown >= total}
                onClick={() =>
                  setFilters((current) => ({
                    ...current,
                    offset: current.offset + PAGE_SIZE,
                  }))
                }
              >
                הבא
              </button>
            </div>
          </>
        </SectionState>
      </section>
    </main>
  );
}
