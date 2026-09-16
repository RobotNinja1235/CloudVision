import {
  useOldestOpenRequests,
  useOpenRequests,
  useRequestsByPriority,
  useRequestsByTeam,
  useRequestsByUrgency,
  useRequestSummary,
  useRequestTrend,
} from "@/api/requests";
import { Panel, PopulationNote } from "@/features/analytics/Panel";
import {
  RequestPriorityChart,
  RequestStateChart,
  RequestTeamChart,
  RequestTrendChart,
  RequestUrgencyChart,
} from "@/features/requests/charts";
import { formatAge, formatCapturedAt, requestTeamLabel } from "@/features/requests/formatting";
import { useUiConfig } from "@/api/uiConfig";
import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import {
  STATISTICS_SOURCE_LABELS,
  buildStatisticsTableUrl,
} from "@/features/statistics/serviceNowTables";
import { useTimeRange } from "@/features/time-range/timeRangeState";

/**
 * The Request dashboard.
 *
 * Every number here is computed by PostgreSQL. Nothing on this page counts or
 * averages anything — the browser receives aggregates, and the one list it
 * receives is bounded and exists so a chart has a path back to the requests
 * behind it.
 *
 * The page is split in two, and the split is the most important thing on it.
 *
 * The **range section** answers questions about a chosen period, on the one
 * business axis this source offers: when a request was opened. It is not
 * filtered by whether a request is open *now* — a request that has since closed
 * did still open in the period, and mixing the two would silently under-report.
 *
 * The **snapshot section** answers "what is true now". It is not filtered by
 * the time range at all — the endpoints behind it accept no time parameters —
 * because CloudVision stores no request state history and the backlog at a past
 * instant simply cannot be reconstructed. The section says so in words rather
 * than leaving the reader to infer it.
 *
 * There is deliberately no completion or duration figure anywhere on this page.
 * `sc_req_item` carries no closure timestamp, so there is nothing truthful to
 * show, and an approximation would be worse than an absence.
 */

/** Said on the urgency panel, so no number is read as a judgement. */
const URGENCY_NOTE =
  "הדחיפות מוצגת כמספר המקורי מ-ServiceNow. הלוח מדווח כיצד הבקשות סומנו, " +
  "ואינו קובע אם סימון כלשהו היה נכון.";

/** Said on the priority panel, for the same reason. */
const PRIORITY_NOTE =
  "העדיפות מוצגת כמספר המקורי מ-ServiceNow. אין ל-CloudVision מיפוי שמות לעדיפויות.";

/** Said on the state panel: this table has no verified state names at all. */
const STATE_NOTE =
  "המצב מוצג כמספר המקורי מ-ServiceNow. אין ל-CloudVision מיפוי שמות מאומת למצבי בקשה.";

export function RequestsPage() {
  const { range, error: rangeError } = useTimeRange();
  const { data: config } = useUiConfig();
  const allRequests = buildStatisticsTableUrl(config?.servicenow_base_url ?? null, "requests");

  const summary = useRequestSummary(range);
  const byTeam = useRequestsByTeam(range);
  const byUrgency = useRequestsByUrgency(range);
  const byPriority = useRequestsByPriority(range);
  const trend = useRequestTrend(range);
  // Snapshot queries take no range and are always enabled: they do not depend
  // on the filter, and changing it must not disturb them.
  const open = useOpenRequests();
  const oldest = useOldestOpenRequests();

  if (rangeError) {
    return (
      <main className="page all-dashboards-and-big-project" aria-labelledby="requests-title">
        <h1 id="requests-title" className="page-frame__title">
          בקשות
        </h1>
        <p className="panel__state panel__state--error" role="alert">
          {rangeError}
        </p>
      </main>
    );
  }

  // Every collection is defaulted rather than trusted. The API layer rejects a
  // malformed response before it is cached, so anything reaching here is either
  // well-formed or absent - and absent must render as an empty panel, not as an
  // exception that unmounts the dashboard and the shell with it.
  const teams = byTeam.data?.teams ?? [];
  const urgencies = byUrgency.data?.urgencies ?? [];
  const priorities = byPriority.data?.priorities ?? [];
  const timezone = range?.timezone ?? "";

  // Snapshot emptiness is not simply "no rows". Both snapshot panels carry
  // data-quality counts that matter most when the main collection is empty -
  // requests that exist but could not be classified or ranked - and the shared
  // `Panel` renders its empty message *instead of* its children, which would
  // hide exactly those counts.
  const openStates = open.data?.states ?? [];
  const oldestRequests = oldest.data?.requests ?? [];
  const oldestExcluded =
    (oldest.data?.missing_opened_at_count ?? 0) +
    (oldest.data?.invalid_future_opened_at_count ?? 0);

  // One series, so emptiness is simply "nothing opened" - but only once points
  // exist to say so about. The total is the validated sum of those points.
  const trendIsEmpty =
    (trend.data?.series ?? []).every((series) => series.total === 0) &&
    (trend.data?.points?.length ?? 0) > 0;
  const trendLabel = trend.data?.series[0]?.label ?? "נפתחו";

  return (
    <main className="page all-dashboards-and-big-project" aria-labelledby="requests-title">
      <StatisticsHeader
        titleId="requests-title"
        title="בקשות"
        lead="בקשות שירות שהוגשו לצוותי הענן"
        sourceUrl={allRequests}
        sourceLabel={STATISTICS_SOURCE_LABELS.requests}
      />

      <section aria-labelledby="requests-range-heading">
        <h2 id="requests-range-heading" className="dashboard__section-title">
          בטווח הזמן שנבחר
        </h2>
        <p className="dashboard__section-note">לפי מועד פתיחת הבקשה</p>

        <SummarySection summary={summary} />

        <Panel
          title="בקשות שנפתחו, לפי צוות"
          isLoading={byTeam.isPending}
          error={byTeam.error}
          onRetry={() => void byTeam.refetch()}
          isEmpty={teams.length === 0}
        >
          <p className="panel__axis">לפי מועד פתיחת הבקשה</p>
          <RequestTeamChart teams={teams} caption="בקשות שנפתחו, לפי צוות" />
        </Panel>

        <Panel
          title="בקשות שנפתחו, לפי דחיפות"
          isLoading={byUrgency.isPending}
          error={byUrgency.error}
          onRetry={() => void byUrgency.refetch()}
          isEmpty={urgencies.length === 0}
        >
          <p className="panel__axis">לפי מועד פתיחת הבקשה</p>
          <PopulationNote>{URGENCY_NOTE}</PopulationNote>
          <RequestUrgencyChart urgencies={urgencies} caption="בקשות שנפתחו, לפי דחיפות" />
        </Panel>

        <Panel
          title="בקשות שנפתחו, לפי עדיפות"
          isLoading={byPriority.isPending}
          error={byPriority.error}
          onRetry={() => void byPriority.refetch()}
          isEmpty={priorities.length === 0}
        >
          <p className="panel__axis">לפי מועד פתיחת הבקשה</p>
          <PopulationNote>{PRIORITY_NOTE}</PopulationNote>
          <RequestPriorityChart priorities={priorities} caption="בקשות שנפתחו, לפי עדיפות" />
        </Panel>

        <Panel
          title="מגמת פתיחת בקשות"
          isLoading={trend.isPending}
          error={trend.error}
          onRetry={() => void trend.refetch()}
          isEmpty={trendIsEmpty}
          emptyMessage="לא נפתחו בקשות בטווח שנבחר."
        >
          <p className="panel__axis">לפי מועד פתיחת הבקשה</p>
          <RequestTrendChart
            points={trend.data?.points ?? []}
            seriesLabel={trendLabel}
            timezone={timezone}
            caption="מגמת פתיחת בקשות"
          />
        </Panel>
      </section>

      <section aria-labelledby="requests-snapshot-heading">
        <h2 id="requests-snapshot-heading" className="dashboard__section-title">
          מצב נוכחי
        </h2>
        <p className="dashboard__section-note">נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר.</p>

        <Panel
          title="בקשות פתוחות, לפי מצב"
          isLoading={open.isPending}
          error={open.error}
          onRetry={() => void open.refetch()}
          // Empty only when there is genuinely nothing to say. A response with
          // no state buckets but a nonzero unknown count is not an empty answer:
          // the panel's own children carry that count, and `Panel` renders the
          // empty message instead of its children.
          isEmpty={openStates.length === 0 && (open.data?.unknown_active_count ?? 0) === 0}
          emptyMessage="אין בקשות פתוחות."
        >
          {openStates.length === 0 ? (
            <p className="panel__state">אין בקשות פתוחות במצב ידוע.</p>
          ) : (
            <>
              <PopulationNote>{STATE_NOTE}</PopulationNote>
              <RequestStateChart states={openStates} caption="בקשות פתוחות, לפי מצב" />
            </>
          )}
          {open.data ? (
            <PopulationNote>
              {`נכון ל-${formatCapturedAt(open.data.captured_at, timezone)}.`}
              {open.data.unknown_active_count > 0
                ? ` ${open.data.unknown_active_count} בקשות ללא סטטוס פתיחה ידוע אינן נספרות.`
                : ""}
            </PopulationNote>
          ) : null}
        </Panel>

        <Panel
          title="הבקשות הפתוחות הוותיקות ביותר"
          isLoading={oldest.isPending}
          error={oldest.error}
          onRetry={() => void oldest.refetch()}
          // Only genuinely empty when nothing was excluded either. Open requests
          // may exist and simply be unrankable - no opening timestamp, or one in
          // the future - and saying "there are none" would be false in exactly
          // the case a reader most needs told.
          isEmpty={oldestRequests.length === 0 && oldestExcluded === 0}
          emptyMessage="אין בקשות פתוחות."
        >
          {oldestRequests.length === 0 ? (
            <p className="panel__state">אין בקשות פתוחות שניתן לדרג לפי מועד פתיחה.</p>
          ) : null}
          <table className="dashboard__table">
            <caption className="data-table__caption">הבקשות הפתוחות הוותיקות ביותר</caption>
            <thead>
              <tr>
                <th scope="col">מספר</th>
                <th scope="col">תיאור</th>
                <th scope="col">צוות</th>
                <th scope="col">גיל</th>
              </tr>
            </thead>
            <tbody>
              {oldestRequests.map((request) => (
                <tr key={request.sys_id}>
                  <th scope="row" className="technical" dir="ltr">
                    {request.number ?? request.sys_id}
                  </th>
                  <td>{request.short_description ?? ""}</td>
                  <td>{requestTeamLabel(request)}</td>
                  {/* Formatted from the seconds the database computed. The
                      browser clock is not an authority on when it was read. */}
                  <td>{formatAge(request.age_seconds)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {oldest.data ? <ExclusionNote data={oldest.data} timezone={timezone} /> : null}
        </Panel>
      </section>
    </main>
  );
}

/**
 * The headline card.
 *
 * A section rather than a bare number so it can have the same states as every
 * panel below it. A failed request must not render as an em dash — that is what
 * a successful request over a quiet period looks like, and the two are opposite
 * facts.
 */
function SummarySection({ summary }: { summary: ReturnType<typeof useRequestSummary> }) {
  if (summary.isError) {
    return (
      <section className="dashboard__cards-error" aria-label="מדדים ראשיים">
        <div className="panel__state panel__state--error" role="alert">
          <p>לא הצלחתי לטעון את המדדים הראשיים.</p>
          <button type="button" className="panel__retry" onClick={() => void summary.refetch()}>
            נסה שוב
          </button>
        </div>
      </section>
    );
  }

  const data = summary.data;
  return (
    <section className="dashboard__cards" aria-label="מדדים ראשיים">
      <article className="metric-card">
        <h3 className="metric-card__title">בקשות שנפתחו</h3>
        {/* An ellipsis while loading, not a zero: a zero would be a claim. */}
        <p className="metric-card__value">
          {summary.isPending ? "…" : data ? String(data.opened_count) : "—"}
        </p>
        <p className="metric-card__caption">{summary.isPending ? "" : "לפי מועד פתיחת הבקשה"}</p>
      </article>
    </section>
  );
}

/**
 * Records the snapshot rows left out, and why.
 *
 * A future opening timestamp is invalid source data. It is excluded and counted
 * rather than clamped to zero age, because clamping would present a data fault
 * as a brand-new request.
 */
function ExclusionNote({
  data,
  timezone,
}: {
  data: {
    captured_at: string;
    missing_opened_at_count: number;
    invalid_future_opened_at_count: number;
  };
  timezone: string;
}) {
  const parts: string[] = [`נכון ל-${formatCapturedAt(data.captured_at, timezone)}.`];
  if (data.missing_opened_at_count > 0) {
    parts.push(`${data.missing_opened_at_count} בקשות ללא מועד פתיחה אינן מדורגות.`);
  }
  if (data.invalid_future_opened_at_count > 0) {
    parts.push(`${data.invalid_future_opened_at_count} בקשות עם מועד פתיחה עתידי אינן מדורגות.`);
  }
  return <PopulationNote>{parts.join(" ")}</PopulationNote>;
}
