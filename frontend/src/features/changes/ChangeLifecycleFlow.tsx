import { useChangeLifecycle } from "@/api/changeDashboard";
import { useUiConfig } from "@/api/uiConfig";
import { useRecordsDialog } from "@/features/dashboards/useRecordsDialog";
import { LifecycleRecordsDialog } from "@/features/dashboards/RecordsDialogs";
import { LifecycleStrip, type LifecycleStage } from "@/features/statistics/LifecycleStrip";

import type { ChangeFilters } from "./useChangeFilters";

/**
 * The lifecycle strip: how many activities sit at each stage.
 *
 * Four interlocking chevrons and a circle, running right to left. The page is
 * RTL and so is the process: the reference starts at `נפתח` on the right and
 * ends at the terminal circle on the left, and each chevron points the way the
 * reader is already moving. An earlier version ran the strip left to right,
 * which put the first stage where a Hebrew reader finishes.
 *
 * Deliberately not completed-only. Counting the stages that are *not* finished
 * is the entire purpose, and the backend applies its own predicate for this
 * endpoint - the planned start, which is the date an unfinished activity
 * actually has.
 *
 * Canceled is absent. It is an exit from the path rather than a stage on it,
 * and drawing it as a sixth shape would suggest activities pass through it.
 *
 * A shape that counts something is a button: it opens the list of those activities, ten to a page,
 * filtered exactly as the strip was. (It used to be a link to the same list in ServiceNow; each
 * activity in the dialog still links there.) A shape that counts none is plain.
 */

/**
 * The card's heading.
 *
 * Deliberately empty: the strip's five labelled stages say what the card is,
 * and the section already carries `מצב הפעילויות` as its accessible name. An
 * empty string here means *no heading element*, not an empty one - an unnamed
 * `<h2>` is a stop on the heading tour that announces nothing.
 */
export const LIFECYCLE_TITLE = "";

/** The strip's stages, in the order they are drawn: right to left. */
const SEQUENCE = [
  // The parenthetical gloss is gone and the footnote is singular, both to
  // the Phase 15.6 contract. "(חדשות)" said nothing the count and the label
  // did not already say, and it read as a second status beside "נפתח".
  { uState: -5, label: "נפתח", tone: "open", footnote: "לא הועבר למנכ״ל" },
  { uState: -2, label: "ממתין לאישור", tone: "approve" },
  { uState: -3, label: "ממתין לביצוע", tone: "execute" },
  { uState: -1, label: "בביצוע", tone: "progress" },
  { uState: 3, label: 'סה"כ הסתיימו', tone: "done", terminal: true },
] as const;

export function ChangeLifecycleFlow({ filters }: { filters: ChangeFilters }) {
  const lifecycle = useChangeLifecycle(filters.range, filters.team);
  const { data: config } = useUiConfig();

  const dialog = useRecordsDialog<number>();

  const counts = new Map(
    (lifecycle.data?.statuses ?? []).map((status) => [status.u_state, status.count]),
  );

  const stages: LifecycleStage[] = SEQUENCE.map((stage) => {
    const count = counts.get(stage.uState) ?? 0;
    return {
      key: String(stage.uState),
      label: stage.label,
      count,
      tone: stage.tone,
      footnote: "footnote" in stage ? stage.footnote : undefined,
      terminal: "terminal" in stage && stage.terminal,
      dataState: stage.uState,
      ...(count > 0
        ? {
            onSelect: () => dialog.open(stage.uState),
            selectLabel: `${stage.label}: ${count} פעילויות. פתיחת הרשימה`,
          }
        : {}),
    };
  });

  const selected = SEQUENCE.find((stage) => stage.uState === dialog.selected);

  return (
    <>
      <LifecycleStrip
        label="מצב הפעילויות"
        title={LIFECYCLE_TITLE || undefined}
        stages={stages}
        isError={lifecycle.isError}
        errorMessage="לא ניתן לטעון את מצב הפעילויות."
      />
      {selected ? (
        <LifecycleRecordsDialog
          uState={selected.uState}
          label={selected.label}
          offset={dialog.offset}
          onOffset={dialog.setOffset}
          onClose={dialog.close}
          range={filters.range}
          team={filters.team}
          baseUrl={config?.servicenow_base_url ?? null}
        />
      ) : null}
    </>
  );
}
