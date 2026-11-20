import { BidiText } from "@/components/BidiText";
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
import { OpenRecordDialog } from "@/features/dashboards/OpenRecordDialog";
import { useOpenRecord } from "@/features/dashboards/useOpenRecord";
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
import type {
  DurationRecord,
  DurationResponse,
  FirstResponseBasis,
  StageKey,
  TeamDuration,
} from "@/types/dashboards";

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
 * current-state distribution read from the instance's `state`, not a pipeline - a ticket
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
  // A row opens the ticket in full, and the address becomes the ticket's: `?incident=<sys_id>`.
  const openRecord = useOpenRecord();
  const describeRecord = (record: DurationRecord) => ({
    number: record.number,
    title: record.short_description,
  });
  const openRow = (record: DurationRecord) =>
    openRecord.open("incident", record.sys_id, {
      number: record.number,
      title: record.short_description,
    });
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
      header: "שם טיקט",
      align: "start",
      cell: (record) => <BidiText className="ops-clip">{record.short_description ?? "—"}</BidiText>,
      title: (record) => record.short_description,
    },
    {
      key: "service",
      header: "שירות",
      width: "13%",
      cell: (record) => <BidiText className="ops-clip">{record.service ?? "—"}</BidiText>,
      title: (record) => record.service,
    },
    {
      key: "project",
      header: "פרויקט",
      width: "18%",
      cell: (record) => <BidiText className="ops-clip">{record.project ?? "—"}</BidiText>,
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
      header: "נפתחה בתאריך",
      width: "13%",
      cell: (record) => <bdi>{formatShortStamp(record.opened_at, timezone)}</bdi>,
    },
  ];

  const responseColumns = columns("זמן תגובה ראשוני", true);
  const handlingColumns = columns("זמן טיפול סהכ");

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
              // Handling time is a closed ticket's: every ticket in this card is closed.
              status={{ label: "נסגרו", tone: "green" }}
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
                  stepping={{ kind: "incident", describe: describeRecord }}
                />
              }
            />

            <ChartTableCard
              title="זמן תגובה ראשוני ממוצע לפי צוות"
              subtitle="משך הזמן הממוצע מרגע פתיחת הטיקט ועד לתגובה הראשונה של הצוות."
              icon={<ClockIcon className="panel__mark" />}
              // A first answer is read for a ticket in any stage: the card is not narrowed by one.
              status={{ label: "כל הסטטוסים", tone: "gray" }}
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
                  stepping={{ kind: "incident", describe: describeRecord }}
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
        </>
      )}

      {/* The ticket the address names, whatever the range: a link to a ticket opens it. */}
      <OpenRecordDialog kinds={["incident"]} />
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
      <FirstResponseBasisNote basis={data.basis ?? null} />
    </>
  );
}

/**
 * Where the figure comes from, said once under the chart: the instance's own time, the end of the
 * ticket's first SLA cycle, the Urgent tickets read from their journal, the Urgent tickets still
 * waiting, and the tickets with no measurement at all. A part that is zero is not mentioned.
 */
function FirstResponseBasisNote({ basis }: { basis: FirstResponseBasis | null }) {
  if (!basis) return null;
  const parts: string[] = [];
  if (basis.instance_recorded > 0) {
    parts.push(
      `${basis.instance_recorded} טיקטים נמדדו לפי מועד התגובה הראשונה שנרשם ב-ServiceNow`,
    );
  }
  if (basis.sla_recorded > 0) {
    parts.push(`${basis.sla_recorded} טיקטים נמדדו לפי סיום מחזור ה-SLA הראשון של הטיקט`);
  }
  if (basis.journal_urgent > 0) {
    parts.push(
      `${basis.journal_urgent} טיקטי Urgent נמדדו לפי יומן הטיקט (נקרא פעם בשעה, ל-Urgent בלבד)`,
    );
  }
  if (basis.awaiting_urgent > 0) {
    parts.push(`${basis.awaiting_urgent} טיקטי Urgent עדיין ממתינים לתגובה ואינם נכללים בממוצע`);
  }
  if (basis.not_measured > 0) {
    parts.push(`ל-${basis.not_measured} טיקטים אין מדידת תגובה ראשונה`);
  }
  if (basis.unverified_journal > 0) {
    // A stored journal result that is not counted: said apart so it is not mistaken for "no data".
    parts.push(
      `מתוכם ${basis.unverified_journal} עם תוצאת יומן שאינה מאומתת ולכן לא נכללה (היא נקראת מחדש)`,
    );
  }
  if (basis.negative_interval > 0) {
    parts.push(`${basis.negative_interval} טיקטים עם תגובה מוקדמת מהפתיחה (חריגת נתונים) לא נכללו`);
  }
  if (parts.length === 0) return null;
  return (
    <p className="chart__caption" role="note">
      {parts.join(". ")}.
    </p>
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
