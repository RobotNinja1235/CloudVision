import { useState } from "react";

import { useProjectActivities, useProjectMessages, type ActivityFilters } from "@/api/bigProject";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { ActivityList } from "@/features/big-project/ActivityList";
import { MessageList } from "@/features/big-project/MessageList";
import { ACTIVITIES_SECTION_TITLE, MESSAGES_SECTION_TITLE } from "@/types/bigProject";

/**
 * The Big Project page.
 *
 * An evidence-backed history of one long-running initiative, in two sections
 * that answer different questions from different sources, side by side:
 *
 * **`הודעות WhatsApp על הפרויקט הגדול`** - what was said, from the accepted
 * Phase 09 projection. Each message once, in its own words.
 *
 * **`פעילויות על הפרויקט הגדול`** - what was planned and executed, from the Change
 * mirror.
 *
 * Side by side rather than stacked, because the two are read against each
 * other: a reader asking "we said we were blocked on security - is there a
 * Change for that?" should not have to scroll between the halves of the answer.
 * They stack below the desktop breakpoint, where two columns would make both
 * unusable rather than one.
 *
 * The sections are separate requests on purpose. A deployment that has never
 * imported a WhatsApp export still has a complete activity list, and a slow
 * activity query must not hold up the messages. One failure is one failure.
 *
 * **There is no date filter, and that is a decision rather than an omission.**
 * This route is not opted into the Phase 12 shared toolbar, and adding one
 * because every other statistics page has one would impose a single time
 * contract on two sections whose natural clocks are genuinely different: a
 * message happens when it is written, and a Change is planned for a window that
 * may be months away.
 *
 * Nothing here is model-generated, and nothing is summarised: a message card
 * shows the message.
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
  const [messageOffset, setMessageOffset] = useState(0);
  const [sender, setSender] = useState("");
  const [filters, setFilters] = useState<ActivityFilters>({
    search: "",
    team: "",
    service: "",
    offset: 0,
  });

  const { data: config } = useUiConfig();
  const messages = useProjectMessages(newestFirst, PAGE_SIZE, messageOffset, sender);
  const activities = useProjectActivities(filters, PAGE_SIZE);

  const serviceNowBaseUrl = config?.servicenow_base_url ?? null;
  // The application timezone, never the browser's - every instant on this
  // page (a WhatsApp message, a planned Change window) must read the same
  // business date/time regardless of the viewer's workstation clock.
  const timeZone = config?.timezone ?? FALLBACK_TIMEZONE;
  // Either section can answer first; whichever has, its answer is authoritative
  // about the terms, because both read the same resolved set.
  const terms = messages.data?.configuration.terms ?? activities.data?.configuration.terms ?? [];

  const total = activities.data?.total ?? 0;
  const offset = filters.offset;
  const shown = activities.data?.items.length ?? 0;

  const messageTotal = messages.data?.total ?? 0;
  const messageShown = messages.data?.items.length ?? 0;

  function narrow(change: Partial<ActivityFilters>) {
    // Any filter change returns to the first page. Staying on page four of a
    // narrower result would show an empty table the reader cannot explain.
    setFilters((current) => ({ ...current, ...change, offset: 0 }));
  }

  function reorder(next: boolean) {
    // Reversing the order reshuffles which messages land on which page, so
    // staying on page three of the old order would show the reader an
    // arbitrary slice of the new one.
    setNewestFirst(next);
    setMessageOffset(0);
  }

  function narrowSender(next: string) {
    // Same reasoning as `narrow`: a narrower population makes the current page
    // number meaningless, and page four of six results is an empty list the
    // reader cannot explain.
    setSender(next);
    setMessageOffset(0);
  }

  return (
    <main
      className="page bp-page all-dashboards-and-big-project"
      aria-labelledby="big-project-title"
    >
      <header className="page-head">
        <h1 id="big-project-title" className="page__title">
          הפרויקט הגדול
        </h1>
        <p className="page-head__lead">
          מעקב אחר התקדמות הפרויקט הגדול והפעילויות הקשורות אליו, מתוך WhatsApp ומתוך ServiceNow.
        </p>
        {terms.length > 0 ? (
          <p className="bp-terms">
            {"מונחי הפרויקט: "}
            <span className="bp-terms__value">{terms.join(", ")}</span>
          </p>
        ) : null}
      </header>

      <div className="bp-columns">
        <section className="panel bp-section" aria-labelledby="bp-messages-title">
          <header className="panel__header">
            <h2 id="bp-messages-title" className="panel__title">
              {MESSAGES_SECTION_TITLE}
            </h2>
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
            <label className="bp-controls__field">
              <span className="bp-controls__label">שולח</span>
              <select
                className="bp-controls__select"
                value={sender}
                onChange={(event) => narrowSender(event.target.value)}
              >
                <option value="">כל השולחים</option>
                {(messages.data?.senders ?? []).map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <SectionState
            isLoading={messages.isPending}
            error={messages.error}
            onRetry={() => void messages.refetch()}
            isEmpty={(messages.data?.items.length ?? 0) === 0}
            emptyMessage={
              // Three different facts, not one. Nothing was ever imported;
              // an import that never discussed the project; or a sender filter
              // that excluded everything - the last is the reader's own doing
              // and saying "no project data" would send them looking for a
              // problem that is one dropdown away.
              messages.data && !messages.data.projection_available
                ? "לא יובא קובץ WhatsApp, ולכן אין הודעות להציג."
                : sender
                  ? `לא נמצאו הודעות על הפרויקט הגדול מאת ${sender}`
                  : NO_DATA_MESSAGE
            }
          >
            <>
              <MessageList
                messages={messages.data?.items ?? []}
                serviceNowBaseUrl={serviceNowBaseUrl}
                timeZone={timeZone}
              />
              <div className="bp-paging">
                <button
                  type="button"
                  className="bp-paging__button"
                  disabled={messageOffset === 0}
                  onClick={() => setMessageOffset((current) => Math.max(0, current - PAGE_SIZE))}
                >
                  הקודם
                </button>
                <span className="bp-paging__status">
                  {`מוצגות ${messageShown} מתוך ${messageTotal} הודעות`}
                </span>
                <button
                  type="button"
                  className="bp-paging__button"
                  disabled={messageOffset + messageShown >= messageTotal}
                  onClick={() => setMessageOffset((current) => current + PAGE_SIZE)}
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
              {ACTIVITIES_SECTION_TITLE}
            </h2>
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
      </div>
    </main>
  );
}
