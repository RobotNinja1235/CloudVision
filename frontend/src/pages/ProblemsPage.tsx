import { useCallback, useEffect, useId, useRef, useState } from "react";

import {
  useLongestOpenProblems,
  useLongestResolutions,
  useProblemDetail,
  useProblemRecords,
  useProblemsByService,
  useProblemsByState,
  useProblemsByTeam,
  useProblemSummary,
  useProblemTrend,
} from "@/api/problems";
import { useUiConfig } from "@/api/uiConfig";
import { DataTable } from "@/features/analytics/DataTable";
import { PopulationNote } from "@/features/analytics/Panel";
import { formatDuration as formatCompactDuration } from "@/features/changes/formatting";
import { BarsIcon, ClockIcon, LayersIcon, ListIcon, TrendIcon } from "@/features/changes/icons";
import {
  ProblemServiceChart,
  ProblemTeamChart,
  ProblemTrendChart,
} from "@/features/problems/charts";
import {
  formatCapturedAt,
  formatCoverage,
  formatMeasurement,
  formatMoment,
  formatResolutionAverage,
  recordName,
} from "@/features/problems/formatting";
import { buildProblemRecordUrl, buildProblemTableUrl } from "@/features/problems/serviceNowLinks";
import {
  LifecycleStrip,
  type LifecycleStage,
  type StageTone,
} from "@/features/statistics/LifecycleStrip";
import { ChartPanel, Description } from "@/features/statistics/panels";
import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import { StatsTeamFilter } from "@/features/statistics/StatsTeamFilter";
import { STATISTICS_SOURCE_LABELS } from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import type { RecordSelection } from "@/api/problems";
import type { Narrowing, ProblemRecord, StateBucket } from "@/types/problems";
import {
  ANY_VALUE,
  NULL_BUCKET,
  PROBLEM_AXIS_LABEL,
  only,
  problemServiceLabel,
  problemTeamLabel,
} from "@/types/problems";

/**
 * The Problem dashboard.
 *
 * A Problem is an internal cloud fault or outage — `תקלות`. A customer's ticket
 * is an Incident and lives on its own page under `טיקטים`. Nothing here uses
 * that vocabulary, and nothing here counts one of those.
 *
 * Every number is computed by PostgreSQL. Nothing on this page counts or
 * averages anything: the browser receives aggregates, and the record lists it
 * receives are bounded and exist so a chart has a path back to the faults
 * behind it.
 *
 * It is built in the Change dashboard's format - a shallow title and filter row,
 * a full-width lifecycle card, the analytics cards - and it narrows to one team
 * the way that dashboard does. The lifecycle strip is also the way into a
 * state's records: each stage opens the faults that are in it.
 *
 * The page is split in two, and the split is the most important thing on it.
 *
 * The **range section** answers questions about a chosen period. Every card in
 * it counts the same population — problems opened in the window — so two
 * numbers beside each other can always be compared.
 *
 * The **snapshot section** answers "what is still open now". It is not filtered
 * by the time range at all: the endpoint behind it accepts no time parameters,
 * because CloudVision stores no problem state history and the backlog at a past
 * instant cannot be reconstructed. The section says so in words rather than
 * leaving the reader to infer it. A **team** narrows both sections: it changes
 * who is counted, never when.
 */

/** Said wherever a resolution figure appears, so it is not read as throughput. */
const RESOLUTION_NOTE =
  "ממוצע משך הטיפול של תקלות שנפתחו בטווח ונרשם עבורן מועד טיפול. " +
  "מחושב ממועד הפתיחה ועד מועד הטיפול בלבד.";

/** Said on the state strip, so `active` and `state` are not read as one field. */
const STATE_NOTE =
  "המצב מגיע מ-ServiceNow. חלוקת פתוח/סגור נקבעת לפי סימון הפתיחה של הרשומה, " +
  "שהוא השדה שהמקור מגדיר ככזה.";

/** Said on the team panel, so an unmapped group is not read as a missing team. */
const TEAM_NOTE =
  "הצוותים מזוהים לפי מזהה קבוצת השיוך ב-ServiceNow. קבוצה שאין לה צוות מקומי " +
  "מוצגת כלא ממופה, ולא בשם משוער.";

const STATE_PANEL = "תקלות לפי מצב";

/**
 * The stages of a fault's life, in the order the strip draws them.
 *
 * The instance's own lifecycle for this table, with the Hebrew the product owner
 * settled. Colour is the palette's and decorates; the label and the count are
 * what say where a fault is. A state off the path - one the instance adds later,
 * or no state at all - is still a state, and it is offered under the strip as its
 * own button so every record stays reachable and the parts still add up.
 */
const STAGES: readonly { state: number; label: string; tone: StageTone; terminal?: boolean }[] = [
  { state: 101, label: "חדש", tone: "open" },
  { state: 102, label: "בהערכה", tone: "approve" },
  { state: 103, label: "ניתוח שורש", tone: "progress" },
  { state: 104, label: "בתיקון", tone: "progress" },
  { state: 106, label: "נפתר", tone: "execute" },
  { state: 107, label: "סגור", tone: "done", terminal: true },
];

export function ProblemsPage() {
  const { range, error: rangeError } = useTimeRange();
  const { team, setTeam } = useTeamParam();
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const allProblems = buildProblemTableUrl(baseUrl);

  const summary = useProblemSummary(range, team);
  const trend = useProblemTrend(range, team);
  const byState = useProblemsByState(range, team);
  const byTeam = useProblemsByTeam(range, team);
  const byService = useProblemsByService(range, team);
  const slowest = useLongestResolutions(range, team);
  // The snapshot takes no range and is always enabled: it does not depend on
  // the filter, and changing the filter must not disturb it. A team is the one
  // thing it takes.
  const longestOpen = useLongestOpenProblems(10, team);

  // The drill-down selection: which chart value the reader opened, if any, and
  // the team the page was narrowed to when they opened it.
  const [drill, setDrill] = useState<DrillSelection | null>(null);
  const [openRecord, setOpenRecord] = useState<string | null>(null);
  // A list opened under one team is not the list for another: switching teams
  // closes it rather than leaving one team's records under a page that now
  // describes a different one.
  const activeDrill = drill !== null && drill.pageTeam === team ? drill : null;

  // Every collection is defaulted rather than trusted. The API layer rejects a
  // malformed response before it is cached, so anything reaching here is either
  // well-formed or absent — and absent must render as an empty panel, not as an
  // exception that unmounts the dashboard and the shell with it.
  const states = byState.data?.states ?? [];
  const teams = byTeam.data?.teams ?? [];
  const services = byService.data?.services ?? [];
  const slowestProblems = slowest.data?.problems ?? [];
  const openProblems = longestOpen.data?.problems ?? [];
  const timezone = range?.timezone ?? "";

  // A trend with no activity is empty. Points exist either way — the backend
  // emits every bucket — so emptiness is decided by the total, not the length.
  const trendIsEmpty =
    (trend.data?.opened_total ?? 0) === 0 && (trend.data?.points.length ?? 0) > 0;

  // Snapshot emptiness is not simply "no rows". The panel carries exclusion
  // counts that matter most when the list is empty — problems that are open but
  // unrankable — and the card renders its empty message *instead of* its
  // children, which would hide exactly those counts.
  const excludedFromRanking =
    (longestOpen.data?.missing_opened_at_count ?? 0) +
    (longestOpen.data?.invalid_future_opened_at_count ?? 0);

  const open = (selection: DrillSelection["filter"], label: string) =>
    setDrill({ label, filter: selection, pageTeam: team });

  return (
    <main className="page all-dashboards-and-big-project" aria-labelledby="problems-title">
      {/* Always the header, even for a range that does not resolve: the filter
          lives in it, and a page that dropped it would leave the one control
          that can fix the range out of reach. The selector says what is wrong. */}
      <StatisticsHeader
        titleId="problems-title"
        title="תקלות"
        lead="מעקב אחר נתוני תקלות פנימיות והשפעתן על שירותי הענן"
        sourceUrl={allProblems}
        sourceLabel={STATISTICS_SOURCE_LABELS.problems}
        team={
          <StatsTeamFilter source="problems" id="problems-team" value={team} onChange={setTeam} />
        }
      />

      {rangeError ? null : (
        <>
          <section className="stats-section" aria-labelledby="problems-range-heading">
            <h2 id="problems-range-heading" className="dashboard__section-title">
              מדדים לתקופה שנבחרה
            </h2>

            <LifecycleStrip
              label={STATE_PANEL}
              stages={stagesFrom(states, byState.isPending, (bucket) =>
                open(drillOn({ state: bucketNarrowing(bucket.state) }, team), bucket.label),
              )}
              isError={byState.isError}
              isLoading={byState.isPending}
              emptyMessage="לא נפתחו תקלות בטווח שנבחר."
              errorMessage="לא הצלחתי לטעון את מצב התקלות."
              onRetry={() => void byState.refetch()}
            >
              <p className="lifecycle__caption">
                {PROBLEM_AXIS_LABEL}, לפי המצב שבו הן נמצאות כעת. {STATE_NOTE}
              </p>
              <OffPathStates
                states={states}
                onSelect={(bucket) =>
                  open(drillOn({ state: bucketNarrowing(bucket.state) }, team), bucket.label)
                }
              />
              <DataTable
                caption={STATE_PANEL}
                columns={["מצב", "ערך מקור", "מספר תקלות"]}
                rows={states.map((bucket) => [
                  bucket.label,
                  bucket.display_value ?? "—",
                  bucket.count,
                ])}
              />
              <SummarySection summary={summary} />
            </LifecycleStrip>

            <div className="stats-analytics">
              <ChartPanel
                title="תקלות לפי צוות"
                subtitle={PROBLEM_AXIS_LABEL}
                note={TEAM_NOTE}
                icon={<BarsIcon className="panel__mark" />}
                scope="range"
                isLoading={byTeam.isPending}
                isError={byTeam.isError}
                onRetry={() => void byTeam.refetch()}
                isEmpty={teams.length === 0}
              >
                <ProblemTeamChart
                  teams={teams}
                  caption="תקלות לפי צוות"
                  onSelect={(bucket) =>
                    open(
                      drillOn({ team: bucketNarrowing(bucket.team_id) }, team),
                      problemTeamLabel(bucket),
                    )
                  }
                />
              </ChartPanel>

              <ChartPanel
                title="תקלות לפי שירות"
                subtitle={PROBLEM_AXIS_LABEL}
                icon={<LayersIcon className="panel__mark" />}
                scope="range"
                isLoading={byService.isPending}
                isError={byService.isError}
                onRetry={() => void byService.refetch()}
                isEmpty={services.length === 0}
              >
                <ProblemServiceChart
                  services={services}
                  caption="תקלות לפי שירות"
                  onSelect={(bucket) =>
                    open(
                      drillOn({ service: bucketNarrowing(bucket.service_id) }, team),
                      problemServiceLabel(bucket),
                    )
                  }
                />
              </ChartPanel>
            </div>

            <ChartPanel
              title="תקלות שנפתחו לאורך זמן"
              subtitle={PROBLEM_AXIS_LABEL}
              icon={<TrendIcon className="panel__mark" />}
              scope="range"
              isLoading={trend.isPending}
              isError={trend.isError}
              onRetry={() => void trend.refetch()}
              isEmpty={trendIsEmpty}
              emptyMessage="לא נפתחו תקלות בטווח שנבחר."
            >
              <ProblemTrendChart
                points={trend.data?.points ?? []}
                timezone={timezone}
                caption="תקלות שנפתחו לאורך זמן"
              />
            </ChartPanel>

            <ChartPanel
              title="התקלות שטיפולן ארך הכי הרבה"
              subtitle={PROBLEM_AXIS_LABEL}
              note={RESOLUTION_NOTE}
              icon={<ClockIcon className="panel__mark" />}
              scope="range"
              isLoading={slowest.isPending}
              isError={slowest.isError}
              onRetry={() => void slowest.refetch()}
              // Only genuinely empty when nothing was excluded either. A period
              // in which nothing has been resolved is not "no long resolutions"
              // — it is a different fact, and the note below carries it.
              isEmpty={slowestProblems.length === 0 && (slowest.data?.excluded_count ?? 0) === 0}
            >
              {slowestProblems.length === 0 ? (
                <p className="panel__state">אין תקלות בטווח שנרשם עבורן משך טיפול.</p>
              ) : (
                <ProblemTable
                  problems={slowestProblems}
                  measurement="resolution"
                  measurementHeading="משך טיפול"
                  baseUrl={baseUrl}
                  timezone={timezone}
                  onOpen={setOpenRecord}
                  caption="התקלות שטיפולן ארך הכי הרבה"
                />
              )}
              {slowest.data && slowest.data.excluded_count > 0 ? (
                <PopulationNote>
                  {`${slowest.data.excluded_count} תקלות בטווח ללא מועד טיפול תקין אינן מדורגות.`}
                </PopulationNote>
              ) : null}
            </ChartPanel>
          </section>

          <section className="stats-section" aria-labelledby="problems-snapshot-heading">
            <h2 id="problems-snapshot-heading" className="dashboard__section-title">
              מצב נוכחי
            </h2>
            <p className="dashboard__section-note">
              נתוני מצב נוכחי. אינם מושפעים מטווח הזמן שנבחר.
            </p>

            <ChartPanel
              title="התקלות הפתוחות והוותיקות ביותר"
              icon={<ListIcon className="panel__mark" />}
              scope="now"
              isLoading={longestOpen.isPending}
              isError={longestOpen.isError}
              onRetry={() => void longestOpen.refetch()}
              isEmpty={openProblems.length === 0 && excludedFromRanking === 0}
              emptyMessage="אין תקלות פתוחות."
            >
              {openProblems.length === 0 ? (
                <p className="panel__state">אין תקלות פתוחות שניתן לדרג לפי מועד פתיחה.</p>
              ) : (
                <ProblemTable
                  problems={openProblems}
                  measurement="age"
                  measurementHeading="זמן פתוח"
                  baseUrl={baseUrl}
                  timezone={timezone}
                  onOpen={setOpenRecord}
                  caption="התקלות הפתוחות והוותיקות ביותר"
                />
              )}
              {longestOpen.data ? (
                <ExclusionNote data={longestOpen.data} timezone={timezone} />
              ) : null}
            </ChartPanel>
          </section>

          {activeDrill ? (
            <DrillDownPanel
              selection={activeDrill}
              range={range}
              baseUrl={baseUrl}
              timezone={timezone}
              onOpen={setOpenRecord}
              onClose={() => setDrill(null)}
            />
          ) : null}

          {openRecord ? (
            <ProblemDetailDialog
              sysId={openRecord}
              baseUrl={baseUrl}
              timezone={timezone}
              onClose={() => setOpenRecord(null)}
            />
          ) : null}
        </>
      )}
    </main>
  );
}

/**
 * Which chart value the reader opened, and the filter behind it.
 *
 * The filter names all three dimensions every time, each as an explicit
 * narrowing. Leaving one out would mean "do not filter", and a bar for the
 * rows with no team needs to say something different from that.
 *
 * `pageTeam` is the team the page was narrowed to when the list was opened.
 */
interface DrillSelection {
  label: string;
  filter: RecordSelection;
  pageTeam: string | null;
}

/**
 * The narrowing a chart bucket opens.
 *
 * A bucket whose identity is absent is the NULL bucket - the bar the chart
 * drew for the rows that have no value - and not an invitation to drop the
 * filter.
 */
function bucketNarrowing(identity: string | number | null): Narrowing {
  return identity === null ? NULL_BUCKET : only(identity);
}

/**
 * The other dimensions, unfiltered - except that a page narrowed to a team
 * narrows its lists to that team too.
 *
 * It is the drill-down's own team filter, not a second one: the list behind a
 * bar must hold exactly the rows the bar counted, and with the page narrowed
 * the bars count one team's. A team bar a reader opens overrides it, which only
 * ever opens the same team.
 */
function drillOn(dimension: Partial<RecordSelection>, pageTeam: string | null): RecordSelection {
  return {
    state: ANY_VALUE,
    team: pageTeam ? only(pageTeam) : ANY_VALUE,
    service: ANY_VALUE,
    ...dimension,
  };
}

/**
 * The strip's stages, one per state on the path, each opening its records.
 *
 * A stage nobody is in is a real zero and is not a button: there is nothing
 * behind it to open.
 */
function stagesFrom(
  states: StateBucket[],
  loading: boolean,
  onSelect: (bucket: StateBucket) => void,
): LifecycleStage[] {
  const byState = new Map(states.map((bucket) => [bucket.state, bucket]));
  if (!loading && states.length === 0) return [];
  return STAGES.map((stage) => {
    const bucket = byState.get(stage.state);
    const count = bucket?.count ?? 0;
    const label = bucket?.label ?? stage.label;
    return {
      key: String(stage.state),
      label,
      count,
      tone: stage.tone,
      terminal: stage.terminal,
      ...(bucket && count > 0 && !loading
        ? { onSelect: () => onSelect(bucket), selectLabel: `הצג תקלות: ${label}` }
        : {}),
    };
  });
}

/**
 * The states that are not on the path, as buttons.
 *
 * A state the instance added after discovery, or a fault with no state at all, is
 * still a fault - and a strip that left it out would stop adding up to the
 * period's arrivals and leave its records with no way in. So each is offered
 * here, named as the server named it: a number it cannot explain, never a guess.
 */
function OffPathStates({
  states,
  onSelect,
}: {
  states: StateBucket[];
  onSelect: (bucket: StateBucket) => void;
}) {
  const onPath = new Set(STAGES.map((stage) => stage.state));
  const others = states.filter((bucket) => bucket.state === null || !onPath.has(bucket.state));
  if (others.length === 0) return null;
  return (
    <ul className="drill-list lifecycle__off-path" aria-label="מצבים נוספים">
      {others.map((bucket) => (
        <li key={String(bucket.state)}>
          <button
            type="button"
            className="drill-list__button"
            aria-label={`הצג תקלות: ${bucket.label}`}
            onClick={() => onSelect(bucket)}
          >
            {`${bucket.label} · ${bucket.count}`}
          </button>
        </li>
      ))}
    </ul>
  );
}

/**
 * The four headline figures.
 *
 * Grouped so they can have the same states as every card beside them. A failed
 * request must not render as em dashes and "אין נתונים" — that is what a
 * successful request over a quiet period looks like, and the two are opposite
 * facts.
 */
function SummarySection({ summary }: { summary: ReturnType<typeof useProblemSummary> }) {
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
    <>
      <section className="dashboard__cards" aria-label="מדדים ראשיים">
        <SummaryCard
          title="תקלות שנפתחו"
          value={data ? String(data.opened_count) : "—"}
          caption={PROBLEM_AXIS_LABEL}
          loading={summary.isPending}
        />
        <SummaryCard
          title="מתוכן עדיין פתוחות"
          value={data ? String(data.still_open_count) : "—"}
          caption="מתוך התקלות שנפתחו בטווח"
          loading={summary.isPending}
        />
        <SummaryCard
          title="מתוכן נסגרו"
          value={data ? String(data.closed_count) : "—"}
          caption="מתוך התקלות שנפתחו בטווח"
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
      {data ? <SummaryQualifiers data={data} /> : null}
    </>
  );
}

/**
 * What the four figures leave out.
 *
 * Both figures are data-quality facts about the source, and both are silent
 * when there is nothing to report. A record whose open flag is missing is in
 * the population but in neither split, and one whose flag and lifecycle state
 * disagree is counted by the flag — saying so is the difference between a
 * reconciled number and a reconciled number nobody can check.
 */
function SummaryQualifiers({
  data,
}: {
  data: { unknown_active_count: number; state_disagreement_count: number };
}) {
  const parts: string[] = [];
  if (data.unknown_active_count > 0) {
    parts.push(
      `${data.unknown_active_count} תקלות ללא סימון פתיחה אינן נספרות כפתוחות ולא כסגורות.`,
    );
  }
  if (data.state_disagreement_count > 0) {
    parts.push(
      `${data.state_disagreement_count} תקלות שבהן סימון הפתיחה והמצב במקור אינם מתיישבים; ` +
        "הפילוח נקבע לפי סימון הפתיחה.",
    );
  }
  if (parts.length === 0) return null;
  return <PopulationNote>{parts.join(" ")}</PopulationNote>;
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
 * A ranked list of faults.
 *
 * One component for both tables, so neither can quietly grow a column the
 * other lacks. The measurement column is named by the caller because an age
 * and a resolution are different quantities and must not share a heading.
 *
 * Drawn as the Change dashboard's Top tables are: the ranked figure as a chip,
 * the description on two lines with its full text in the title. The record
 * number is a button that opens the fault here, and the link beside it is the
 * way to the source system - two different destinations, so two controls.
 */
function ProblemTable({
  problems,
  measurement,
  measurementHeading,
  baseUrl,
  timezone,
  onOpen,
  caption,
}: {
  problems: ProblemRecord[];
  measurement: "age" | "resolution";
  measurementHeading: string;
  baseUrl: string | null;
  timezone: string;
  onOpen: (sysId: string) => void;
  caption: string;
}) {
  return (
    <div className="table-scroll">
      <table className="top-table top-table--faults">
        <caption className="visually-hidden">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">מספר</th>
            <th scope="col">תיאור</th>
            <th scope="col">מצב</th>
            <th scope="col">צוות</th>
            <th scope="col">שירות</th>
            <th scope="col">נפתחה</th>
            <th scope="col">{measurementHeading}</th>
            <th scope="col">מקור</th>
          </tr>
        </thead>
        <tbody>
          {problems.map((problem) => {
            const href = buildProblemRecordUrl(baseUrl, problem.sys_id);
            const seconds =
              measurement === "age" ? problem.age_seconds : problem.resolution_seconds;
            return (
              <tr key={problem.sys_id}>
                <td>
                  <button
                    type="button"
                    className="link-button technical"
                    onClick={() => onOpen(problem.sys_id)}
                  >
                    {/* A record number reads left to right inside a Hebrew row. */}
                    <bdi>{recordName(problem)}</bdi>
                  </button>
                </td>
                <td>
                  <Description text={problem.short_description} />
                </td>
                <td>{problem.state_label}</td>
                <td>{problemTeamLabel(problem)}</td>
                <td>{problemServiceLabel(problem)}</td>
                <td>
                  <bdi>{formatMoment(problem.opened_at, timezone)}</bdi>
                </td>
                {/* Formatted from the seconds the database computed. The
                    browser clock is not an authority on when it was read - and
                    the compact form, because the column is narrow and the table
                    is read across. */}
                <td className="top-table__flag">
                  <span className="top-table__flag-chip">
                    {seconds === null ? "—" : formatCompactDuration(seconds)}
                  </span>
                </td>
                <td>
                  {href ? (
                    <a href={href} target="_blank" rel="noreferrer noopener">
                      ServiceNow
                    </a>
                  ) : (
                    <span className="dashboard__muted">—</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Records the snapshot left out, and why.
 *
 * A future opening timestamp is invalid source data. It is excluded and counted
 * rather than clamped to zero age, because clamping would present a data fault
 * as a brand-new outage.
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
    parts.push(`${data.missing_opened_at_count} תקלות ללא מועד פתיחה אינן מדורגות.`);
  }
  if (data.invalid_future_opened_at_count > 0) {
    parts.push(`${data.invalid_future_opened_at_count} תקלות עם מועד פתיחה עתידי אינן מדורגות.`);
  }
  return <PopulationNote>{parts.join(" ")}</PopulationNote>;
}

/**
 * The records behind one chart value.
 *
 * The same population and the same predicates the bar was counted with, so the
 * list and the bar cannot disagree — the filter is applied by the database, not
 * by re-filtering rows the browser happens to hold.
 */
function DrillDownPanel({
  selection,
  range,
  baseUrl,
  timezone,
  onOpen,
  onClose,
}: {
  selection: DrillSelection;
  range: ReturnType<typeof useTimeRange>["range"];
  baseUrl: string | null;
  timezone: string;
  onOpen: (sysId: string) => void;
  onClose: () => void;
}) {
  const records = useProblemRecords(range, selection.filter);
  const problems = records.data?.problems ?? [];
  const total = records.data?.total ?? 0;

  return (
    <ChartPanel
      title={`תקלות: ${selection.label}`}
      icon={<ListIcon className="panel__mark" />}
      scope="range"
      // Beside the title, so it is there whatever the list holds - an empty one
      // included, which is exactly when a reader wants to dismiss it.
      action={
        <button type="button" className="panel__retry" onClick={onClose}>
          סגור פירוט
        </button>
      }
      isLoading={records.isPending}
      isError={records.isError}
      onRetry={() => void records.refetch()}
      isEmpty={!records.isPending && !records.error && problems.length === 0}
      emptyMessage="אין תקלות בקטגוריה זו בטווח שנבחר."
    >
      <ProblemTable
        problems={problems}
        measurement="age"
        measurementHeading="זמן פתוח"
        baseUrl={baseUrl}
        timezone={timezone}
        onOpen={onOpen}
        caption={`תקלות: ${selection.label}`}
      />
      {total > problems.length ? (
        <PopulationNote>{`מוצגות ${problems.length} מתוך ${total} תקלות.`}</PopulationNote>
      ) : null}
    </ChartPanel>
  );
}

/**
 * One problem in full, with its WhatsApp context.
 *
 * The messages live here and nowhere else. Mixing them into a chart payload
 * would put raw message bodies beside aggregates, and the first thing anyone
 * would do with a list of messages beside a count is compare their lengths.
 */
function ProblemDetailDialog({
  sysId,
  baseUrl,
  timezone,
  onClose,
}: {
  sysId: string;
  baseUrl: string | null;
  timezone: string;
  onClose: () => void;
}) {
  const detail = useProblemDetail(sysId);
  const titleId = useId();
  const closeRef = useRef<HTMLButtonElement>(null);

  // Escape closes it, and focus starts inside it. A panel that traps neither
  // keyboard nor focus is decoration for anyone not using a mouse.
  const escape = useCallback(
    (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    },
    [onClose],
  );

  useEffect(() => {
    closeRef.current?.focus();
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [escape]);

  const record = detail.data;
  const href = buildProblemRecordUrl(baseUrl, sysId);

  return (
    <section className="problem-detail" role="dialog" aria-modal="false" aria-labelledby={titleId}>
      <header className="problem-detail__header">
        <h2 id={titleId} className="problem-detail__title">
          {record ? <bdi>{recordName(record)}</bdi> : "פרטי תקלה"}
        </h2>
        <button ref={closeRef} type="button" className="panel__retry" onClick={onClose}>
          סגור
        </button>
      </header>

      {detail.isPending ? (
        <p className="panel__state" role="status">
          טוען…
        </p>
      ) : detail.error ? (
        <div className="panel__state panel__state--error" role="alert">
          <p>לא הצלחתי לטעון את פרטי התקלה.</p>
          <button type="button" className="panel__retry" onClick={() => void detail.refetch()}>
            נסה שוב
          </button>
        </div>
      ) : record ? (
        <>
          <p className="problem-detail__lead">{record.short_description ?? ""}</p>
          <dl className="problem-detail__facts">
            <Fact label="מצב" value={record.state_label} />
            <Fact
              label="סימון פתיחה"
              value={record.active === null ? "לא ידוע" : record.active ? "פתוחה" : "סגורה"}
            />
            <Fact label="צוות" value={problemTeamLabel(record)} />
            <Fact label="שירות" value={problemServiceLabel(record)} />
            <Fact label="נפתחה" value={formatMoment(record.opened_at, timezone)} />
            <Fact label="טופלה" value={formatMoment(record.resolved_at, timezone)} />
            <Fact label="משך טיפול" value={formatMeasurement(record.resolution_seconds)} />
          </dl>

          {record.description ? (
            <section aria-label="תיאור">
              <h3 className="problem-detail__heading">תיאור</h3>
              <p className="problem-detail__text">{record.description}</p>
            </section>
          ) : null}

          {record.cause_notes ? (
            <section aria-label="סיבת שורש">
              <h3 className="problem-detail__heading">סיבת שורש</h3>
              {/* Rendered as text. `cause_notes` is an HTML field in
                  ServiceNow, and putting source markup into the page would be
                  an injection path for content CloudVision does not control. */}
              <p className="problem-detail__text">{record.cause_notes}</p>
            </section>
          ) : null}

          <section aria-label="הקשר מ-WhatsApp">
            <h3 className="problem-detail__heading">הקשר מ-WhatsApp</h3>
            {record.messages.length === 0 ? (
              <p className="panel__state">אין הודעות מקושרות לתקלה זו.</p>
            ) : (
              <ul className="problem-detail__messages">
                {record.messages.map((message) => (
                  <li key={message.message_id} className="problem-detail__message">
                    <p className="problem-detail__message-meta">
                      <span>{message.sender ?? "ללא שולח"}</span>
                      <bdi>{formatMoment(message.message_timestamp, timezone)}</bdi>
                    </p>
                    <p className="problem-detail__text">{message.text}</p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          {href ? (
            <a
              className="problem-detail__link"
              href={href}
              target="_blank"
              rel="noreferrer noopener"
            >
              פתח את הרשומה ב-ServiceNow
            </a>
          ) : null}
        </>
      ) : null}
    </section>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="problem-detail__fact">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}
