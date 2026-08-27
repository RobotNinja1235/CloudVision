import {
  useChangeSummary,
  useChangeTeamMetrics,
  useChangeTrend,
  useChangeTypeCounts,
  useChangeVolume,
  useLongestDelayed,
} from "@/api/analytics";
import {
  TeamAverageChart,
  TypeCountChart,
  TypeTrendChart,
  VolumeChart,
} from "@/features/analytics/charts";
import {
  formatAverage,
  formatCoverage,
  formatDuration,
  withoutValue,
} from "@/features/analytics/formatting";
import { Panel, PopulationNote } from "@/features/analytics/Panel";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import { teamLabel } from "@/types/analytics";

/**
 * The Change Activity dashboard.
 *
 * Every number here is computed by PostgreSQL. Nothing on this page averages,
 * counts or rates anything - the browser receives aggregates, and the one list
 * it receives is bounded and exists so a chart has a path back to the records
 * behind it.
 *
 * The page presents two populations, and says so. Execution-quality panels
 * describe activities that *finished* in the selected range; volume and mix
 * panels describe activities *planned to start* in it. Those are different
 * sets of records, deliberately, and each panel carries its axis label so the
 * two are never read as one total.
 *
 * The shell mounts the shared time filter for this route, so the page reads
 * the resolved range rather than rendering a second control.
 */

/** Said once, wherever the scheduled-activity population is shown. */
const SCHEDULED_POPULATION = "הנתונים כוללים פעילויות מתוכננות שבוטלו.";

export function ChangeActivityPage() {
  const { range, error: rangeError } = useTimeRange();

  const summary = useChangeSummary(range);
  const byTeam = useChangeTeamMetrics(range);
  const byType = useChangeTypeCounts(range);
  const volume = useChangeVolume(range);
  const trend = useChangeTrend(range);
  const delayed = useLongestDelayed(range);

  if (rangeError) {
    return (
      <main className="page-frame dashboard" aria-labelledby="dashboard-title">
        <h1 id="dashboard-title" className="page-frame__title">
          פעילויות שינוי
        </h1>
        <p className="panel__state panel__state--error" role="alert">
          {rangeError}
        </p>
      </main>
    );
  }

  // Every collection is defaulted rather than trusted. The API layer rejects a
  // malformed response before it is cached, so anything reaching here is
  // either well-formed or absent - and absent must render as an empty panel,
  // not as an exception that unmounts the dashboard and the shell with it.
  const teams = byTeam.data?.teams ?? [];
  const timezone = range?.timezone ?? "";

  // A trend with no series has nothing to draw. Its buckets are still present
  // and still zero-filled - that is what keeps a quiet week inside a busy
  // month a visible zero - but a chart frame with axes and no line reads as
  // "loaded, and activity was flat", which is a different claim from "nothing
  // was scheduled in this period at all".
  const trendIsEmpty = (trend.data?.types?.length ?? 0) === 0;

  return (
    <main className="page-frame dashboard" aria-labelledby="dashboard-title">
      <header className="dashboard__header">
        <h1 id="dashboard-title" className="page-frame__title">
          פעילויות שינוי
        </h1>
        <p className="dashboard__range">
          {/* The applied window, stated rather than assumed - it filters every
              number below it. */}
          {range ? `הטווח שהוחל: ${range.label}` : ""}
        </p>
      </header>

      <SummarySection summary={summary} />

      <Panel
        title="אחוז הזמן שלא נוצל, לפי צוות"
        axis="execution_end"
        note="החלק מחלון הביצוע המתוכנן שלא נוצל. אינו אחוז ניצול."
        isLoading={byTeam.isPending}
        error={byTeam.error}
        onRetry={() => void byTeam.refetch()}
        isEmpty={teams.length === 0}
      >
        <TeamAverageChart
          teams={teams}
          pick={(team) => team.unused_percent}
          unit="percent"
          caption="אחוז הזמן שלא נוצל, לפי צוות"
        />
        <NoValueNote count={withoutValue(teams, (team) => team.unused_percent)} />
      </Panel>

      <Panel
        title="אחוז החריגה, לפי צוות"
        axis="execution_end"
        isLoading={byTeam.isPending}
        error={byTeam.error}
        onRetry={() => void byTeam.refetch()}
        isEmpty={teams.length === 0}
      >
        <TeamAverageChart
          teams={teams}
          pick={(team) => team.exceeded_percent}
          unit="percent"
          caption="אחוז החריגה, לפי צוות"
        />
        <NoValueNote count={withoutValue(teams, (team) => team.exceeded_percent)} />
      </Panel>

      <Panel
        title="משך העיכוב הממוצע, לפי צוות"
        axis="execution_end"
        isLoading={byTeam.isPending}
        error={byTeam.error}
        onRetry={() => void byTeam.refetch()}
        isEmpty={teams.length === 0}
      >
        <TeamAverageChart
          teams={teams}
          pick={(team) => team.delay}
          unit="seconds"
          caption="משך העיכוב הממוצע, לפי צוות"
        />
        <NoValueNote count={withoutValue(teams, (team) => team.delay)} />
      </Panel>

      <Panel
        title="משך מתוכנן מול משך בפועל, לפי צוות"
        axis="execution_end"
        note="המשך המתוכנן מחושב מתאריכי ההתחלה והסיום המתוכננים."
        isLoading={byTeam.isPending}
        error={byTeam.error}
        onRetry={() => void byTeam.refetch()}
        isEmpty={teams.length === 0}
      >
        <table className="dashboard__table">
          <caption className="data-table__caption">משך מתוכנן מול משך בפועל, לפי צוות</caption>
          <thead>
            <tr>
              <th scope="col">צוות</th>
              <th scope="col">מתוכנן</th>
              <th scope="col">בפועל</th>
              <th scope="col">סיום בזמן</th>
            </tr>
          </thead>
          <tbody>
            {teams.map((team) => (
              <tr key={team.team_id ?? "unassigned"}>
                <th scope="row">{teamLabel(team)}</th>
                <td>{formatAverage(team.planned_duration)}</td>
                <td>{formatAverage(team.actual_duration)}</td>
                <td>{formatAverage(team.on_time_rate)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>

      <Panel
        title="פעילויות לפי סוג"
        axis="planned_start"
        isLoading={byType.isPending}
        error={byType.error}
        onRetry={() => void byType.refetch()}
        isEmpty={(byType.data?.types?.length ?? 0) === 0}
      >
        <TypeCountChart types={byType.data?.types ?? []} caption="פעילויות לפי סוג" />
        <PopulationNote>{SCHEDULED_POPULATION}</PopulationNote>
      </Panel>

      <Panel
        title="נפח פעילות, לפי צוות"
        axis="planned_start"
        isLoading={volume.isPending}
        error={volume.error}
        onRetry={() => void volume.refetch()}
        isEmpty={(volume.data?.teams?.length ?? 0) === 0}
      >
        <VolumeChart teams={volume.data?.teams ?? []} caption="נפח פעילות, לפי צוות" />
        <PopulationNote>{SCHEDULED_POPULATION}</PopulationNote>
      </Panel>

      <Panel
        title="מגמת סוגי פעילות"
        axis="planned_start"
        isLoading={trend.isPending}
        error={trend.error}
        onRetry={() => void trend.refetch()}
        isEmpty={trendIsEmpty}
        emptyMessage="לא תוכננו פעילויות בטווח שנבחר."
      >
        <TypeTrendChart
          points={trend.data?.points ?? []}
          types={trend.data?.types ?? []}
          timezone={timezone}
          caption="מגמת סוגי פעילות"
        />
        <PopulationNote>{SCHEDULED_POPULATION}</PopulationNote>
      </Panel>

      <Panel
        title="הפעילויות עם העיכוב הגדול ביותר"
        axis="execution_end"
        isLoading={delayed.isPending}
        error={delayed.error}
        onRetry={() => void delayed.refetch()}
        isEmpty={(delayed.data?.activities?.length ?? 0) === 0}
      >
        <table className="dashboard__table">
          <caption className="data-table__caption">הפעילויות עם העיכוב הגדול ביותר</caption>
          <thead>
            <tr>
              <th scope="col">מספר</th>
              <th scope="col">תיאור</th>
              <th scope="col">צוות</th>
              <th scope="col">עיכוב</th>
            </tr>
          </thead>
          <tbody>
            {(delayed.data?.activities ?? []).map((activity) => (
              <tr key={activity.sys_id}>
                <th scope="row" className="technical" dir="ltr">
                  {activity.number ?? activity.sys_id}
                </th>
                <td>{activity.short_description ?? ""}</td>
                <td>{teamLabel(activity)}</td>
                <td>{formatDuration(activity.delay_seconds)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </main>
  );
}

/**
 * The six headline cards.
 *
 * Grouped into their own component so they can have the same states as every
 * panel below them. A failed summary request used to render as em dashes and
 * "אין נתונים" - the same output as a successful request over a period with no
 * qualifying records. Those are opposite facts: one means the question was
 * answered and the answer was nothing, the other means the question was never
 * answered at all.
 */
function SummarySection({ summary }: { summary: ReturnType<typeof useChangeSummary> }) {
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
        title="פעילויות שהסתיימו"
        value={data ? String(data.completed_count) : "—"}
        caption="לפי מועד סיום הביצוע"
        loading={summary.isPending}
      />
      <SummaryCard
        title="פעילויות מתוכננות"
        value={data ? String(data.scheduled_count) : "—"}
        caption={`לפי מועד ההתחלה המתוכנן. ${SCHEDULED_POPULATION}`}
        loading={summary.isPending}
      />
      <SummaryCard
        title="אחוז הזמן שלא נוצל"
        value={formatAverage(data?.unused_percent)}
        caption={formatCoverage(data?.unused_percent)}
        loading={summary.isPending}
      />
      <SummaryCard
        title="אחוז החריגה"
        value={formatAverage(data?.exceeded_percent)}
        caption={formatCoverage(data?.exceeded_percent)}
        loading={summary.isPending}
      />
      <SummaryCard
        title="עיכוב ממוצע"
        value={formatAverage(data?.delay)}
        caption={formatCoverage(data?.delay)}
        loading={summary.isPending}
      />
      <SummaryCard
        title="סיום בזמן"
        value={formatAverage(data?.on_time_rate)}
        caption={formatCoverage(data?.on_time_rate)}
        loading={summary.isPending}
      />
    </section>
  );
}

function SummaryCard({
  title,
  value,
  caption,
  loading,
}: {
  title: string;
  value: string;
  caption: string;
  loading: boolean;
}) {
  return (
    <article className="metric-card">
      <h3 className="metric-card__title">{title}</h3>
      {/* An ellipsis while loading, not a zero: a zero would be a claim. */}
      <p className="metric-card__value">{loading ? "…" : value}</p>
      <p className="metric-card__caption">{loading ? "" : caption}</p>
    </article>
  );
}

/** How many groups had no value for this metric, stated rather than implied. */
function NoValueNote({ count }: { count: number }) {
  if (count <= 0) {
    return null;
  }
  return <p className="panel__excluded">{count} צוותים ללא נתון למדד הזה.</p>;
}
