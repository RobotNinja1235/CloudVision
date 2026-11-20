import { useState } from "react";

import { useProjectActivities, useProjectMessages, type ActivityFilters } from "@/api/bigProject";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { ActivityList } from "@/features/big-project/ActivityList";
import { OpenRecordDialog } from "@/features/dashboards/OpenRecordDialog";
import { MessageList } from "@/features/big-project/MessageList";
import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import {
  ACTIVITIES_SECTION_TITLE,
  MESSAGES_SECTION_TITLE,
  type ActivitySortKey,
} from "@/types/bigProject";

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
 * **One range for the page, the same control as the dashboards.** The page
 * mounts the shared `טווח זמן` selector in the header, at the title's height, and
 * sends its resolved range to both endpoints. The owner asked for it to be
 * exactly the Activities page's field with the same logic, so it is the shared
 * component and the shared state - a second implementation written to look alike
 * is where "last month" would start to mean two things. The server then places
 * each record on its own clock: a message by when it was sent, an activity by its
 * planned start, which is how the Activities dashboard places one. (The page used
 * to give each section its own pair of dates; that was replaced, not kept beside
 * the new control.)
 *
 * **What the range leaves out, the page says.** An activity with no planned start
 * has no place on a calendar, so a range cannot include it; the section reports
 * how many it left out instead of letting "nothing this week" and "nothing dated
 * this week" read the same.
 *
 * **Sorting is the server's.** Any header of the activity table sorts the whole
 * list by that column - descending on the first click, reversed on the next - and
 * a different column starts descending again. A change of order returns to the
 * first page: page four of a different order is a slice the reader did not ask
 * for.
 *
 * Cancelled activities are not part of the page. There is no status filter: the
 * `סטטוס` column stays, and its filter and the logic behind it are gone.
 *
 * Nothing here is model-generated, and nothing is summarised: a message card
 * shows the message.
 */

const PAGE_SIZE = 25;

/** The activity filters with nothing chosen: what "clear" returns to. */
const NO_ACTIVITY_FILTERS: ActivityFilters = {
  search: "",
  team: "",
  service: "",
  sort: null,
  offset: 0,
};

/**
 * What an empty section says, once, so both say it the same way. The range is
 * always in force on this page, so an empty list is "nothing in the range" until
 * the reader has also narrowed it with a filter of their own.
 */
const NO_MESSAGES_IN_RANGE = "לא נמצאו הודעות על הפרויקט הגדול בטווח שנבחר";
const NO_MESSAGES_FILTERED = "לא נמצאו הודעות על הפרויקט הגדול בסינון שנבחר";
const NO_ACTIVITIES_IN_RANGE = "לא נמצאו פעילויות על הפרויקט הגדול בטווח שנבחר";
const NO_ACTIVITIES_FILTERED = "לא נמצאו פעילויות על הפרויקט הגדול בסינון שנבחר";

/**
 * Why a message may say "no activity linked", in the one place a reader will
 * see it. A message is tied to an activity when its text names the activity's
 * number as a word of its own; nothing else about it is guessed.
 */
const LINK_HINT =
  "הודעה מקושרת לפעילות כשהיא מציינת את מספר הפעילות (למשל CHG0030072) כמילה נפרדת.";

function ClearFilters({ visible, onClear }: { visible: boolean; onClear: () => void }) {
  if (!visible) return null;
  return (
    <button type="button" className="bp-controls__clear" onClick={onClear}>
      ניקוי סינון
    </button>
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
        <p>לא ניתן לטעון את הנתונים.</p>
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

/** A selection that does not resolve asks nothing; the selector says what is wrong. */
function NoRange() {
  return <p className="bp-state">טווח הזמן שנבחר אינו תקין, ולכן לא מוצגים נתונים.</p>;
}

export function BigProjectPage() {
  const [newestFirst, setNewestFirst] = useState(true);
  const [messageOffset, setMessageOffset] = useState(0);
  const [sender, setSender] = useState("");
  const [messageSearch, setMessageSearch] = useState("");
  const [filters, setFilters] = useState<ActivityFilters>(NO_ACTIVITY_FILTERS);

  const { data: config } = useUiConfig();
  const serviceNowBaseUrl = config?.servicenow_base_url ?? null;
  // The application timezone, never the browser's - every instant on this
  // page (a WhatsApp message, a planned Change window) must read the same
  // business date/time regardless of the viewer's workstation clock.
  const timeZone = config?.timezone ?? FALLBACK_TIMEZONE;

  // The shared range. Null while the custom dates do not resolve, and then
  // neither section asks anything.
  const { range } = useTimeRange();
  const rangeWindow = range ? { from: range.from, to: range.to } : {};
  const hasRange = range !== null;

  // A different range is a different list: page three of the old one is a slice
  // of nothing the reader asked for. Adjusted during render rather than in an
  // effect, so no frame asks the server for an offset the new range cannot have.
  const rangeKey = range ? `${range.from}|${range.to}` : "";
  const [shownRange, setShownRange] = useState(rangeKey);
  if (shownRange !== rangeKey) {
    setShownRange(rangeKey);
    setMessageOffset(0);
    setFilters((current) => ({ ...current, offset: 0 }));
  }

  const messages = useProjectMessages({
    newestFirst,
    limit: PAGE_SIZE,
    offset: messageOffset,
    sender,
    search: messageSearch,
    window: rangeWindow,
    enabled: hasRange,
  });
  const activities = useProjectActivities(filters, PAGE_SIZE, rangeWindow, hasRange);

  const messagesFiltered = sender !== "" || messageSearch.trim() !== "";
  const activitiesFiltered =
    filters.search.trim() !== "" || filters.team !== "" || filters.service !== "";
  // Either section can answer first; whichever has, its answer is authoritative
  // about the terms, because both read the same resolved set.
  const terms = messages.data?.configuration.terms ?? activities.data?.configuration.terms ?? [];

  const total = activities.data?.total ?? 0;
  const offset = filters.offset;
  const shown = activities.data?.items.length ?? 0;

  const messageTotal = messages.data?.total ?? 0;
  const messageShown = messages.data?.items.length ?? 0;

  function narrow(change: Partial<Omit<ActivityFilters, "offset" | "sort">>) {
    // Any filter change returns to the first page. Staying on page four of a
    // narrower result would show an empty table the reader cannot explain.
    setFilters((current) => ({ ...current, ...change, offset: 0 }));
  }

  function sortBy(key: ActivitySortKey) {
    // The first click on a column sorts it descending, the next reverses it, and
    // a different column starts descending again - whatever the last one did.
    setFilters((current) => ({
      ...current,
      sort:
        current.sort?.key === key
          ? { key, direction: current.sort.direction === "desc" ? "asc" : "desc" }
          : { key, direction: "desc" },
      offset: 0,
    }));
  }

  function reorder(next: boolean) {
    // Reversing the order reshuffles which messages land on which page, so
    // staying on page three of the old order would show the reader an
    // arbitrary slice of the new one.
    setNewestFirst(next);
    setMessageOffset(0);
  }

  function narrowMessages(change: { sender?: string; search?: string }) {
    // Same reasoning as `narrow`: a narrower population makes the current page
    // number meaningless, and page four of six results is an empty list the
    // reader cannot explain.
    if (change.sender !== undefined) setSender(change.sender);
    if (change.search !== undefined) setMessageSearch(change.search);
    setMessageOffset(0);
  }

  function clearMessageFilters() {
    narrowMessages({ sender: "", search: "" });
  }

  function clearActivityFilters() {
    // Sorting is how the table is read, not a filter on it: clearing the filters
    // leaves the order the reader chose.
    setFilters((current) => ({ ...NO_ACTIVITY_FILTERS, sort: current.sort }));
  }

  const undated = activities.data?.undated_count ?? 0;

  return (
    <main
      className="page bp-page all-dashboards-and-big-project"
      aria-labelledby="big-project-title"
    >
      <StatisticsHeader
        titleId="big-project-title"
        title="הפרויקט הגדול"
        lead="מעקב אחר התקדמות הפרויקט הגדול"
        compact
      />

      {terms.length > 0 ? (
        <p className="bp-terms">
          {"מונחי הפרויקט: "}
          <span className="bp-terms__value">{terms.join(", ")}</span>
        </p>
      ) : null}

      <div className="bp-columns">
        <section className="panel bp-section" aria-labelledby="bp-messages-title">
          <header className="panel__header bp-section__header">
            <h2 id="bp-messages-title" className="panel__title">
              {MESSAGES_SECTION_TITLE}
            </h2>
            <ClearFilters visible={messagesFiltered} onClear={clearMessageFilters} />
          </header>

          <div className="bp-controls bp-controls--messages" role="group" aria-label="סינון הודעות">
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
                onChange={(event) => narrowMessages({ sender: event.target.value })}
              >
                <option value="">כל השולחים</option>
                {(messages.data?.senders ?? []).map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
            <label className="bp-controls__field bp-controls__field--wide">
              <span className="bp-controls__label">חיפוש בהודעות</span>
              <input
                type="search"
                className="bp-controls__input"
                value={messageSearch}
                placeholder="בתוך הודעות הפרויקט"
                onChange={(event) => narrowMessages({ search: event.target.value })}
              />
            </label>
          </div>
          <p className="bp-controls__hint">{LINK_HINT}</p>

          {hasRange ? (
            <SectionState
              isLoading={messages.isPending}
              error={messages.error}
              onRetry={() => void messages.refetch()}
              isEmpty={(messages.data?.items.length ?? 0) === 0}
              emptyMessage={
                // Four different facts, not one. Nothing was ever imported; an
                // import that never discussed the project in this range; a
                // sender filter that excluded everything; or a wider filter that
                // did. The last two are the reader's own doing, and saying "no
                // project data" would send them looking for a problem that is
                // one control away.
                messages.data && !messages.data.projection_available
                  ? "לא יובא קובץ WhatsApp, ולכן אין הודעות להציג."
                  : sender && messageSearch.trim() === ""
                    ? `לא נמצאו הודעות על הפרויקט הגדול מאת ${sender} בטווח שנבחר`
                    : messagesFiltered
                      ? NO_MESSAGES_FILTERED
                      : NO_MESSAGES_IN_RANGE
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
          ) : (
            <NoRange />
          )}
        </section>

        <section className="panel bp-section" aria-labelledby="bp-activities-title">
          <header className="panel__header bp-section__header">
            <h2 id="bp-activities-title" className="panel__title">
              {ACTIVITIES_SECTION_TITLE}
            </h2>
            <ClearFilters visible={activitiesFiltered} onClear={clearActivityFilters} />
          </header>

          <div
            className="bp-controls bp-controls--activities"
            role="group"
            aria-label="סינון פעילויות"
          >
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
          {hasRange && undated > 0 ? (
            <p className="bp-controls__note" role="status">
              {undated === 1
                ? "פעילות אחת ללא תאריך התחלה מתוכנן אינה נכללת בטווח הזמן."
                : `${undated} פעילויות ללא תאריך התחלה מתוכנן אינן נכללות בטווח הזמן.`}
            </p>
          ) : null}

          {hasRange ? (
            <SectionState
              isLoading={activities.isPending}
              error={activities.error}
              onRetry={() => void activities.refetch()}
              isEmpty={shown === 0}
              emptyMessage={activitiesFiltered ? NO_ACTIVITIES_FILTERED : NO_ACTIVITIES_IN_RANGE}
            >
              <>
                <ActivityList
                  activities={activities.data?.items ?? []}
                  serviceNowBaseUrl={serviceNowBaseUrl}
                  timeZone={timeZone}
                  sort={filters.sort}
                  onSort={sortBy}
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
          ) : (
            <NoRange />
          )}
        </section>
      </div>

      {/* The activity the address names (`?activity=<sys_id>`): the same record dialog as the
          coordination page's, without the meeting's approval. A row of the list opens it. */}
      <OpenRecordDialog kinds={["activity"]} />
    </main>
  );
}
