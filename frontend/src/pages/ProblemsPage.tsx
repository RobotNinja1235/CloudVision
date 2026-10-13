import { useBoard, useProblemDuration, useProblemNature } from "@/api/dashboards";
import { useUiConfig } from "@/api/uiConfig";
import { BarsIcon } from "@/features/changes/icons";
import { HorizontalBars, NatureStack } from "@/features/dashboards/charts";
import { ChartTableCard } from "@/features/dashboards/ChartTableCard";
import { DashboardHeader } from "@/features/dashboards/DashboardHeader";
import { durationBars } from "@/features/dashboards/durations";
import { formatChipDuration, formatStamp } from "@/features/dashboards/format";
import { InfoIcon } from "@/features/dashboards/icons";
import { DurationChip } from "@/features/dashboards/Pills";
import { RankingTable, type RankingColumn } from "@/features/dashboards/RankingTable";
import { PairRail } from "@/features/dashboards/StatusRail";
import { ChartPanel, RecordNumber } from "@/features/statistics/panels";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import { resolveTeamLabel } from "@/features/teams/identity";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import type { DurationRecord, DurationResponse } from "@/types/dashboards";

/**
 * The Problems dashboard.
 *
 * A Problem is an internal cloud fault reported to the leadership - `תקלות`. A customer's ticket is
 * an Incident and lives on its own page; nothing here counts one of those.
 *
 * Built to `visual-references/dashboard-problems.png`: a rail with two segments, two cards in which
 * a chart sits over the records behind it, and the nature of the faults across the bottom. One
 * population for all of it - the problems *opened* in the range, narrowed by team - and no Impact,
 * because nothing on a problem says one.
 *
 * The rail is the instance's `u_new_status`: being investigated or resolved. The two duration cards
 * are about one of each and are not alike, and they say so: time to **resolution** is a completed
 * interval between two recorded moments; **age in investigation** is how long a problem that is
 * still open has been open - a running figure, from when it was opened, because the instance
 * records no moment an investigation began.
 *
 * The nature of a problem is chosen by a model from its title and description, one value from a
 * closed list, stored here and never written back to ServiceNow. A problem the model has not
 * placed is counted in the card and drawn in no bar.
 */

const TITLE_ID = "problems-title";

export function ProblemsPage() {
  const { range, error: rangeError } = useTimeRange();
  const { team, setTeam } = useTeamParam();
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const timezone = range?.timezone ?? "";

  const board = useBoard("problems", range, team);
  const resolution = useProblemDuration("resolution-duration", range, team);
  const investigation = useProblemDuration("investigation-duration", range, team);
  const nature = useProblemNature(range, team);

  const link = (record: DurationRecord) => (
    <RecordNumber
      number={record.number ?? record.sys_id}
      href={buildStatisticsRecordUrl(baseUrl, "problems", record.sys_id)}
    />
  );

  const common = (): RankingColumn<DurationRecord>[] => [
    { key: "number", header: "מספר", width: "14%", cell: link },
    {
      key: "title",
      header: "כותרת התקלה",
      align: "start",
      cell: (record) => (
        <span className="ops-clip ops-clip--two" dir="auto">
          {record.short_description ?? "—"}
        </span>
      ),
      title: (record) => record.short_description,
    },
    { key: "team", header: "צוות", width: "13%", cell: (record) => resolveTeamLabel(record) },
    {
      key: "opened",
      header: "תאריך פתיחה",
      width: "17%",
      cell: (record) => <bdi>{formatStamp(record.opened_at, timezone)}</bdi>,
    },
  ];

  const resolutionColumns: RankingColumn<DurationRecord>[] = [
    ...common(),
    {
      key: "resolved",
      header: "תאריך פתרון",
      width: "17%",
      cell: (record) => <bdi>{formatStamp(record.ended_at, timezone)}</bdi>,
    },
    {
      key: "duration",
      header: "משך טיפול",
      width: "12%",
      cell: (record) => <DurationChip>{formatChipDuration(record.duration_seconds)}</DurationChip>,
    },
  ];

  const investigationColumns: RankingColumn<DurationRecord>[] = [
    ...common(),
    {
      key: "age",
      header: "זמן בתחקור",
      width: "14%",
      cell: (record) => <DurationChip>{formatChipDuration(record.duration_seconds)}</DurationChip>,
    },
  ];

  return (
    <main className="page all-dashboards-and-big-project ops-dashboard" aria-labelledby={TITLE_ID}>
      <DashboardHeader
        titleId={TITLE_ID}
        title="תקלות"
        lead="מעקב ותחקור תקלות בשירותי הענן המדווחות להנהלה"
        source="problems"
        teamSource="problems"
        team={team}
        onTeam={setTeam}
        baseUrl={baseUrl}
      />

      {rangeError ? null : (
        <>
          <PairRail
            board={board.data}
            isPending={board.isPending}
            isError={board.isError}
            onRetry={() => void board.refetch()}
          />

          <div className="ops-grid">
            <ChartTableCard
              title="גיל ממוצע של תקלות בתחקור לפי צוות"
              subtitle="הזמן שחלף מפתיחת התקלה ועד עכשיו, בתקלות שעדיין בתחקור. זה גיל נוכחי, לא משך שהושלם."
              icon={<InfoIcon className="panel__mark" />}
              isPending={investigation.isPending}
              isError={investigation.isError}
              onRetry={() => void investigation.refetch()}
              isEmpty={(investigation.data?.measured_count ?? 0) === 0}
              emptyMessage="אין תקלות בתחקור שנפתחו בטווח שנבחר."
              chart={<Chart data={investigation.data} title="גיל ממוצע" of="התקלות בתחקור" />}
              tableTitle="התקלות הוותיקות ביותר בתחקור"
              table={
                <RankingTable
                  rows={investigation.data?.records ?? []}
                  columns={investigationColumns}
                  caption="התקלות הוותיקות ביותר בתחקור"
                />
              }
            />

            <ChartTableCard
              title="משך ממוצע עד פתרון לפי צוות"
              subtitle="משך הזמן הממוצע מרגע פתיחת התקלה ועד לפתרונה, לפי צוות, בתקלות שנפתחו בטווח ונפתרו."
              icon={<InfoIcon className="panel__mark" />}
              isPending={resolution.isPending}
              isError={resolution.isError}
              onRetry={() => void resolution.refetch()}
              isEmpty={(resolution.data?.measured_count ?? 0) === 0}
              emptyMessage={resolutionEmpty(resolution.data)}
              chart={<Chart data={resolution.data} title="משך ממוצע" of="התקלות שנפתרו" />}
              tableTitle="התקלות עם משך הטיפול הארוך ביותר עד לפתרון"
              table={
                <RankingTable
                  rows={resolution.data?.records ?? []}
                  columns={resolutionColumns}
                  caption="התקלות עם משך הטיפול הארוך ביותר עד לפתרון"
                />
              }
            />
          </div>

          <ChartPanel
            title="מהות התקלות לפי צוות"
            titleMark={
              <span className="ops-ai" dir="ltr">
                AI ✦
              </span>
            }
            subtitle="התפלגות מהות התקלות לפי צוות, בהתבסס על ניתוח כותרת ותיאור התקלה באמצעות מודל AI."
            icon={<BarsIcon className="panel__mark" />}
            isLoading={nature.isPending}
            isError={nature.isError}
            onRetry={() => void nature.refetch()}
            isEmpty={(nature.data?.classified_count ?? 0) === 0}
            emptyMessage={natureEmpty(nature.data?.unclassified_count ?? 0)}
          >
            {nature.data ? (
              <>
                <NatureStack teams={nature.data.teams} natures={nature.data.natures} />
                {nature.data.unclassified_count > 0 ? (
                  <p className="ops-coverage">
                    {`${nature.data.classified_count} מתוך ${
                      nature.data.classified_count + nature.data.unclassified_count
                    } תקלות סווגו; האחרות טרם סווגו ואינן מופיעות בגרף.`}
                  </p>
                ) : null}
              </>
            ) : null}
          </ChartPanel>
        </>
      )}
    </main>
  );
}

function Chart({
  data,
  title,
  of,
}: {
  data: DurationResponse | undefined;
  /** What the figure is, for the caption and the tooltip; the unit is added from the data. */
  title: string;
  of: string;
}) {
  if (!data) return null;
  const { bars, axis } = durationBars(data.teams, true);
  return (
    <>
      <HorizontalBars
        bars={bars}
        name={title}
        caption={`${title} (${axis})`}
        barSize={16}
        rowHeight={28}
        decimals
      />
      <p className="ops-coverage">{`${data.measured_count} מתוך ${data.population_count} ${of} נמדדו.`}</p>
    </>
  );
}

function resolutionEmpty(data: DurationResponse | undefined): string {
  if (!data || data.population_count === 0) return "אין תקלות שנפתרו מבין אלה שנפתחו בטווח שנבחר.";
  return `ל-${data.population_count} התקלות שנפתרו אין מועד פתרון במקור, ולכן אין משך למדוד.`;
}

function natureEmpty(unclassified: number): string {
  if (unclassified === 0) return "לא נפתחו תקלות בטווח שנבחר.";
  return `${unclassified} התקלות שנפתחו בטווח טרם סווגו, ולכן אין מה להציג עדיין.`;
}
