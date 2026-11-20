import { BidiText } from "@/components/BidiText";
import { useBoard, useProblemDuration, useProblemNature } from "@/api/dashboards";
import { useUiConfig } from "@/api/uiConfig";
import { BarsIcon, ClockIcon } from "@/features/changes/icons";
import { AiMark } from "@/features/coordination/AiMark";
import { HorizontalBars, NatureStack } from "@/features/dashboards/charts";
import { ChartTableCard } from "@/features/dashboards/ChartTableCard";
import { DashboardHeader } from "@/features/dashboards/DashboardHeader";
import { useDashboardUrl } from "@/features/dashboards/useDashboardUrl";
import { useRangeParam } from "@/features/dashboards/useRangeParam";
import { durationBars } from "@/features/dashboards/durations";
import { formatChipDuration, formatShortStamp } from "@/features/dashboards/format";
import { DurationChip } from "@/features/dashboards/Pills";
import { RankingTable, type RankingColumn } from "@/features/dashboards/RankingTable";
import { PROBLEM_STAGE_DIALOG } from "@/features/dashboards/recordsDialogParams";
import { useRecordsDialog } from "@/features/dashboards/useRecordsDialog";
import { useUrlRecordsDialog } from "@/features/dashboards/useUrlRecordsDialog";
import { NATURE_COLOURS, SHAPE_COLOURS, readableInk } from "@/features/dashboards/constants";
import { OpenRecordDialog } from "@/features/dashboards/OpenRecordDialog";
import { useOpenRecord } from "@/features/dashboards/useOpenRecord";
import { BarRecordsDialog, StatusRecordsDialog } from "@/features/dashboards/RecordsDialogs";
import { PairRail } from "@/features/dashboards/StatusRail";
import { ChartPanel, RecordNumber } from "@/features/statistics/panels";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import { resolveTeamLabel } from "@/features/teams/identity";
import type { DurationRecord, DurationResponse, StageKey, TeamDuration } from "@/types/dashboards";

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
 * The rail is the instance's `state`: being investigated or resolved. The two duration cards
 * are about one of each and are not alike, and they say so: time to **resolution** is a completed
 * interval between two recorded moments; **age in investigation** is how long a problem that is
 * still open has been open - a running figure, from when it was opened, because the instance
 * records no moment an investigation began.
 *
 * Each charts the five teams that matter most (the longest averages), and the tables write their
 * dates without the year - the year is the same on every row and costs the column room. Each shape
 * of the rail opens the list of the problems it counts.
 *
 * The nature of a problem is chosen by a model from its title and description, one value from a
 * closed list, stored here and never written back to ServiceNow. A problem the model has not
 * placed is counted in the card and drawn in no bar.
 */

const TITLE_ID = "problems-title";

/** How many teams a chart draws: the five with the longest average. */
const TEAMS_SHOWN = 5;

export function ProblemsPage() {
  const rangeState = useRangeParam();
  const { range, error: rangeError } = rangeState;
  const { team, setTeam } = useTeamParam();
  useDashboardUrl();
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const timezone = range?.timezone ?? "";
  const dialog = useUrlRecordsDialog<StageKey>(PROBLEM_STAGE_DIALOG);
  const barDialog = useRecordsDialog<BarSelection>();
  // A row opens the problem in full, and the address becomes the problem's: `?problem=<sys_id>`.
  const openRecord = useOpenRecord();
  const describeRecord = (record: DurationRecord) => ({
    number: record.number,
    title: record.short_description,
  });
  const openRow = (record: DurationRecord) =>
    openRecord.open("problem", record.sys_id, {
      number: record.number,
      title: record.short_description,
    });
  const teamTitle = (bar: TeamDuration) =>
    bar.team_id === null ? "ללא צוות משויך" : resolveTeamLabel(bar);
  const openBar =
    (panelName: string, title: string, teams: readonly TeamDuration[]) => (index: number) => {
      const bar = teams[index];
      if (!bar) return;
      barDialog.open({
        params: { panel: panelName, group: bar.team_id ?? "none" },
        title: `${title} · ${teamTitle(bar)}`,
        header: title,
        // The two duration panels are about problems still being investigated or just resolved:
        // their lists wear the investigation's own orange.
        colour: SHAPE_COLOURS.investigating,
      });
    };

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
      header: "שם התקלה",
      align: "start",
      cell: (record) => (
        <BidiText className="ops-clip ops-clip--two">{record.short_description ?? "—"}</BidiText>
      ),
      title: (record) => record.short_description,
    },
    {
      key: "team",
      header: "צוות",
      width: "13%",
      cell: (record) => <BidiText className="ops-clip">{resolveTeamLabel(record)}</BidiText>,
    },
    {
      key: "opened",
      header: "תאריך פתיחה",
      width: "17%",
      cell: (record) => <bdi>{formatShortStamp(record.opened_at, timezone)}</bdi>,
    },
  ];

  const resolutionColumns: RankingColumn<DurationRecord>[] = [
    ...common(),
    {
      key: "resolved",
      header: "תאריך פתרון",
      width: "17%",
      cell: (record) => <bdi>{formatShortStamp(record.ended_at, timezone)}</bdi>,
    },
    {
      key: "duration",
      header: "משך טיפול",
      width: "12%",
      cell: (record) => (
        <DurationChip tone="orange">{formatChipDuration(record.duration_seconds)}</DurationChip>
      ),
    },
  ];

  const investigationColumns: RankingColumn<DurationRecord>[] = [
    ...common(),
    {
      key: "age",
      header: "זמן בתחקור",
      width: "14%",
      cell: (record) => (
        <DurationChip tone="orange">{formatChipDuration(record.duration_seconds)}</DurationChip>
      ),
    },
  ];

  return (
    <main className="page all-dashboards-and-big-project ops-dashboard" aria-labelledby={TITLE_ID}>
      <DashboardHeader
        titleId={TITLE_ID}
        title="תקלות"
        lead="מעקב ותחקור תקלות בשירותי הענן"
        source="problems"
        rangeState={rangeState}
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
            onSelect={dialog.open}
          />

          <div className="ops-grid">
            <ChartTableCard
              title="זמן ממוצע של תקלות בתחקור לפי צוות"
              subtitle="הזמן שחלף מפתיחת התקלה ועד עכשיו, בתקלות שעדיין בתחקור."
              icon={<ClockIcon className="panel__mark" />}
              // Every problem in this card is still being investigated, in the investigation's orange.
              status={{ label: "בתחקור", tone: "orange" }}
              isPending={investigation.isPending}
              isError={investigation.isError}
              onRetry={() => void investigation.refetch()}
              isEmpty={(investigation.data?.measured_count ?? 0) === 0}
              emptyMessage="אין תקלות בתחקור שנפתחו בטווח שנבחר."
              chart={
                <Chart
                  data={investigation.data}
                  title="זמן ממוצע"
                  onSelect={openBar(
                    "investigation",
                    "זמן בתחקור",
                    (investigation.data?.teams ?? []).slice(0, TEAMS_SHOWN),
                  )}
                />
              }
              tableTitle="התקלות הוותיקות ביותר בתחקור"
              table={
                <RankingTable
                  rows={investigation.data?.records ?? []}
                  columns={investigationColumns}
                  caption="התקלות הוותיקות ביותר בתחקור"
                  onRowClick={openRow}
                  stepping={{ kind: "problem", describe: describeRecord }}
                />
              }
            />

            <ChartTableCard
              title="זמן ממוצע עד פתרון לפי צוות"
              subtitle="משך הזמן הממוצע מרגע פתיחת התקלה ועד לפתרונה."
              icon={<ClockIcon className="panel__mark" />}
              // Every problem in this card is resolved.
              status={{ label: "נפתרו", tone: "green" }}
              isPending={resolution.isPending}
              isError={resolution.isError}
              onRetry={() => void resolution.refetch()}
              isEmpty={(resolution.data?.measured_count ?? 0) === 0}
              emptyMessage={resolutionEmpty(resolution.data)}
              chart={
                <Chart
                  data={resolution.data}
                  title="זמן ממוצע"
                  onSelect={openBar(
                    "resolution",
                    "משך עד פתרון",
                    (resolution.data?.teams ?? []).slice(0, TEAMS_SHOWN),
                  )}
                />
              }
              tableTitle="התקלות עם משך הטיפול הארוך ביותר עד לפתרון"
              table={
                <RankingTable
                  rows={resolution.data?.records ?? []}
                  columns={resolutionColumns}
                  caption="התקלות עם משך הטיפול הארוך ביותר עד לפתרון"
                  onRowClick={openRow}
                  stepping={{ kind: "problem", describe: describeRecord }}
                />
              }
            />
          </div>

          <ChartPanel
            title="מהות התקלה לפי צוות"
            titleMark={<AiMark />}
            subtitle="מהות הפעילות לא מוזנת בServiceNow, מתבססת על פרטי התקלה ונקבעת באמצעות מודל AI."
            icon={<BarsIcon className="panel__mark" />}
            // The nature is read for every problem of the period, in whatever stage it is.
            status={{ label: "כל הסטטוסים", tone: "gray" }}
            isLoading={nature.isPending}
            isError={nature.isError}
            onRetry={() => void nature.refetch()}
            isEmpty={(nature.data?.classified_count ?? 0) === 0}
            emptyMessage={natureEmpty(nature.data?.unclassified_count ?? 0)}
          >
            {nature.data ? (
              <>
                <NatureStack
                  teams={nature.data.teams}
                  natures={nature.data.natures}
                  onSelectTeam={(teamIndex) => {
                    const bar = nature.data?.teams[teamIndex];
                    if (!bar) return;
                    barDialog.open({
                      params: { panel: "nature", group: bar.team_id ?? "none" },
                      title: bar.team_id === null ? "ללא צוות משויך" : resolveTeamLabel(bar),
                      header: "מהות",
                    });
                  }}
                  onSelect={(teamIndex, natureKey) => {
                    const bar = nature.data?.teams[teamIndex];
                    const label = nature.data?.natures.find(
                      (item) => item.key === natureKey,
                    )?.label;
                    if (!bar) return;
                    barDialog.open({
                      params: {
                        panel: "nature",
                        group: bar.team_id ?? "none",
                        nature: natureKey,
                      },
                      title: `${label ?? natureKey} · ${
                        bar.team_id === null ? "ללא צוות משויך" : resolveTeamLabel(bar)
                      }`,
                      header: "מהות",
                      // The segment's own colour, as the legend draws that nature.
                      colour: segmentColour(natureKey),
                    });
                  }}
                />
              </>
            ) : null}
          </ChartPanel>

          {dialog.selected ? (
            <StatusRecordsDialog
              page="problems"
              stage={dialog.selected}
              board={board.data}
              offset={dialog.offset}
              onOffset={dialog.setOffset}
              onClose={dialog.close}
              range={range}
              team={team}
              baseUrl={baseUrl}
              noun="תקלות"
            />
          ) : null}

          {barDialog.selected ? (
            <BarRecordsDialog
              page="problems"
              params={barDialog.selected.params}
              natureColour={(label) => {
                const key = nature.data?.natures.find((item) => item.label === label)?.key;
                return key ? segmentColour(key).fill : undefined;
              }}
              colour={barDialog.selected.colour?.fill}
              ink={barDialog.selected.colour?.ink}
              title={barDialog.selected.title}
              noun="תקלות"
              measureHeader={barDialog.selected.header}
              offset={barDialog.offset}
              onOffset={barDialog.setOffset}
              onClose={barDialog.close}
              range={range}
              team={team}
              baseUrl={baseUrl}
            />
          ) : null}
        </>
      )}

      {/* The problem the address names, whatever the range: a link to a problem opens it. */}
      <OpenRecordDialog kinds={["problem"]} />
    </main>
  );
}

/** A nature's colour as the legend draws it, and the ink its title is readable in on that fill. */
function segmentColour(natureKey: string): { fill: string; ink: string } {
  const fill = NATURE_COLOURS[natureKey] ?? NATURE_COLOURS.other ?? "#94a3b8";
  return { fill, ink: readableInk(fill) };
}

/** What a clicked bar opens: the panel, the team and (for a nature) the segment. */
interface BarSelection {
  /** The badge of the list: the shape's fill and ink. Absent for the neutral blue. */
  colour?: { fill: string; ink: string };
  params: Record<string, string>;
  title: string;
  header: string;
}

function Chart({
  data,
  title,
  onSelect,
}: {
  data: DurationResponse | undefined;
  /** What the figure is, for the caption and the tooltip; the unit is added from the data. */
  title: string;
  onSelect: (index: number) => void;
}) {
  if (!data) return null;
  // The server sorts the longest first; the chart shows the first five.
  const { bars, axis } = durationBars(data.teams.slice(0, TEAMS_SHOWN), true);
  return (
    <>
      <HorizontalBars
        bars={bars}
        name={title}
        caption={`${title} (${axis})`}
        decimals
        onSelect={onSelect}
      />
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
