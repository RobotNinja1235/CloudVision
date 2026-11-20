import { useFalseUrgent } from "@/api/dashboards";
import { BarsIcon } from "@/features/changes/icons";
import { ChartPanel } from "@/features/statistics/panels";
import { resolveTeamLabel } from "@/features/teams/identity";
import type { FalseUrgentResponse } from "@/types/dashboards";
import type { ResolvedTimeRange } from "@/types/timeRange";

import { HorizontalBars } from "./charts";
import { FALSE_URGENT_DIALOG } from "./recordsDialogParams";
import { useUrlRecordsDialog } from "./useUrlRecordsDialog";
import { FalseUrgentRecordsDialog } from "./RecordsDialogs";

/**
 * The False Urgent card: tickets that carry a particular SLA and whose Impact is not Urgent, by
 * team - the report the owner keeps in ServiceNow, reproduced from the mirrored data.
 *
 * It says what it knows. The figure can be *unavailable* (the SLA definition was not read yet or
 * not found, or two definitions share the name and a name cannot tell them apart), *partial* (the SLAs of some tickets have not been read yet,
 * and the card says how many of how many) or *complete*. Zero is only ever a computed zero - every
 * ticket read, none matching - and is worded as one; it is never what an unreadable figure shows.
 *
 * A bar is a button: it opens the list of that team's tickets, by the same predicate that counted
 * it, so the list and the bar always agree.
 *
 * The environment is an AND on the report: a ticket in Production is not a false urgent, and one
 * whose environment is empty or not a listed code is *unknown* - counted apart and said, never
 * added to the bars. The card does not hide an Urgent ticket and does not change its Impact.
 */

/** The bar of the tickets nobody was assigned to, as the owner's report names it. */
const NO_TEAM = "ללא צוות משויך";

function teamName(item: FalseUrgentResponse["teams"][number]): string {
  return item.team_id === null ? NO_TEAM : resolveTeamLabel(item);
}

const REASONS: Record<string, (data: FalseUrgentResponse) => string> = {
  sla_data_not_read: () =>
    "הנתון אינו זמין: הגדרות ה-SLA עדיין לא נקראו מ-ServiceNow. הן נקראות בסבב הסנכרון הבא.",
  sla_definition_not_found: (data) =>
    data.sla_sys_id
      ? `הנתון אינו זמין: לא נמצאה ב-ServiceNow הגדרת SLA עם המזהה ${data.sla_sys_id}.`
      : `הנתון אינו זמין: לא נמצאה ב-ServiceNow הגדרת SLA בשם "${data.sla_name}".`,
  sla_definition_ambiguous: (data) =>
    `הנתון אינו זמין: נמצאו ${data.definition_count} הגדרות SLA בשם "${data.sla_name}", ושם אינו מספיק כדי לדעת על איזו מהן הדוח מדבר. אפשר לקבוע את ההגדרה לפי המזהה שלה (FALSE_URGENT_SLA_SYS_ID).`,
  sla_read_failed: () =>
    "הנתון אינו זמין: הקריאה של הגדרות ה-SLA מ-ServiceNow נכשלה (תקלת תקשורת או שהשרת אינו זמין). היא תנוסה שוב בסבב הבא.",
  sla_read_forbidden: () =>
    "הנתון אינו זמין: למשתמש האינטגרציה אין הרשאת קריאה לטבלאות ה-SLA ב-ServiceNow (contract_sla ו-task_sla).",
  sla_source_off: () =>
    "הנתון אינו זמין: משיכת task_sla כבויה (בוטלה), והכרטיס נשען עליה. עד שתוחזר אין נתוני SLA חדשים.",
};

/** What the card says about how much of the population it could judge. */
function coverageNote(data: FalseUrgentResponse): string {
  const lines: string[] = [];
  if (data.status === "partial" && data.reason !== "environment_unknown") {
    lines.push(
      data.reason === "sla_source_off"
        ? `הנתון חלקי: משיכת task_sla כבויה, ולכן ה-SLA של ${data.population_count - data.checked_count} מתוך ${data.population_count} הטיקטים בטווח לא נבדק.`
        : `הנתון חלקי: ה-SLA של ${data.checked_count} מתוך ${data.population_count} הטיקטים בטווח נקראו עד כה, והיתר ייקראו בסבבים הבאים.`,
    );
  }
  if (data.environment_unknown_count > 0) {
    lines.push(
      data.unknown_counted
        ? ``
        : `${data.environment_unknown_count} טיקטים עומדים בתנאי הבסיס אך הסביבה שלהם ריקה או לא מוכרת, ולכן אינם נספרים כ-False Urgent.`,
    );
  }
  if (data.production_excluded_count > 0) {
    lines.push(`${data.production_excluded_count} טיקטים בסביבת Production אינם נספרים.`);
  }
  return lines.join(" ");
}

export function FalseUrgentCard({
  range,
  team,
  impacts,
  baseUrl,
}: {
  range: ResolvedTimeRange | null;
  team: string | null;
  impacts: readonly string[];
  baseUrl: string | null;
}) {
  const query = useFalseUrgent(range, team, impacts);
  const data = query.data;
  const dialog = useUrlRecordsDialog<string>(FALSE_URGENT_DIALOG);

  const unavailable = data?.status === "unavailable";
  const bars = (data?.teams ?? []).map((item) => ({
    label: teamName(item),
    value: item.count,
    text: String(item.count),
  }));
  // The bar's name comes from the figures, so a link opened before they arrive shows the group.
  const dialogTeam = dialog.selected
    ? (data?.teams
        .filter((item) => (item.team_id ?? "none") === dialog.selected)
        .map(teamName)[0] ?? null)
    : null;
  const empty = data?.status === "available" && data.teams.length === 0;

  return (
    <ChartPanel
      title="כמות False Urgent לפי צוות"
      subtitle={`טיקטים שדווחו בהתחלה כUrgent ולבסוף התברר שאינם.`}
      icon={<BarsIcon className="panel__mark" />}
      // The state of a ticket does not narrow this card: it counts them whatever stage they are in.
      status={{ label: "כל הסטטוסים", tone: "gray" }}
      isLoading={query.isPending}
      isError={query.isError}
      onRetry={() => void query.refetch()}
      isEmpty={false}
    >
      {data && unavailable ? (
        <p className="panel__state ops-unavailable" role="note">
          {(REASONS[data.reason ?? ""] ?? (() => "הנתון אינו זמין כרגע."))(data)}
        </p>
      ) : null}

      {data && unavailable && data.similar_definitions.length > 0 ? (
        <p className="panel__state ops-unavailable" role="note">
          {"הגדרות בשמות דומים שנמצאו (לא נבחרו אוטומטית): "}
          {data.similar_definitions
            .map((item) => `${item.name ?? "ללא שם"} (${item.sys_id})`)
            .join(", ")}
        </p>
      ) : null}

      {data && empty ? (
        <p className="panel__state" role="note">
          {data.population_count === 0
            ? "לא נוצרו בטווח שנבחר טיקטים מסוג Urgent."
            : data.population_count === 1
              ? "הטיקט היחיד שקיים בטווח נבדק והוא לא False Urgent."
              : `${data.population_count} הטיקטים נבדקו ואף אחד לא False Urgent.`}
        </p>
      ) : null}

      {data && !unavailable && !empty ? (
        <>
          <HorizontalBars
            bars={bars}
            name="False Urgent"
            caption="מספר טיקטים"
            onSelect={(index) => {
              const item = data.teams[index];
              if (item) {
                dialog.open(item.team_id ?? "none");
              }
            }}
          />
          <p className="ops-coverage">{coverageNote(data)}</p>
        </>
      ) : null}

      {dialog.selected ? (
        <FalseUrgentRecordsDialog
          group={dialog.selected}
          teamName={dialogTeam}
          offset={dialog.offset}
          onOffset={dialog.setOffset}
          onClose={dialog.close}
          range={range}
          team={team}
          impacts={impacts}
          baseUrl={baseUrl}
        />
      ) : null}
    </ChartPanel>
  );
}
