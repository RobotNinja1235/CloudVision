import {
  useIncidentsByPriority,
  useIncidentsByTeam,
  useIncidentSummary,
  useIncidentTrend,
  useOldestOpenIncidents,
  useOpenIncidents,
} from "@/api/incidents";
import { Panel, PopulationNote } from "@/features/analytics/Panel";
import {
  IncidentPriorityChart,
  IncidentStateChart,
  IncidentTeamChart,
  IncidentTrendChart,
} from "@/features/incidents/charts";
import {
  formatAge,
  formatCapturedAt,
  formatCoverage,
  formatResolutionAverage,
} from "@/features/incidents/formatting";
import { useUiConfig } from "@/api/uiConfig";
import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import {
  STATISTICS_SOURCE_LABELS,
  buildStatisticsTableUrl,
} from "@/features/statistics/serviceNowTables";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import { incidentTeamLabel } from "@/types/incidents";

/**
 * The Incident / Ticket dashboard.
 *
 * Every number here is computed by PostgreSQL. Nothing on this page counts or
 * averages anything — the browser receives aggregates, and the one list it
 * receives is bounded and exists so a chart has a path back to the tickets
 * behind it.
 *
 * The page is split in two, and the split is the most important thing on it.
 *
 * The **range section** answers questions about a chosen period, on two
 * different axes: arrival on `opened_at`, completion on the resolution
 * timestamp each row currently carries. Each panel states which it used.
 *
 * The **snapshot section** answers "what is true now". It is not filtered by
 * the time range at all — the endpoints behind it accept no time parameters —
 * because CloudVision stores no incident state history and the backlog at a
 * past instant simply cannot be reconstructed. The section says so in words
 * rather than leaving the reader to infer it.
 */

/** Said wherever a resolution figure appears, so it is not read as throughput. */
const RESOLUTION_NOTE =
  "ממוצע משך הטיפול של פניות שמועד הטיפול הרשום בהן כעת נמצא בטווח. " +
  "מחושב ממועד הפתיחה ועד מועד הטיפול.";

/** Said on the priority panel, so no number is read as a severity judgement. */
const PRIORITY_NOTE =
  "העדיפות מוצגת כמספר המקורי מ-ServiceNow. אין ל-CloudVision מיפוי שמות לעדיפויות.";

export function IncidentsPage() {
  const { range, error: rangeError } = useTimeRange();
  const { data: config } = useUiConfig();
  const allIncidents = buildStatisticsTableUrl(config?.servicenow_base_url ?? null, "tickets");

  const summary = useIncidentSummary(range);
  const byTeam = useIncidentsByTeam(range);
  const byPriority = useIncidentsByPriority(range);
  const trend = useIncidentTrend(range);
  // Snapshot queries take no range and are always enabled: they do not depend
  // on the filter, and changing it must not disturb them.
  const open = useOpenIncidents();
  const oldest = useOldestOpenIncidents();

  if (rangeError) {
    return (
      <main className="page all-dashboards-and-big-project" aria-labelledby="incidents-title">
        <h1 id="incidents-title" className="page-frame__title">
          טיקטים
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
  const priorities = byPriority.data?.priorities ?? [];
  const timezone = range?.timezone ?? "";

  // Snapshot emptiness is not simply "no rows". Both snapshot panels carry
  // data-quality counts that matter most when the main collection is empty -
  // incidents that exist but could not be classified or ranked - and the shared
  // `Panel` renders its empty message *instead of* its children, which would
  // hide exactly those counts.
  const openStates = open.data?.states ?? [];
  const oldestIncidents = oldest.data?.incidents ?? [];
  const oldestExcluded =
    (oldest.data?.missing_opened_at_count ?? 0) +
    (oldest.data?.invalid_future_opened_at_count ?? 0);

  // A trend with no activity on either axis is empty. One-sided is not: the
  // other series is a real zero, and hiding the chart would lose that.
  const trendIsEmpty =
    (trend.data?.series ?? []).every((series) => series.total === 0) &&
    (trend.data?.points?.length ?? 0) > 0;

  return (
    <main className="page all-dashboards-and-big-project" aria-labelledby="incidents-title">
      <StatisticsHeader
        titleId="incidents-title"
        title="טיקטים"
        lead="פניות לקוחות שנפתחו מול צוותי הענן"
        sourceUrl={allIncidents}
        sourceLabel={STATISTICS_SOURCE_LABELS.tickets}
      />

      <section aria-labelledby="incidents-range-heading">
        <h2 id="incidents-range-heading" className="dashboard__section-title">
          מדדים לתקופה שנבחרה
        </h2>

        <SummarySection summary={summary} />

        <Panel
          title="פניות שנפתחו, לפי צוות"
          isLoading={byTeam.isPending}
          error={byTeam.error}
          onRetry={() => void byTeam.refetch()}
          isEmpty={teams.length === 0}
        >
          <p className="panel__axis">לפי מועד פתיחת הפנייה</p>
          <IncidentTeamChart teams={teams} caption="פניות שנפתחו, לפי צוות" />
        </Panel>

        <Panel
          title="פניות שנפתחו, לפי עדיפות"
          note={PRIORITY_NOTE}
          isLoading={byPriority.isPending}
          error={byPriority.error}
          onRetry={() => void byPriority.refetch()}
          isEmpty={priorities.length === 0}
        >
          <p className="panel__axis">לפי מועד פתיחת הפנייה</p>
          <IncidentPriorityChart priorities={priorities} caption="פניות שנפתחו, לפי עדיפות" />
        </Panel>

        <Panel
          title="פניות שנפתחו מול פניות שטופלו"
          isLoading={trend.isPending}
          error={trend.error}
          onRetry={() => void trend.refetch()}
          isEmpty={trendIsEmpty}
          emptyMessage="לא נפתחו ולא טופלו פניות בטווח שנבחר."
        >
          <p className="panel__axis">שתי סדרות, כל אחת לפי הציר שלה</p>
          <IncidentTrendChart
            points={trend.data?.points ?? []}
            series={trend.data?.series ?? []}
            timezone={timezone}
            caption="פניות שנפתחו מול פניות שטופלו"
          />
        </Panel>
      </section>

      <section aria-labelledby="incidents-snapshot-heading">
        <h2 id="incidents-snapshot-heading" className="dashboard__section-title">
          מצב נוכחי
        </h2>
        <p className="dashboard__section-note">נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר.</p>

        <Panel
          title="פניות פתוחות, לפי מצב"
          isLoading={open.isPending}
          error={open.error}
          onRetry={() => void open.refetch()}
          // Empty only when there is genuinely nothing to say. A response with
          // no open buckets but a nonzero unknown count is not an empty answer:
          // the panel's own children carry that count, and `Panel` renders the
          // empty message *instead of* its children.
          isEmpty={openStates.length === 0 && (open.data?.unknown_active_count ?? 0) === 0}
          emptyMessage="אין פניות פתוחות."
        >
          {openStates.length > 0 ? (
            <IncidentStateChart states={openStates} caption="פניות פתוחות, לפי מצב" />
          ) : (
            <p className="panel__state">אין פניות פתוחות במצב ידוע.</p>
          )}
          {open.data ? (
            <PopulationNote>
              {`נכון ל-${formatCapturedAt(open.data.captured_at, timezone)}. `}
              {open.data.unknown_active_count > 0
                ? `${open.data.unknown_active_count} פניות ללא סטטוס פתיחה ידוע אינן נספרות.`
                : ""}
            </PopulationNote>
          ) : null}
        </Panel>

        <Panel
          title="הפניות הפתוחות הוותיקות ביותר"
          isLoading={oldest.isPending}
          error={oldest.error}
          onRetry={() => void oldest.refetch()}
          // Only genuinely empty when nothing was excluded either. Open
          // incidents may exist and simply be unrankable - no opening
          // timestamp, or one in the future - and saying "there are none"
          // would be false in exactly the case a reader most needs told.
          isEmpty={oldestIncidents.length === 0 && oldestExcluded === 0}
          emptyMessage="אין פניות פתוחות."
        >
          {oldestIncidents.length === 0 ? (
            <p className="panel__state">אין פניות פתוחות שניתן לדרג לפי מועד פתיחה.</p>
          ) : null}
          <table className="dashboard__table">
            <caption className="data-table__caption">הפניות הפתוחות הוותיקות ביותר</caption>
            <thead>
              <tr>
                <th scope="col">מספר</th>
                <th scope="col">תיאור</th>
                <th scope="col">צוות</th>
                <th scope="col">גיל</th>
              </tr>
            </thead>
            <tbody>
              {(oldest.data?.incidents ?? []).map((incident) => (
                <tr key={incident.sys_id}>
                  <th scope="row" className="technical" dir="ltr">
                    {incident.number ?? incident.sys_id}
                  </th>
                  <td>{incident.short_description ?? ""}</td>
                  <td>{incidentTeamLabel(incident)}</td>
                  {/* Formatted from the seconds the database computed. The
                      browser clock is not an authority on when it was read. */}
                  <td>{formatAge(incident.age_seconds)}</td>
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
 * The three headline cards.
 *
 * Grouped so they can have the same states as every panel below them. A failed
 * request must not render as em dashes and "אין נתונים" — that is what a
 * successful request over a quiet period looks like, and the two are opposite
 * facts.
 */
function SummarySection({ summary }: { summary: ReturnType<typeof useIncidentSummary> }) {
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
      <SummaryCard
        title="פניות שנפתחו"
        value={data ? String(data.opened.count) : "—"}
        caption="לפי מועד פתיחת הפנייה"
        loading={summary.isPending}
      />
      <SummaryCard
        title="פניות שטופלו"
        value={data ? String(data.resolved.count) : "—"}
        caption="לפי מועד הטיפול הרשום כעת"
        loading={summary.isPending}
      />
      <SummaryCard
        title="משך טיפול ממוצע"
        value={formatResolutionAverage(data?.resolution_duration)}
        caption={formatCoverage(data?.resolution_duration)}
        loading={summary.isPending}
        note={RESOLUTION_NOTE}
      />
    </section>
  );
}

function SummaryCard({
  title,
  value,
  caption,
  loading,
  note,
}: {
  title: string;
  value: string;
  caption: string;
  loading: boolean;
  note?: string;
}) {
  return (
    <article className="metric-card">
      <h3 className="metric-card__title">{title}</h3>
      {/* An ellipsis while loading, not a zero: a zero would be a claim. */}
      <p className="metric-card__value">{loading ? "…" : value}</p>
      <p className="metric-card__caption">{loading ? "" : caption}</p>
      {note && !loading ? <p className="metric-card__note">{note}</p> : null}
    </article>
  );
}

/**
 * Records the snapshot left out, and why.
 *
 * A future opening timestamp is invalid source data. It is excluded and counted
 * rather than clamped to zero age, because clamping would present a data fault
 * as a brand-new ticket.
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
    parts.push(`${data.missing_opened_at_count} פניות ללא מועד פתיחה אינן מדורגות.`);
  }
  if (data.invalid_future_opened_at_count > 0) {
    parts.push(`${data.invalid_future_opened_at_count} פניות עם מועד פתיחה עתידי אינן מדורגות.`);
  }
  return <PopulationNote>{parts.join(" ")}</PopulationNote>;
}
