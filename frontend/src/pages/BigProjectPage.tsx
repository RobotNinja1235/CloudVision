import { useState } from "react";

import { useProjectActivities, useProjectTimeline, type ActivityFilters } from "@/api/bigProject";
import { useUiConfig } from "@/api/uiConfig";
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

/** Said once, where both sections can be told apart by a reader. */
const NOT_CONFIGURED_TITLE = "טרם הוגדר מונח לפרויקט הגדול";

function NotConfigured() {
  return (
    <div className="bp-state bp-state--notice" role="status">
      <p className="bp-state__title">{NOT_CONFIGURED_TITLE}</p>
      <p>
        חברות הפעילויות והשיחות בפרויקט נקבעת לפי מונח מוגדר. כל עוד לא הוגדר מונח, CloudVision אינו
        בוחר רשומות — הוא אינו מנחש מונח מתוך הנתונים ואינו מציג את כל הפעילויות.
      </p>
      <p className="bp-state__hint">ההגדרה נעשית בהגדרת השרת, בשדה BIG_PROJECT_TERMS.</p>
    </div>
  );
}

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
  const [filters, setFilters] = useState<ActivityFilters>({
    search: "",
    team: "",
    service: "",
    offset: 0,
  });

  const { data: config } = useUiConfig();
  const timeline = useProjectTimeline(newestFirst);
  const activities = useProjectActivities(filters, PAGE_SIZE);

  const serviceNowBaseUrl = config?.servicenow_base_url ?? null;
  // Either section can answer first; whichever has, its answer is authoritative
  // about the configuration, because both read the same setting.
  const configured =
    timeline.data?.configuration.configured ?? activities.data?.configuration.configured;
  const terms = timeline.data?.configuration.terms ?? activities.data?.configuration.terms ?? [];

  const total = activities.data?.total ?? 0;
  const offset = filters.offset;
  const shown = activities.data?.items.length ?? 0;

  function narrow(change: Partial<ActivityFilters>) {
    // Any filter change returns to the first page. Staying on page four of a
    // narrower result would show an empty table the reader cannot explain.
    setFilters((current) => ({ ...current, ...change, offset: 0 }));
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
        {configured && terms.length > 0 ? (
          <p className="bp-terms">
            {"מונחי הפרויקט: "}
            <span className="bp-terms__value">{terms.join(", ")}</span>
          </p>
        ) : null}
      </header>

      {configured === false ? <NotConfigured /> : null}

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
              onChange={(event) => setNewestFirst(event.target.value === "newest")}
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
            timeline.data && !timeline.data.configuration.configured
              ? NOT_CONFIGURED_TITLE
              : timeline.data && !timeline.data.projection_available
                ? "לא יובא קובץ WhatsApp, ולכן אין ציר התקדמות להציג."
                : "לא נמצאו עדכוני התקדמות עבור מונחי הפרויקט."
          }
        >
          <ProgressTimeline
            events={timeline.data?.items ?? []}
            serviceNowBaseUrl={serviceNowBaseUrl}
          />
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
          emptyMessage={
            activities.data && !activities.data.configuration.configured
              ? NOT_CONFIGURED_TITLE
              : "לא נמצאו פעילויות ServiceNow התואמות למונחי הפרויקט."
          }
        >
          <>
            <ActivityList
              activities={activities.data?.items ?? []}
              serviceNowBaseUrl={serviceNowBaseUrl}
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
