import { useId } from "react";

import { useActivityRecord } from "@/api/coordination";
import { ModalDialog } from "@/components/ModalDialog";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type { RecordForm, RecordFreshness } from "@/types/coordination";

import { ApprovalChip, ApprovalControls } from "./ApprovalStamp";
import { RecordFields } from "./RecordFields";
import { FilesNote, RecordFiles } from "./RecordFiles";
import { RelatedPanel } from "./RelatedPanel";
import { groupSections } from "./relatedRows";
import { SimilarActivities } from "./SimilarActivities";
import { fieldsFromSummary, stateTone } from "./fieldLayout";
import { useShowFieldNames } from "./fieldNames";
import { ExternalIcon } from "./recordIcons";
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
 * What a record shows is exactly what the owner named, in parts that each have their
 * own state, so one failing never blanks another:
 *
 * 1. the **form fields** - ten Change fields, with the instance's own labels as the
 *    synchronisation stored them, arranged by what each is: the description large, the
 *    start, duration and end drawn as one interval, and the facts beside them;
 * 2. what **CloudVision** adds from its own database - the nature (a model's
 *    classification, marked as such) and whether there were similar activities lately,
 *    with the activities themselves when there were;
 * 3. the **files**, when there are any, opened from the bytes stored in PostgreSQL - each
 *    one saying whether what is stored is current - and one short word when there are
 *    none;
 * 4. the **six related tables**, each with its first rows already in hand.
 *
 * All of it is CloudVision's own copy: opening, refreshing, retrying or paging never
 * causes a request to ServiceNow. How current the copy is, and what did not synchronise,
 * is said in a note when it matters.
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

/**
 * What to say about how current a record read from CloudVision's copy is, or nothing.
 *
 * A failed refresh is said first and by name - the record shows what was published
 * earlier, and must not read as current - then a stream that failed in the last
 * cycle, then a copy nobody has synchronised or that is stale.
 */
function freshnessNote(freshness: RecordFreshness, timeZone: string): string | null {
  if (freshness.refresh_failed) {
    const published = formatInstant(freshness.published_at, timeZone);
    return published
      ? `הרענון האחרון של פעילות זו מ-ServiceNow נכשל; מוצג המידע שפורסם ב-${published}.`
      : "הרענון האחרון של פעילות זו מ-ServiceNow נכשל.";
  }
  if (freshness.failed_streams.length > 0) {
    return "הסנכרון האחרון של חלק מהנתונים מ-ServiceNow נכשל, ולכן הם עלולים להיות לא מעודכנים.";
  }
  if (freshness.last_error) {
    return "הסנכרון האחרון לא הושלם; מוצגים הנתונים מהסנכרון המוצלח האחרון.";
  }
  if (freshness.removal_pending) {
    return "נתונים שנמחקו ב-ServiceNow עדיין מוצגים כאן, עד שהמחיקה תאושר בקריאה מלאה נוספת.";
  }
  if (freshness.state === "unknown") {
    return "טרם הושלם סנכרון מ-ServiceNow, ולכן הנתונים עלולים להיות חסרים.";
  }
  if (freshness.state === "stale") {
    return `הסנכרון האחרון מ-ServiceNow הושלם לפני יותר מ-${freshness.stale_after_minutes} דקות; הנתונים עלולים להיות לא מעודכנים.`;
  }
  return null;
}

/**
 * The three moments a person could confuse, for a hover: when this record's related data
 * and files were last published here, when the last synchronisation check completed, and
 * when the last complete comparison with the source did - the only thing that notices a
 * row deleted at the source. The line shows one of them; this names all of them.
 */
function checkedTitle(freshness: RecordFreshness | null, timeZone: string): string | undefined {
  if (!freshness) return undefined;
  const moments: [string, string | null][] = [
    ["פורסם כאן", freshness.published_at],
    ["בדיקת סנכרון אחרונה", freshness.children_checked_at],
    ["השוואה מלאה אחרונה", freshness.reconciled_at],
  ];
  const parts = moments.flatMap(([label, value]) => {
    const when = formatInstant(value, timeZone);
    return when ? [`${label}: ${when}`] : [];
  });
  return parts.length > 0 ? parts.join(" · ") : undefined;
}

export interface ActivityDialogProps {
  sysId: string;
  timeZone: string;
  serviceNowBaseUrl: string | null;
  /** The board's summary for this record, shown while the record loads. */
  fallbackTitle: string | null;
  onClose: () => void;
  /** Open another activity's record - what a similar activity's name asks for. */
  onOpenActivity: (sysId: string) => void;
  /** Open a similar activity from this record; "back" then returns here. */
  onOpenSimilar?: (sysId: string) => void;
  /** Return to the record this one was opened from, when there is one. */
  onBack?: (() => void) | null;
  /** The activities before and after this one on the board, when there are any. */
  previousSysId?: string | null;
  nextSysId?: string | null;
  /** "3 / 12": where this one stands among the board's activities. */
  position?: string | null;
  /**
   * Whether the coordination meeting's approval is part of what is shown: the approve button and
   * the stamp. On by default (the coordination page is where it is decided); a dashboard that
   * opens the same record to read it turns it off.
   */
  approval?: boolean;
}

export function ActivityDialog({
  sysId,
  timeZone,
  serviceNowBaseUrl,
  fallbackTitle,
  onClose,
  onOpenActivity,
  onOpenSimilar,
  onBack = null,
  previousSysId = null,
  nextSysId = null,
  position = null,
  approval: showApproval = true,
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
        <div className="coord-dialog__meta">
          {showApproval && data?.approval ? <ApprovalChip key={data.approval.approved_at} /> : null}
          {position ? (
            <span className="coord-dialog__position" dir="ltr">
              {position}
            </span>
          ) : null}
        </div>
        <div className="coord-dialog__actions">
          {onBack ? (
            <button type="button" className="coord-dialog__back" onClick={onBack}>
              <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                <path
                  d="M9 5l7 7-7 7"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              חזור
            </button>
          ) : null}
          <button
            type="button"
            className="coord-dialog__close"
            aria-label="סגירה"
            onClick={onClose}
          >
            <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
              <path
                d="M6 6l12 12M18 6L6 18"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
              />
            </svg>
          </button>
          {data ? (
            <span className={`coord-state coord-state--${tone}`}>
              {data.summary.state_label ?? "מצב לא ידוע"}
            </span>
          ) : null}
        </div>
      </header>

      {position ? (
        <>
          <button
            type="button"
            className="coord-dialog__side coord-dialog__side--previous"
            aria-label="הפעילות הקודמת בלוח"
            disabled={!previousSysId}
            onClick={() => previousSysId && onOpenActivity(previousSysId)}
          >
            <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true">
              <path
                d="M9 5l7 7-7 7"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>
          <button
            type="button"
            className="coord-dialog__side coord-dialog__side--next"
            aria-label="הפעילות הבאה בלוח"
            disabled={!nextSysId}
            onClick={() => nextSysId && onOpenActivity(nextSysId)}
          >
            <svg viewBox="0 0 24 24" width="26" height="26" aria-hidden="true">
              <path
                d="M15 5l-7 7 7 7"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.4"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>
        </>
      ) : null}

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
              {showApproval ? (
                <ApprovalControls sysId={sysId} approval={data.approval} timeZone={timeZone} />
              ) : null}
              <FilesNote attachments={data.attachments} onRetry={reload} />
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

            {data.freshness && freshnessNote(data.freshness, timeZone) ? (
              <p className="coord-freshness" role="note">
                {freshnessNote(data.freshness, timeZone)}
              </p>
            ) : null}
            {data.form.schedule_changed ? (
              <p className="coord-freshness" role="note">
                מועדי הפעילות עודכנו ב-ServiceNow לאחר הסנכרון האחרון; הלוח יתעדכן בסנכרון הבא.
              </p>
            ) : null}
            {record.isError ? (
              <p className="coord-freshness" role="note">
                טעינת הרשומה מהשרת נכשלה; מוצגים הנתונים שנטענו קודם.
              </p>
            ) : null}

            <FormNote form={data.form} onRetry={reload} />
            <RecordFields
              fields={
                data.form.state === "loaded" ? data.form.fields : fieldsFromSummary(data.summary)
              }
              nature={data.nature}
              similar={data.similar}
              stateSince={data.summary.state_since}
              timeZone={timeZone}
              showNames={showNames}
            />
            <SimilarActivities
              similar={data.similar}
              timeZone={timeZone}
              serviceNowBaseUrl={serviceNowBaseUrl}
              onOpen={onOpenSimilar ?? onOpenActivity}
            />
            <RecordFiles attachments={data.attachments} timeZone={timeZone} showNames={showNames} />
            <div className="coord-related-grid">
              {groupSections(data.sections).map(({ main, attached }) => (
                <RelatedPanel
                  key={main.key}
                  sysId={sysId}
                  section={main}
                  attached={attached}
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
            <ExternalIcon className="coord-source-link__icon" />
            <span>פתיחת הפעילות ב־ServiceNow</span>
          </a>
        ) : (
          <span className="coord-source-link coord-source-link--unavailable">
            קישור ל-ServiceNow אינו זמין: לא הוגדר מופע ServiceNow
          </span>
        )}
        {record.isFetching && data ? (
          <span className="coord-dialog__fetched">מרענן…</span>
        ) : fetchedAt ? (
          <span
            className="coord-dialog__fetched"
            title={checkedTitle(data?.freshness ?? null, timeZone)}
          >
            {"נתוני ServiceNow נכון ל-"}
            <bdi dir="ltr">{fetchedAt}</bdi>
          </span>
        ) : null}
      </footer>
    </ModalDialog>
  );
}
