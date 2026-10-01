import {
  useIncidentLifecycle,
  useIncidentsByPriority,
  useIncidentsByTeam,
  useIncidentSummary,
  useIncidentTrend,
  useLongestResolvedIncidents,
  useOldestOpenIncidents,
  useOpenIncidents,
} from "@/api/incidents";
import { useUiConfig } from "@/api/uiConfig";
import { PopulationNote } from "@/features/analytics/Panel";
import { BarsIcon, ClockIcon, LayersIcon, ListIcon, TrendIcon } from "@/features/changes/icons";
import {
  formatDateTime,
  formatDayMonthTime,
  formatDuration as formatCompactDuration,
} from "@/features/changes/formatting";
import {
  IncidentPriorityChart,
  IncidentStateChart,
  IncidentTeamChart,
  IncidentTrendChart,
} from "@/features/incidents/charts";
import {
  formatCapturedAt,
  formatCoverage,
  formatResolutionAverage,
} from "@/features/incidents/formatting";
import {
  LifecycleStrip,
  type LifecycleStage,
  type StageTone,
} from "@/features/statistics/LifecycleStrip";
import {
  ChartPanel,
  Description,
  RecordNumber,
  TopPanel,
  TopSection,
} from "@/features/statistics/panels";
import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import { StatsTeamFilter } from "@/features/statistics/StatsTeamFilter";
import {
  STATISTICS_SOURCE_LABELS,
  buildStatisticsRecordUrl,
  buildStatisticsTableUrl,
} from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import type { StateBucket } from "@/types/incidents";
import { incidentTeamLabel } from "@/types/incidents";

/**
 * The Incident / Ticket dashboard.
 *
 * Every number here is computed by PostgreSQL. Nothing on this page counts or
 * averages anything — the browser receives aggregates, and the lists it receives
 * are bounded and exist so a chart has a path back to the tickets behind it.
 *
 * It is built in the Change dashboard's format - a shallow title and filter row,
 * a full-width lifecycle card, the analytics cards, and the Top tables - and it
 * narrows to one team the way that dashboard does.
 *
 * The page is split in two, and the split is the most important thing on it.
 *
 * The **range section** answers questions about a chosen period, on two
 * different axes: arrival on `opened_at`, completion on the resolution
 * timestamp each row currently carries. Each card states which it used.
 *
 * The **snapshot section** answers "what is true now". It is not filtered by
 * the time range at all — the endpoints behind it accept no time parameters —
 * because CloudVision stores no incident state history and the backlog at a past
 * instant simply cannot be reconstructed. The section says so in words rather
 * than leaving the reader to infer it, and every card in it wears a "מצב נוכחי"
 * chip. A **team** narrows both sections: it changes who is counted, never when.
 */

/** Said wherever a resolution figure appears, so it is not read as throughput. */
const RESOLUTION_NOTE =
  "ממוצע משך הטיפול של פניות שמועד הטיפול הרשום בהן כעת נמצא בטווח. " +
  "מחושב ממועד הפתיחה ועד מועד הטיפול.";

/** Said on the priority panel, so no number is read as a severity judgement. */
const PRIORITY_NOTE =
  "העדיפות מוצגת כמספר המקורי מ-ServiceNow. אין ל-CloudVision מיפוי שמות לעדיפויות.";

/**
 * The stages of an incident's life, in the order the strip draws them.
 *
 * The product owner's lifecycle for this table: a ticket is new, is worked, may
 * wait, is resolved, and is closed. Cancelled is an exit from the path rather
 * than a stage on it - the Change strip makes the same call - so it is named
 * under the strip instead, along with any state the instance adds later, and the
 * strip plus that line always add up to the arrivals.
 */
const STAGES: readonly { state: number; label: string; tone: StageTone; terminal?: boolean }[] = [
  { state: 1, label: "חדש", tone: "open" },
  { state: 2, label: "בטיפול", tone: "progress" },
  { state: 3, label: "בהמתנה", tone: "approve" },
  { state: 6, label: "נפתר", tone: "execute" },
  { state: 7, label: "סגור", tone: "done", terminal: true },
];

export function IncidentsPage() {
  const { range, error: rangeError } = useTimeRange();
  const { team, setTeam } = useTeamParam();
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const allIncidents = buildStatisticsTableUrl(baseUrl, "tickets");

  const summary = useIncidentSummary(range, team);
  const lifecycle = useIncidentLifecycle(range, team);
  const byTeam = useIncidentsByTeam(range, team);
  const byPriority = useIncidentsByPriority(range, team);
  const trend = useIncidentTrend(range, team);
  const longestResolved = useLongestResolvedIncidents(range, team);
  // Snapshot queries take no range and are always enabled: they do not depend
  // on the filter, and changing it must not disturb them. A team is the one
  // thing they take.
  const open = useOpenIncidents(team);
  const oldest = useOldestOpenIncidents(10, team);

  // Every collection is defaulted rather than trusted. The API layer rejects a
  // malformed response before it is cached, so anything reaching here is either
  // well-formed or absent - and absent must render as an empty panel, not as an
  // exception that unmounts the dashboard and the shell with it.
  const teams = byTeam.data?.teams ?? [];
  const priorities = byPriority.data?.priorities ?? [];
  const timezone = range?.timezone ?? "";

  // Snapshot emptiness is not simply "no rows". Both snapshot panels carry
  // data-quality counts that matter most when the main collection is empty -
  // incidents that exist but could not be classified or ranked - and the card
  // renders its empty message *instead of* its children, which would hide
  // exactly those counts.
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
      {/* Always the header, even for a range that does not resolve: the filter
          lives in it, and a page that dropped it would leave the one control
          that can fix the range out of reach. The selector says what is wrong. */}
      <StatisticsHeader
        titleId="incidents-title"
        title="טיקטים"
        lead="פניות לקוחות שנפתחו מול צוותי הענן"
        sourceUrl={allIncidents}
        sourceLabel={STATISTICS_SOURCE_LABELS.tickets}
        team={
          <StatsTeamFilter source="incidents" id="incidents-team" value={team} onChange={setTeam} />
        }
      />

      {rangeError ? null : (
        <>
          <section className="stats-section" aria-labelledby="incidents-range-heading">
            <h2 id="incidents-range-heading" className="dashboard__section-title">
              מדדים לתקופה שנבחרה
            </h2>

            <LifecycleStrip
              label="מצב הפניות שנפתחו"
              stages={stagesFrom(lifecycle.data?.states ?? [])}
              isError={lifecycle.isError}
              isLoading={lifecycle.isPending}
              errorMessage="לא הצלחתי לטעון את מצב הפניות."
              onRetry={() => void lifecycle.refetch()}
            >
              {lifecycle.data ? <LifecycleNote states={lifecycle.data.states} /> : null}
              <SummarySection summary={summary} />
            </LifecycleStrip>

            <div className="stats-analytics">
              <ChartPanel
                title="פניות שנפתחו, לפי צוות"
                subtitle="לפי מועד פתיחת הפנייה"
                icon={<BarsIcon className="panel__mark" />}
                scope="range"
                isLoading={byTeam.isPending}
                isError={byTeam.isError}
                onRetry={() => void byTeam.refetch()}
                isEmpty={teams.length === 0}
              >
                <IncidentTeamChart teams={teams} caption="פניות שנפתחו, לפי צוות" />
              </ChartPanel>

              <ChartPanel
                title="פניות שנפתחו, לפי עדיפות"
                subtitle="לפי מועד פתיחת הפנייה"
                note={PRIORITY_NOTE}
                icon={<LayersIcon className="panel__mark" />}
                scope="range"
                isLoading={byPriority.isPending}
                isError={byPriority.isError}
                onRetry={() => void byPriority.refetch()}
                isEmpty={priorities.length === 0}
              >
                <IncidentPriorityChart priorities={priorities} caption="פניות שנפתחו, לפי עדיפות" />
              </ChartPanel>
            </div>

            <ChartPanel
              title="פניות שנפתחו מול פניות שטופלו"
              subtitle="שתי סדרות, כל אחת לפי הציר שלה"
              icon={<TrendIcon className="panel__mark" />}
              scope="range"
              isLoading={trend.isPending}
              isError={trend.isError}
              onRetry={() => void trend.refetch()}
              isEmpty={trendIsEmpty}
              emptyMessage="לא נפתחו ולא טופלו פניות בטווח שנבחר."
              footer={
                <TopPanel title="הפניות שטיפולן ארך הכי הרבה" scope="range">
                  <ResolvedTable query={longestResolved} baseUrl={baseUrl} timezone={timezone} />
                </TopPanel>
              }
            >
              <IncidentTrendChart
                points={trend.data?.points ?? []}
                series={trend.data?.series ?? []}
                timezone={timezone}
                caption="פניות שנפתחו מול פניות שטופלו"
              />
            </ChartPanel>
          </section>

          <section className="stats-section" aria-labelledby="incidents-snapshot-heading">
            <h2 id="incidents-snapshot-heading" className="dashboard__section-title">
              מצב נוכחי
            </h2>
            <p className="dashboard__section-note">
              נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר.
            </p>

            <div className="stats-analytics">
              <ChartPanel
                title="פניות פתוחות, לפי מצב"
                icon={<ClockIcon className="panel__mark" />}
                scope="now"
                isLoading={open.isPending}
                isError={open.isError}
                onRetry={() => void open.refetch()}
                // Empty only when there is genuinely nothing to say. A response
                // with no open buckets but a nonzero unknown count is not an
                // empty answer: the card's own children carry that count, and
                // the card renders the empty message *instead of* its children.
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
              </ChartPanel>

              <ChartPanel
                title="הפניות הפתוחות הוותיקות ביותר"
                icon={<ListIcon className="panel__mark" />}
                scope="now"
                isLoading={oldest.isPending}
                isError={oldest.isError}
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
                ) : (
                  <div className="table-scroll">
                    <table className="top-table top-table--aged">
                      <caption className="visually-hidden">הפניות הפתוחות הוותיקות ביותר</caption>
                      <thead>
                        <tr>
                          <th scope="col">מספר</th>
                          <th scope="col">תיאור</th>
                          <th scope="col">צוות</th>
                          <th scope="col">נפתחה</th>
                          <th scope="col">גיל</th>
                        </tr>
                      </thead>
                      <tbody>
                        {oldestIncidents.map((incident) => (
                          <tr key={incident.sys_id}>
                            <td>
                              <RecordNumber
                                number={incident.number ?? incident.sys_id}
                                href={buildStatisticsRecordUrl(baseUrl, "tickets", incident.sys_id)}
                              />
                            </td>
                            <td>
                              <Description text={incident.short_description} />
                            </td>
                            <td>{incidentTeamLabel(incident)}</td>
                            <td>
                              <Stamp iso={incident.opened_at} timezone={timezone} />
                            </td>
                            {/* Formatted from the seconds the database computed.
                                The browser clock is not an authority on when it
                                was read. */}
                            <td className="top-table__flag">
                              <span className="top-table__flag-chip">
                                {formatCompactDuration(incident.age_seconds)}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                {oldest.data ? <ExclusionNote data={oldest.data} timezone={timezone} /> : null}
              </ChartPanel>
            </div>
          </section>
        </>
      )}
    </main>
  );
}

/** A date and time with the year in its title, isolated from the cell's direction. */
function Stamp({ iso, timezone }: { iso: string | null; timezone: string }) {
  return <bdi title={formatDateTime(iso, timezone)}>{formatDayMonthTime(iso, timezone)}</bdi>;
}

/** The strip's stages, with a count for every one - a stage nobody is in is a real zero. */
function stagesFrom(states: StateBucket[]): LifecycleStage[] {
  const counts = new Map(states.map((bucket) => [bucket.state, bucket.count]));
  return STAGES.map((stage) => ({
    key: String(stage.state),
    label: stage.label,
    count: counts.get(stage.state) ?? 0,
    tone: stage.tone,
    terminal: stage.terminal,
  }));
}

/**
 * What the strip says it is, and what it leaves out.
 *
 * The strip counts the period's arrivals by the state each ended up in, and a
 * ticket in a state off the path - cancelled, or one the instance adds later - is
 * still an arrival. Naming those here is what keeps the strip's counts and the
 * "פניות שנפתחו" figure beside it reconcilable by a reader with a calculator.
 */
function LifecycleNote({ states }: { states: StateBucket[] }) {
  const onPath = new Set(STAGES.map((stage) => stage.state));
  const others = states.filter((bucket) => bucket.state === null || !onPath.has(bucket.state));
  return (
    <p className="lifecycle__caption">
      הפניות שנפתחו בטווח, לפי המצב שבו הן נמצאות כעת.
      {others.length > 0
        ? ` מחוץ למסלול: ${others.map((bucket) => `${bucket.label} ${bucket.count}`).join(" · ")}.`
        : ""}
    </p>
  );
}

/**
 * The longest-handled tickets, answering for their own request.
 *
 * On the resolution axis - a different population from the arrival cards above
 * it - and ranked on `resolved_at - opened_at` and nothing else. A row with no
 * usable duration is excluded and counted rather than measured against a
 * substitute, and the count is said under the table.
 */
function ResolvedTable({
  query,
  baseUrl,
  timezone,
}: {
  query: ReturnType<typeof useLongestResolvedIncidents>;
  baseUrl: string | null;
  timezone: string;
}) {
  const incidents = query.data?.incidents ?? [];
  return (
    <>
      <TopSection
        variant="resolved"
        isPending={query.isPending}
        isError={query.isError}
        onRetry={() => void query.refetch()}
        errorMessage="לא הצלחתי לטעון את רשימת הפניות."
        emptyMessage="אין פניות שטופלו בטווח שנבחר."
        rows={incidents}
        columns={[
          {
            header: "מספר",
            cell: (row) => (
              <RecordNumber
                number={row.number ?? row.sys_id}
                href={buildStatisticsRecordUrl(baseUrl, "tickets", row.sys_id)}
              />
            ),
          },
          { header: "תיאור", cell: (row) => <Description text={row.short_description} /> },
          { header: "צוות", cell: (row) => incidentTeamLabel(row) },
          { header: "נפתחה", cell: (row) => <Stamp iso={row.opened_at} timezone={timezone} /> },
          { header: "טופלה", cell: (row) => <Stamp iso={row.resolved_at} timezone={timezone} /> },
          {
            header: "משך טיפול",
            cell: (row) => formatCompactDuration(row.resolution_seconds),
            flag: true,
          },
        ]}
      />
      {query.data && query.data.excluded_count > 0 ? (
        <PopulationNote>
          {`${query.data.excluded_count} פניות שטופלו בטווח ללא משך טיפול תקין אינן מדורגות.`}
        </PopulationNote>
      ) : null}
    </>
  );
}

/**
 * The three key figures.
 *
 * Grouped so they can have the same states as every panel beside them. A failed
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
