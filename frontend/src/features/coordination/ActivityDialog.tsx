import { useId } from "react";

import { useActivityRecord } from "@/api/coordination";
import { ModalDialog } from "@/components/ModalDialog";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type { RecordForm } from "@/types/coordination";

import { ApprovalChip, ApprovalControls } from "./ApprovalStamp";
import { RecordFields } from "./RecordFields";
import { RecordFiles } from "./RecordFiles";
import { RelatedPanel } from "./RelatedPanel";
import { fieldsFromSummary, stateTone } from "./fieldLayout";
import { useShowFieldNames } from "./fieldNames";
import { formatInstant } from "./text";

/**
 * The record behind a card, in a centred modal over the board.
 *
 * The board stays exactly as it was underneath - range, selection and scroll -
 * because the meeting returns to it the moment this closes.
 *
 * **It opens at once.** The page loads every activity's record in the background as
 * soon as a filter is chosen, so the click usually finds the record already in the
 * cache and draws all of it in the same frame. A record that is not there yet - the
 * click came first, or the load failed - is asked for on the spot; one that is a
 * little old is shown now and refreshed behind the reader's eyes.
 *
 * What a record shows is exactly what the owner named, in three parts, each with
 * its own state so one failing never blanks another:
 *
 * 1. the **form fields** - the eleven Change fields, read live from ServiceNow with
 *    the instance's own labels (the mirror's copy of nine of them stands in when
 *    ServiceNow cannot be read);
 * 2. the **files** - the Change's file columns and anything attached to it, opened
 *    through this server;
 * 3. the **six related tables**, each with its first rows already in hand.
 *
 * Above them, the one thing in here the meeting *does* - the approval controls, a
 * button's worth of the top corner - and the choice to show the real ServiceNow
 * field names. The approval is CloudVision's own record, never written to
 * ServiceNow.
 *
 * Source text is rendered as text. The server reduces any markup to plain text
 * before it gets here, and nothing is inserted as HTML.
 */

const FORM_MESSAGES: Record<Exclude<RecordForm["state"], "loaded">, string> = {
  not_configured: "חיבור ל-ServiceNow לא הוגדר, ולכן מוצג רק הסיכום השמור ב-CloudVision.",
  forbidden: "אין הרשאה להצגת המידע. מוצג הסיכום השמור ב-CloudVision.",
  not_found: "הרשומה לא נמצאה ב-ServiceNow. מוצג הסיכום השמור ב-CloudVision.",
  error: "לא ניתן לטעון כעת את פרטי הטופס מ-ServiceNow. מוצג הסיכום השמור ב-CloudVision.",
};

function FormNote({ form, onRetry }: { form: RecordForm; onRetry: () => void }) {
  if (form.state === "loaded") return null;
  return (
    <div className="coord-note" role={form.state === "error" ? "alert" : undefined}>
      <p>{FORM_MESSAGES[form.state]}</p>
      {form.state === "error" ? (
        <button type="button" className="coord-link-button" onClick={onRetry}>
          נסה שוב
        </button>
      ) : null}
    </div>
  );
}

function ExternalIcon() {
  return (
    <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
      <path
        d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export interface ActivityDialogProps {
  sysId: string;
  timeZone: string;
  serviceNowBaseUrl: string | null;
  /** The board's summary for this record, shown while the record loads. */
  fallbackTitle: string | null;
  onClose: () => void;
}

export function ActivityDialog({
  sysId,
  timeZone,
  serviceNowBaseUrl,
  fallbackTitle,
  onClose,
}: ActivityDialogProps) {
  const titleId = useId();
  const record = useActivityRecord(sysId);
  const [showNames, setShowNames] = useShowFieldNames();
  // Only ever this record's data: the query is keyed by identity, so a late
  // answer for another record cannot land here.
  const data = record.data?.summary.sys_id === sysId ? record.data : undefined;
  const title = data?.summary.title ?? fallbackTitle ?? "פעילות";
  const link = buildServiceNowRecordUrl(serviceNowBaseUrl, sysId);
  const tone = stateTone(data?.summary.u_state ?? null);
  const reload = () => void record.refetch();
  const fetchedAt = data ? formatInstant(data.form.fetched_at, timeZone) : null;

  return (
    <ModalDialog titleId={titleId} onClose={onClose} className="coord-dialog">
      <header className="coord-dialog__header">
        <h2 id={titleId} className="coord-dialog__title" tabIndex={-1} dir="auto">
          {title}
        </h2>
        <div className="coord-dialog__actions">
          {data?.approval ? (
            <ApprovalChip key={data.approval.approved_at} approval={data.approval} />
          ) : null}
          {data ? (
            <span className={`coord-state coord-state--${tone}`}>
              {data.summary.state_label ?? "מצב לא ידוע"}
            </span>
          ) : null}
          <button
            type="button"
            className="coord-dialog__close"
            aria-label="סגירה"
            onClick={onClose}
          >
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
              <path
                d="M6 6l12 12M18 6L6 18"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
              />
            </svg>
          </button>
        </div>
      </header>

      <div className="coord-dialog__body">
        {record.isPending ? (
          <div className="coord-note" role="status">
            <span className="visually-hidden">טוען את פרטי הפעילות…</span>
            <span className="skeleton coord-skeleton-row" />
            <span className="skeleton coord-skeleton-row" />
            <span className="skeleton coord-skeleton-row coord-skeleton-row--short" />
          </div>
        ) : null}
        {record.isError && !data ? (
          <div className="coord-note" role="alert">
            <p>
              {(record.error as { status?: number })?.status === 404
                ? "הפעילות אינה זמינה עוד"
                : "טעינת פרטי הפעילות נכשלה"}
            </p>
            <button type="button" className="coord-link-button" onClick={reload}>
              נסה שוב
            </button>
          </div>
        ) : null}
        {data ? (
          <>
            <div className="coord-record-bar">
              <ApprovalControls sysId={sysId} approval={data.approval} timeZone={timeZone} />
              <label className="coord-names-toggle">
                <input
                  type="checkbox"
                  checked={showNames}
                  onChange={(event) => setShowNames(event.target.checked)}
                />
                <span>
                  {"הצג "}
                  <bdi dir="ltr">field_name</bdi>
                </span>
              </label>
            </div>

            {data.form.schedule_changed ? (
              <p className="coord-freshness" role="note">
                מועדי הפעילות עודכנו ב-ServiceNow לאחר הסנכרון האחרון; הלוח יתעדכן בסנכרון הבא.
              </p>
            ) : null}
            {record.isError ? (
              <p className="coord-freshness" role="note">
                הרענון מ-ServiceNow נכשל; מוצגים הנתונים שנטענו קודם.
              </p>
            ) : null}

            <FormNote form={data.form} onRetry={reload} />
            <RecordFields
              fields={
                data.form.state === "loaded" ? data.form.fields : fieldsFromSummary(data.summary)
              }
              timeZone={timeZone}
              showNames={showNames}
            />
            <RecordFiles
              attachments={data.attachments}
              timeZone={timeZone}
              showNames={showNames}
              onRetry={reload}
            />
            <div className="coord-related-grid">
              {data.sections.map((section) => (
                <RelatedPanel
                  key={section.key}
                  sysId={sysId}
                  section={section}
                  timeZone={timeZone}
                  showNames={showNames}
                  onRetry={reload}
                />
              ))}
            </div>
          </>
        ) : null}
      </div>

      <footer className="coord-dialog__footer">
        {link ? (
          <a className="coord-source-link" href={link} target="_blank" rel="noopener noreferrer">
            <ExternalIcon />
            <span>פתיחת הפעילות ב־ServiceNow</span>
          </a>
        ) : (
          <span className="coord-source-link coord-source-link--unavailable">
            קישור ל-ServiceNow אינו זמין: לא הוגדר מופע ServiceNow
          </span>
        )}
        {record.isFetching && data ? (
          <span className="coord-dialog__fetched">מרענן מ-ServiceNow…</span>
        ) : fetchedAt ? (
          <span className="coord-dialog__fetched">
            {"נתוני ServiceNow נכון ל-"}
            <bdi dir="ltr">{fetchedAt}</bdi>
          </span>
        ) : null}
      </footer>
    </ModalDialog>
  );
}
