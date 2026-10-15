import { useState } from "react";

import { useBoard, useTicketDuration } from "@/api/dashboards";
import { useUiConfig } from "@/api/uiConfig";
import { ClockIcon } from "@/features/changes/icons";
import { HorizontalBars } from "@/features/dashboards/charts";
import { ChartTableCard } from "@/features/dashboards/ChartTableCard";
import { TICKET_IMPACT_LEVELS, TICKET_IMPACT_OPTIONS } from "@/features/dashboards/constants";
import { DashboardHeader } from "@/features/dashboards/DashboardHeader";
import { useDashboardUrl } from "@/features/dashboards/useDashboardUrl";
import { useRangeParam } from "@/features/dashboards/useRangeParam";
import { durationBars } from "@/features/dashboards/durations";
import { formatShortStamp, formatTableDuration } from "@/features/dashboards/format";
import { RecordDetailDialog } from "@/features/dashboards/RecordDetail";
import { FalseUrgentCard } from "@/features/dashboards/FalseUrgentCard";
import { ImpactPill } from "@/features/dashboards/Pills";
import { TICKET_STAGE_DIALOG } from "@/features/dashboards/recordsDialogParams";
import { useRecordsDialog } from "@/features/dashboards/useRecordsDialog";
import { useUrlRecordsDialog } from "@/features/dashboards/useUrlRecordsDialog";
import { BarRecordsDialog, StatusRecordsDialog } from "@/features/dashboards/RecordsDialogs";
import { RankingTable, type RankingColumn } from "@/features/dashboards/RankingTable";
import { StatusRail } from "@/features/dashboards/StatusRail";
import { useImpactParam } from "@/features/dashboards/useImpactParam";
import { RecordNumber } from "@/features/statistics/panels";
import { buildStatisticsRecordUrl } from "@/features/statistics/serviceNowTables";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import { resolveTeamLabel } from "@/features/teams/identity";
import type { DurationRecord, DurationResponse, StageKey, TeamDuration } from "@/types/dashboards";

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
 * The False Urgent card counts the tickets that carry a particular SLA and are not marked Urgent -
 * the report the owner keeps in ServiceNow - and says so plainly when it cannot be computed (no
 * date configured, the SLA not found) or is only partly known. Every shape of the rail, and every
 * bar of that card, opens the list of the tickets it counts.
 */

const TITLE_ID = "incidents-title";

export function IncidentsPage() {
  const rangeState = useRangeParam();
  const { range, error: rangeError } = rangeState;
  const { team, setTeam } = useTeamParam();
  const impact = useImpactParam(TICKET_IMPACT_LEVELS);
  useDashboardUrl({ impactLevels: TICKET_IMPACT_LEVELS });
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const timezone = range?.timezone ?? "";
  const dialog = useUrlRecordsDialog<StageKey>(TICKET_STAGE_DIALOG);
  const barDialog = useRecordsDialog<BarSelection>();
  const [detail, setDetail] = useState<{ sysId: string; number: string | null } | null>(null);
  const openRow = (record: DurationRecord) =>
    setDetail({ sysId: record.sys_id, number: record.number });
  const openBar =
    (panelName: string, title: string, teams: readonly TeamDuration[]) => (index: number) => {
      const bar = teams[index];
      if (!bar) return;
      barDialog.open({
        params: { panel: panelName, group: bar.team_id ?? "none" },
        title: `${title} · ${bar.team_id === null ? "ללא צוות משויך" : resolveTeamLabel(bar)}`,
        header: title,
      });
    };

  const board = useBoard("incidents", range, team, impact.query);
  const firstResponse = useTicketDuration("first-response", range, team, impact.query);
  const handling = useTicketDuration("handling-duration", range, team, impact.query);

  const recordLink = (record: DurationRecord) => (
    <RecordNumber
      number={record.number ?? record.sys_id}
      href={buildStatisticsRecordUrl(baseUrl, "tickets", record.sys_id)}
    />
  );

  const columns = (durationHeader: string, coloured = false): RankingColumn<DurationRecord>[] => [
    { key: "number", header: "מספר", width: "11%", cell: recordLink },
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
    {
      key: "service",
      header: "שירות",
      width: "13%",
      cell: (record) => (
        <span className="ops-clip" dir="auto">
          {record.service ?? "—"}
        </span>
      ),
      title: (record) => record.service,
    },
    {
      key: "project",
      header: "פרויקט",
      width: "18%",
      cell: (record) => (
        <span className="ops-clip" dir="auto">
          {record.project ?? "—"}
        </span>
      ),
      title: (record) => record.project,
    },
    {
      key: "impact",
      header: "SLA",
      width: "8%",
      cell: (record) => <ImpactPill impact={record.impact} label={record.impact_label} />,
    },
    {
      key: "duration",
      header: durationHeader,
      width: "12%",
      cell: (record) => (
        // The first answer is read against the ticket's SLA: green within it, yellow past its first
        // line, red past its second. The handling time has no such rule and stays plain.
        <bdi
          className={coloured ? "ops-sla-value" : undefined}
          data-state={coloured ? (record.sla_state ?? "none") : undefined}
        >
          {formatTableDuration(record.duration_seconds)}
        </bdi>
      ),
    },
    {
      key: "created",
      header: "נוצר בתאריך",
      width: "13%",
      cell: (record) => <bdi>{formatShortStamp(record.opened_at, timezone)}</bdi>,
    },
  ];

  const responseColumns = columns("זמן תגובה ראשוני", true);
  const handlingColumns = columns("משך טיפול כולל");

  return (
    <main className="page all-dashboards-and-big-project ops-dashboard" aria-labelledby={TITLE_ID}>
      {/* Always the header, even for a range that does not resolve: the filter lives in it, and a
          page that dropped it would leave the one control that can fix the range out of reach. */}
      <DashboardHeader
        titleId={TITLE_ID}
        title="טיקטים"
        lead="ניתוח ומעקב אחר טיקטים לצוותי הענן"
        source="tickets"
        rangeState={rangeState}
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
            onSelect={dialog.open}
          />

          {/* First in the document is the right-hand card on an RTL page, as the design has it. */}
          <div className="ops-grid">
            <ChartTableCard
              title="זמן טיפול ממוצע לפי צוות"
              subtitle="משך הזמן הממוצע מרגע פתיחת הטיקט ועד לסגירתו."
              icon={<ClockIcon className="panel__mark" />}
              isPending={handling.isPending}
              isError={handling.isError}
              onRetry={() => void handling.refetch()}
              isEmpty={(handling.data?.measured_count ?? 0) === 0}
              emptyMessage={handlingEmpty(handling.data)}
              chart={
                <HandlingChart
                  data={handling.data}
                  onSelect={openBar("handling", "משך טיפול", handling.data?.teams ?? [])}
                />
              }
              tableTitle="טיקטים עם זמן הטיפול הארוך ביותר"
              table={
                <RankingTable
                  rows={handling.data?.records ?? []}
                  columns={handlingColumns}
                  caption="טיקטים עם זמן הטיפול הארוך ביותר"
                  onRowClick={openRow}
                />
              }
            />

            <ChartTableCard
              title="זמן תגובה ראשוני ממוצע לפי צוות"
              subtitle="משך הזמן הממוצע מרגע פתיחת הטיקט ועד לתגובה הראשונה של הצוות."
              icon={<ClockIcon className="panel__mark" />}
              isPending={firstResponse.isPending}
              isError={firstResponse.isError}
              onRetry={() => void firstResponse.refetch()}
              isEmpty={(firstResponse.data?.measured_count ?? 0) === 0}
              emptyMessage={firstResponseEmpty(firstResponse.data)}
              chart={
                <FirstResponseChart
                  data={firstResponse.data}
                  onSelect={openBar(
                    "first_response",
                    "זמן תגובה ראשוני",
                    firstResponse.data?.teams ?? [],
                  )}
                />
              }
              tableTitle="טיקטים עם זמן תגובה ראשוני הארוך ביותר"
              table={
                <RankingTable
                  rows={firstResponse.data?.records ?? []}
                  columns={responseColumns}
                  caption="טיקטים עם זמן תגובה ראשוני הארוך ביותר"
                  onRowClick={openRow}
                />
              }
            />
          </div>

          <FalseUrgentCard range={range} team={team} impacts={impact.query} baseUrl={baseUrl} />

          {dialog.selected ? (
            <StatusRecordsDialog
              page="incidents"
              stage={dialog.selected}
              board={board.data}
              offset={dialog.offset}
              onOffset={dialog.setOffset}
              onClose={dialog.close}
              range={range}
              team={team}
              impacts={impact.query}
              baseUrl={baseUrl}
              showImpact
              noun="טיקטים"
            />
          ) : null}

          {barDialog.selected ? (
            <BarRecordsDialog
              page="incidents"
              params={barDialog.selected.params}
              title={barDialog.selected.title}
              noun="טיקטים"
              measureHeader={barDialog.selected.header}
              offset={barDialog.offset}
              onOffset={barDialog.setOffset}
              onClose={barDialog.close}
              range={range}
              team={team}
              impacts={impact.query}
              baseUrl={baseUrl}
              showImpact
            />
          ) : null}

          {detail ? (
            <RecordDetailDialog
              page="incidents"
              sysId={detail.sysId}
              number={detail.number}
              onClose={() => setDetail(null)}
              timezone={timezone}
              recordUrl={(sysId) => buildStatisticsRecordUrl(baseUrl, "tickets", sysId)}
            />
          ) : null}
        </>
      )}
    </main>
  );
}

/** What a clicked bar opens: the panel and the team, in the endpoint's words. */
interface BarSelection {
  params: Record<string, string>;
  title: string;
  header: string;
}

function HandlingChart({
  data,
  onSelect,
}: {
  data: DurationResponse | undefined;
  onSelect: (index: number) => void;
}) {
  if (!data) return null;
  const { bars, axis } = durationBars(data.teams, true);
  return (
    <>
      <HorizontalBars
        bars={bars}
        name="זמן טיפול ממוצע"
        caption={`זמן טיפול ממוצע (${axis})`}
        onSelect={onSelect}
      />
    </>
  );
}

function FirstResponseChart({
  data,
  onSelect,
}: {
  data: DurationResponse | undefined;
  onSelect: (index: number) => void;
}) {
  if (!data) return null;
  const { bars, axis } = durationBars(data.teams, true);
  return (
    <>
      <HorizontalBars
        bars={bars}
        name="זמן תגובה ראשוני ממוצע"
        caption={`זמן תגובה ראשוני ממוצע (${axis})`}
        onSelect={onSelect}
      />
    </>
  );
}

function handlingEmpty(data: DurationResponse | undefined): string {
  if (!data || data.population_count === 0) return "אין טיקטים סגורים בטווח שנבחר.";
  if (data.population_count === 1) {
    return "לטיקט הסגור היחיד אין מועד סגירה במקור, ולכן אין משך טיפול למדוד.";
  }
  return `ל-${data.population_count} הטיקטים הסגורים אין מועד סגירה במקור, ולכן אין משך טיפול למדוד.`;
}

function firstResponseEmpty(data: DurationResponse | undefined): string {
  if (!data || data.population_count === 0) return "לא נפתחו טיקטים בטווח שנבחר.";
  if (data.population_count === 1) return "לא נמצאה תגובת תומך בטיקט היחיד שנפתח בטווח.";
  return `לא נמצאה תגובת תומך באף אחד מ${data.population_count} הטיקטים שנפתחו בטווח.`;
}
