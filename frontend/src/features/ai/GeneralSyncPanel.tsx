import type { GeneralSync, GeneralSyncState, GeneralTableStatus } from "@/types/sessions";

import { RUN_COMMAND, STATE_TEXT, STATE_TONE, TABLE_STATUS } from "./generalSyncWords";

/**
 * The general sync - the system's first sync - as a category of the requests window (2026-11-10).
 *
 * The hourly sync reads what changed since a position and cannot begin on an empty database, so the
 * system starts with one pass: every record created in the last twelve months of every table it
 * reads, once, in pages. This is what that pass did - its window, where the hourly sync took over, and
 * for each table the last request it sent and how far the table came - read from the database, like
 * the hourly category beside it. Nothing here asks the instance.
 */

/** The mark of a table's state: the same chip an answer's status is drawn in. */
export function StatusChip({ status }: { status: GeneralTableStatus }) {
  const { label, tone } = TABLE_STATUS[status];
  return <span className={`sn-query__chip sn-query__chip--${tone}`}>{label}</span>;
}

/** The line above the tables: the window the pass read, when it ended, and where the hourly sync took over. */
export function GeneralSyncSummary({
  general,
  format,
}: {
  general: GeneralSync | null | undefined;
  /** A time as the window writes it ("10.11.2026 14:03"), or null for a time that is not known. */
  format: (value: string | null) => string | null;
}) {
  const state: GeneralSyncState = general?.state ?? "not_run";
  const range =
    general?.window_from && general.anchor_at
      ? `${format(general.window_from)} עד ${format(general.anchor_at)}`
      : null;
  return (
    <section className="sn-general" data-state={state} aria-label="הסנכרון הכללי">
      <p className="sn-general__lead">
        <span className={`sn-query__chip sn-query__chip--${STATE_TONE[state]}`}>
          {STATE_TEXT[state]}
        </span>
        <span>
          הסנכרון הכללי הוא הסנכרון הראשון של המערכת: כל רשומה שנוצרה
          {general?.months ? ` ב-${general.months} החודשים האחרונים` : " ב-12 החודשים האחרונים"},
          פעם אחת, ואחריו הסנכרון השעתי ממשיך.
        </span>
      </p>
      {state === "not_run" ? (
        <>
          <p className="sn-general__note">
            הוא עוד לא הורץ במסד הזה. מסד שנטען כבר בדרך אחרת לא צריך אותו.
            {general?.waiting ? " עד שירוץ, הסבבים השעתיים ממתינים לו." : ""}
          </p>
          <p className="sn-general__note">
            להרצה: <code dir="ltr">{RUN_COMMAND}</code>
          </p>
        </>
      ) : (
        <ul className="sn-general__facts">
          {range ? (
            <li>
              <span className="sn-general__label">טווח</span>
              <span>{range}, לפי תאריך היצירה של הרשומה.</span>
            </li>
          ) : null}
          {general?.started_at ? (
            <li>
              <span className="sn-general__label">התחיל</span>
              <span>{format(general.started_at)}</span>
            </li>
          ) : null}
          {general?.finished_at ? (
            <li>
              <span className="sn-general__label">הסתיים</span>
              <span>{format(general.finished_at)}</span>
            </li>
          ) : null}
          {general?.handover_at ? (
            <li>
              <span className="sn-general__label">הסנכרון השעתי ממשיך מ</span>
              <span>
                {format(general.handover_at)} - רגע הקריאה, ולא רגע הסיום, כדי שעדכון שהגיע תוך כדי
                הקריאה לא יאבד.
              </span>
            </li>
          ) : null}
          {general?.note ? (
            <li>
              <span className="sn-general__label">הערה</span>
              <span>{general.note}</span>
            </li>
          ) : null}
        </ul>
      )}
      {state === "running" ? (
        <p className="sn-general__note">הסבבים השעתיים ממתינים עד שהסנכרון הכללי יסתיים.</p>
      ) : null}
      {state === "partial" || state === "failed" ? (
        <p className="sn-general__note">
          כדי להמשיך מהמקום שבו נעצר: <code dir="ltr">{RUN_COMMAND}</code>
        </p>
      ) : null}
    </section>
  );
}
