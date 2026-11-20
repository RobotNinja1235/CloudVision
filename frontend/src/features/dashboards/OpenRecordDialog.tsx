import { useEffect } from "react";

import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { markReturnToDialog } from "@/components/dialogReturn";
import { ActivityDialog } from "@/features/coordination/ActivityDialog";
import {
  buildStatisticsRecordUrl,
  type StatisticsSource,
} from "@/features/statistics/serviceNowTables";

import { RecordDetailDialog } from "./RecordDetail";
import { pageOfKind, type RecordKind } from "./recordParams";
import { useOpenRecordLists } from "./recordListRegistry";
import { setRecordPaging, useRecordStepper } from "./recordSequence";
import { useOpenRecord } from "./useOpenRecord";

/**
 * The dialog of the record the address names: a ticket's, a request's, a problem's or an activity's
 * details, over whatever page is behind it.
 *
 * It draws the record only if it is of one of `kinds` - what the page (or the shell) is for - and
 * only if no list of records is open: a list shows the record a row opens in its own place, with a
 * way back, and calls this with `inList` to do so. Nothing is held in the component: the record is
 * the address, so opening, leaving, Back and Forward and a link all do the same thing.
 *
 * The way out depends on how the reader came. From a list: "back to the list" (Back), and closing
 * the dialog closes the list too. From another record (a problem's precedent): "back" is that
 * record. From a row of the page or a link: the close button.
 */

const SOURCE_OF_KIND: Partial<Record<RecordKind, StatisticsSource>> = {
  incident: "tickets",
  request: "requests",
  problem: "problems",
};

export function OpenRecordDialog({
  kinds,
  inList = false,
  onCloseAll,
  approval = false,
}: {
  /** The kinds of record this place draws. */
  kinds: readonly RecordKind[];
  /** Drawn by a list in the list's place: the list is open, so this is not suppressed. */
  inList?: boolean;
  /** Closes the list too, for a dialog opened from one. */
  onCloseAll?: () => void;
  /** An activity's meeting approval, where it is decided (the coordination page): not here. */
  approval?: boolean;
}) {
  const open = useOpenRecord();
  const lists = useOpenRecordLists();
  const { data: config } = useUiConfig();
  const { record } = open;
  // The list the record was opened from, if it is still there: the arrows step through it.
  const stepper = useRecordStepper(record?.kind ?? null, record?.sysId ?? null);
  // With no record open nothing is being stepped through: the next dialog opens the way it always does.
  useEffect(() => {
    if (!record) setRecordPaging(false);
  }, [record]);
  if (!record || !kinds.includes(record.kind)) return null;
  // A list is open and draws the record itself.
  if (!inList && lists > 0) return null;

  const timezone = config?.timezone ?? FALLBACK_TIMEZONE;
  const baseUrl = config?.servicenow_base_url ?? null;
  const close = inList
    ? () => {
        open.clear();
        onCloseAll?.();
      }
    : open.close;
  // Back is the way to what came before: another record, else the list the record was opened from. The
  // dialog it returns to is put back where it was, without the entrance a dialog opened afresh makes.
  const back =
    open.fromRecord || inList
      ? () => {
          markReturnToDialog();
          open.close();
        }
      : undefined;

  if (record.kind === "activity") {
    return (
      <ActivityDialog
        key={record.sysId}
        sysId={record.sysId}
        timeZone={timezone}
        serviceNowBaseUrl={baseUrl}
        fallbackTitle={open.title}
        onClose={close}
        onBack={back ?? null}
        onOpenActivity={(sysId) => open.open("activity", sysId, { from: "record" })}
        stepper={stepper}
        stepLabels={{ previous: "הפעילות הקודמת ברשימה", next: "הפעילות הבאה ברשימה" }}
        approval={approval}
      />
    );
  }

  const page = pageOfKind(record.kind);
  const source = SOURCE_OF_KIND[record.kind];
  if (!page || !source) return null;
  return (
    <RecordDetailDialog
      page={page}
      sysId={record.sysId}
      number={open.number}
      onClose={close}
      onBack={back}
      backLabel={open.fromRecord ? "חזרה לרשומה הקודמת" : undefined}
      timezone={timezone}
      recordUrl={(sysId) => buildStatisticsRecordUrl(baseUrl, source, sysId)}
      onOpenRecord={(sysId, number) => open.open(record.kind, sysId, { number, from: "record" })}
      stepper={stepper}
    />
  );
}
