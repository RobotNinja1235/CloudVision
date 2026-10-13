import { useBoard, useTicketDuration } from "@/api/dashboards";
import { useUiConfig } from "@/api/uiConfig";
import { BarsIcon, ClockIcon } from "@/features/changes/icons";
import { HorizontalBars } from "@/features/dashboards/charts";
import { ChartTableCard } from "@/features/dashboards/ChartTableCard";
import { TICKET_IMPACT_LEVELS, TICKET_IMPACT_OPTIONS } from "@/features/dashboards/constants";
import { DashboardHeader } from "@/features/dashboards/DashboardHeader";
import { durationBars } from "@/features/dashboards/durations";
import { formatStamp, formatTableDuration } from "@/features/dashboards/format";
import { ImpactPill } from "@/features/dashboards/Pills";
import { RankingTable, type RankingColumn } from "@/features/dashboards/RankingTable";
import { StatusRail } from "@/features/dashboards/StatusRail";
import { useImpactParam } from "@/features/dashboards/useImpactParam";
import { ChartPanel, RecordNumber } from "@/features/statistics/panels";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import { resolveTeamLabel } from "@/features/teams/identity";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import type { DurationRecord, DurationResponse } from "@/types/dashboards";

/**
 * The Tickets dashboard.
 *
 * Every number is computed by PostgreSQL and every panel describes one population - the tickets
 * *opened* in the selected range, narrowed by team and Impact - so two figures on the page can
 * always be compared. The browser receives aggregates and short lists; it counts and averages
 * nothing.
 *
 * Built to `visual-references/dashboard-tickets.png`: a status rail across the top, two cards in
 * which a chart sits over the records behind it, and one card across the bottom. The rail is a
 * current-state distribution read from the instance's `u_new_status`, not a pipeline - a ticket
 * can go back and forth between waiting for the caller and in progress before it closes.
 *
 * What is **not** here, on purpose: the False Urgent panel has no figures. Nothing in ServiceNow
 * says which urgent tickets were not truly urgent, and CloudVision does not invent a rule - so the
 * card says it is unavailable and why, instead of drawing a number it could not defend.
 */

const TITLE_ID = "incidents-title";

export function IncidentsPage() {
  const { range, error: rangeError } = useTimeRange();
  const { team, setTeam } = useTeamParam();
  const impact = useImpactParam(TICKET_IMPACT_LEVELS);
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const timezone = range?.timezone ?? "";

  const board = useBoard("incidents", range, team, impact.query);
  const firstResponse = useTicketDuration("first-response", range, team, impact.query);
  const handling = useTicketDuration("handling-duration", range, team, impact.query);

  const recordLink = (record: DurationRecord) => (
    <RecordNumber
      number={record.number ?? record.sys_id}
      href={buildStatisticsRecordUrl(baseUrl, "tickets", record.sys_id)}
    />
  );

  const columns = (durationHeader: string): RankingColumn<DurationRecord>[] => [
    { key: "number", header: "מספר", width: "12%", cell: recordLink },
    {
      key: "subject",
      header: "נושא",
      align: "start",
      cell: (record) => (
        <span className="ops-clip" dir="auto">
          {record.short_description ?? "—"}
        </span>
      ),
      title: (record) => record.short_description,
    },
    { key: "team", header: "צוות", width: "11%", cell: (record) => resolveTeamLabel(record) },
    {
      key: "impact",
      header: "Impact",
      width: "10%",
      cell: (record) => <ImpactPill impact={record.impact} label={record.impact_label} />,
    },
    {
      key: "duration",
      header: durationHeader,
      width: "18%",
      cell: (record) => <bdi>{formatTableDuration(record.duration_seconds)}</bdi>,
    },
    {
      key: "created",
      header: "נוצר בתאריך",
      width: "19%",
      cell: (record) => <bdi>{formatStamp(record.opened_at, timezone)}</bdi>,
    },
  ];

  const responseColumns = columns("זמן תגובה ראשון");
  const handlingColumns = columns("משך טיפול כולל");

  return (
    <main className="page all-dashboards-and-big-project ops-dashboard" aria-labelledby={TITLE_ID}>
      {/* Always the header, even for a range that does not resolve: the filter lives in it, and a
          page that dropped it would leave the one control that can fix the range out of reach. */}
      <DashboardHeader
        titleId={TITLE_ID}
        title="טיקטים"
        lead="ניתוח ומעקב אחר טיקטים, זמני תגובה וטיפול בצוותי הענן"
        source="tickets"
        teamSource="incidents"
        team={team}
        onTeam={setTeam}
        baseUrl={baseUrl}
        impact={{
          options: TICKET_IMPACT_OPTIONS,
          selected: impact.selected,
          onChange: impact.setSelected,
        }}
      />

      {rangeError ? null : (
        <>
          <StatusRail
            kind="tickets"
            board={board.data}
            isPending={board.isPending}
            isError={board.isError}
            onRetry={() => void board.refetch()}
          />

          {/* First in the document is the right-hand card on an RTL page, as the design has it. */}
          <div className="ops-grid">
            <ChartTableCard
              title="משך טיפול ממוצע לפי צוות"
              subtitle="משך הזמן הממוצע מרגע פתיחת הטיקט ועד לסגירתו, בטיקטים שנפתחו בטווח ונסגרו."
              icon={<BarsIcon className="panel__mark" />}
              isPending={handling.isPending}
              isError={handling.isError}
              onRetry={() => void handling.refetch()}
              isEmpty={(handling.data?.measured_count ?? 0) === 0}
              emptyMessage={handlingEmpty(handling.data)}
              chart={<HandlingChart data={handling.data} />}
              tableTitle="טיקטים עם משך הטיפול הארוך ביותר"
              table={
                <RankingTable
                  rows={handling.data?.records ?? []}
                  columns={handlingColumns}
                  caption="טיקטים עם משך הטיפול הארוך ביותר"
                />
              }
            />

            <ChartTableCard
              title="זמן תגובה ראשון ממוצע לפי צוות"
              subtitle="משך הזמן הממוצע מרגע פתיחת הטיקט ועד לתגובה הראשונה של נציג, בטיקטים שנפתחו בטווח."
              icon={<ClockIcon className="panel__mark" />}
              isPending={firstResponse.isPending}
              isError={firstResponse.isError}
              onRetry={() => void firstResponse.refetch()}
              isEmpty={(firstResponse.data?.measured_count ?? 0) === 0}
              emptyMessage={firstResponseEmpty(firstResponse.data)}
              chart={<FirstResponseChart data={firstResponse.data} />}
              tableTitle="טיקטים עם זמן תגובה ראשון הארוך ביותר"
              table={
                <RankingTable
                  rows={firstResponse.data?.records ?? []}
                  columns={responseColumns}
                  caption="טיקטים עם זמן תגובה ראשון הארוך ביותר"
                />
              }
            />
          </div>

          <ChartPanel
            title="False Urgent לפי צוות"
            subtitle="אחוז הטיקטים שנפתחו כ-Urgent אך לא היו דחופים בפועל."
            icon={<BarsIcon className="panel__mark" />}
            isLoading={false}
            isError={false}
            isEmpty={false}
          >
            <p className="panel__state ops-unavailable" role="note">
              הנתון אינו זמין: ב-ServiceNow לא מוגדר כלל סמכותי לקביעה אילו טיקטים שסומנו כדחופים לא
              היו דחופים בפועל, ו-CloudVision אינו מנחש אותו. כשהכלל יוגדר, הוא יוצג כאן.
            </p>
          </ChartPanel>
        </>
      )}
    </main>
  );
}

function Coverage({ data, of }: { data: DurationResponse; of: string }) {
  return (
    <p className="ops-coverage">{`${data.measured_count} מתוך ${data.population_count} ${of} נמדדו.`}</p>
  );
}

function HandlingChart({ data }: { data: DurationResponse | undefined }) {
  if (!data) return null;
  const { bars, axis } = durationBars(data.teams);
  return (
    <>
      <HorizontalBars bars={bars} name="משך טיפול ממוצע" caption={`משך טיפול ממוצע (${axis})`} />
      <Coverage data={data} of="הטיקטים הסגורים שנפתחו בטווח" />
    </>
  );
}

function FirstResponseChart({ data }: { data: DurationResponse | undefined }) {
  if (!data) return null;
  const { bars, axis } = durationBars(data.teams);
  return (
    <>
      <HorizontalBars
        bars={bars}
        name="זמן תגובה ראשון ממוצע"
        caption={`זמן תגובה ראשון ממוצע (${axis})`}
      />
      <Coverage data={data} of="הטיקטים שנפתחו בטווח" />
    </>
  );
}

function handlingEmpty(data: DurationResponse | undefined): string {
  if (!data || data.population_count === 0) return "אין טיקטים סגורים שנפתחו בטווח שנבחר.";
  return `ל-${data.population_count} הטיקטים הסגורים אין מועד סגירה במקור, ולכן אין משך טיפול למדוד.`;
}

function firstResponseEmpty(data: DurationResponse | undefined): string {
  if (!data || data.population_count === 0) return "לא נפתחו טיקטים בטווח שנבחר.";
  return `לא נמצאה תגובה ראשונה באף אחד מ-${data.population_count} הטיקטים שנפתחו בטווח.`;
}
