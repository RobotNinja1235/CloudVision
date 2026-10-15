import { useId, useState, type CSSProperties } from "react";
import type { UseQueryResult } from "@tanstack/react-query";

import type { DashboardPage } from "@/api/dashboards";
import { ModalDialog } from "@/components/ModalDialog";
import { PagerArrow } from "@/features/ai/RecordResultsTable";
import { RecordNumber } from "@/features/statistics/panels";
import { resolveTeamLabel } from "@/features/teams/identity";
import type { RecordsDateKind, StatusRecord, StatusRecordsResponse } from "@/types/dashboards";

import { formatQuantity, formatStamp, formatTableDuration } from "./format";
import { ImpactPill } from "./Pills";
import { ActivityDialog } from "@/features/coordination/ActivityDialog";
import { RecordDetailBody } from "./RecordDetail";

/**
 * The records behind a number: a dialog over the page that lists them, ten to a page.
 *
 * Every shape on a status rail, and every bar of the False Urgent card, is a count of records the
 * reader may want to see. Clicking one opens this: the same population the number counted (the
 * server applies the page's own range, team and filters to the stage), a page of ten with arrows
 * for the rest, exactly as the assistant's tables page. It is a modal in the sense the activity
 * record is: the page behind it is inert and untouched, Escape and a click outside close it, and
 * focus returns to the shape that opened it.
 *
 * The dialog owns nothing about *which* records - the caller asks the server and hands over the
 * query, so one component serves all four dashboards and their different stages. While the next
 * page loads the one being left stays on screen, so the dialog does not collapse and jump.
 */

const DATE_HEADERS: Record<RecordsDateKind, string> = {
  opened: "נפתח בתאריך",
  created: "נוצר בתאריך",
  planned_start: "התחלה מתוכננת",
  completed: "הסתיים בתאריך",
};

const PAGE = 10;

export function RecordsDialog({
  title,
  colour,
  ink,
  query,
  offset,
  onOffset,
  onClose,
  recordUrl,
  timezone,
  noun = "רשומות",
  showImpact = false,
  detailPage,
  measureHeader,
  activity,
  impactHeader = "Impact",
}: {
  /** What was clicked, in words: a stage, or a team's False Urgent tickets. */
  title: string;
  /** The shape's fill, which the title's badge wears; absent for the neutral blue. */
  colour?: string;
  /** The words' colour on that fill. */
  ink?: string;
  query: UseQueryResult<StatusRecordsResponse>;
  offset: number;
  onOffset: (offset: number) => void;
  onClose: () => void;
  /** The record's page in the source system, or null when no instance is configured. */
  recordUrl: (sysId: string) => string | null;
  timezone: string;
  /** The word for what is listed, for the summary line. */
  noun?: string;
  /** Whether the page has an Impact; a column that came and went between pages would jump. */
  showImpact?: boolean;
  /** What the Impact column is called on this page: Tickets call it SLA. */
  impactHeader?: string;
  /**
   * The page whose record a row opens in full (with a way back to the list). Absent for the
   * pages with no per-record endpoint, whose rows only link to the source system.
   */
  detailPage?: DashboardPage;
  /** The heading of the column that holds what the opened bar measured, when it measured one. */
  measureHeader?: string;
  /**
   * Activities: a row opens the activity record - the coordination page dialog, without its
   * approval - in place of this list, with a way back.
   */
  activity?: { timeZone: string; baseUrl: string | null };
}) {
  const titleId = useId();
  const [openId, setOpenId] = useState<{ sysId: string; number: string | null } | null>(null);
  const [openActivity, setOpenActivity] = useState<{ sysId: string; title: string | null } | null>(
    null,
  );
  const data = query.data;
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));
  const page = Math.floor(offset / PAGE) + 1;
  const busy = query.isFetching;
  const dateHeader = DATE_HEADERS[data?.date_kind ?? "opened"];
  const first = data && data.records.length > 0 ? offset + 1 : 0;
  const last = data ? offset + data.records.length : 0;
  // One page needs neither a "shown 1-4 of 4" line nor arrows nor "page 1 of 1".
  const paged = total > PAGE;
  const measured = (data?.records ?? []).some(
    (record) => record.duration_seconds != null || record.quantity != null,
  );

  if (openActivity && activity) {
    return (
      <ActivityDialog
        sysId={openActivity.sysId}
        timeZone={activity.timeZone}
        serviceNowBaseUrl={activity.baseUrl}
        fallbackTitle={openActivity.title}
        onClose={onClose}
        onBack={() => setOpenActivity(null)}
        onOpenActivity={(sysId) => setOpenActivity({ sysId, title: null })}
        approval={false}
      />
    );
  }

  if (openId && detailPage) {
    return (
      <ModalDialog titleId={titleId} onClose={onClose} className="ops-records ops-detail">
        <header className="ops-records__header">
          <h2 id={titleId} className="ops-records__title" tabIndex={-1}>
            <button type="button" className="ops-detail__back" onClick={() => setOpenId(null)}>
              <PagerArrow direction="next" />
              <span>חזרה לרשימה</span>
            </button>
            {openId.number ?? openId.sysId}
          </h2>
          <button type="button" className="ops-records__close" aria-label="סגירה" onClick={onClose}>
            <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
              <path d="M6 6l12 12M18 6L6 18" />
            </svg>
          </button>
        </header>
        <div className="ops-records__body">
          <RecordDetailBody
            page={detailPage}
            sysId={openId.sysId}
            timezone={timezone}
            recordUrl={recordUrl}
          />
        </div>
      </ModalDialog>
    );
  }

  return (
    <ModalDialog titleId={titleId} onClose={onClose} className="ops-records">
      <header className="ops-records__header">
        <h2 id={titleId} className="ops-records__title" tabIndex={-1}>
          <span
            className="ops-records__badge"
            style={
              {
                "--badge": colour ?? "#1677f2",
                "--badge-ink": ink ?? (colour ? "#10203f" : "#ffffff"),
              } as CSSProperties
            }
          >
            {title}
          </span>
          {data ? <span className="ops-records__count">{`(${total})`}</span> : null}
        </h2>
        <button type="button" className="ops-records__close" aria-label="סגירה" onClick={onClose}>
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
      </header>

      <div className="ops-records__body" aria-busy={busy ? true : undefined}>
        {query.isPending ? (
          <div role="status" className="ops-records__state">
            <span className="visually-hidden">טוען את הרשומות…</span>
            {Array.from({ length: 6 }, (_, index) => (
              <span key={index} className="skeleton ops-records__skeleton" />
            ))}
          </div>
        ) : query.isError && !data ? (
          <div role="alert" className="ops-records__state">
            <p>טעינת הרשומות נכשלה.</p>
            <button type="button" className="panel__retry" onClick={() => void query.refetch()}>
              נסה שוב
            </button>
          </div>
        ) : data && data.status === "unavailable" ? (
          <p className="ops-records__state" role="note">
            הרשימה אינה זמינה: הנתון עצמו אינו זמין כרגע.
          </p>
        ) : data ? (
          <>
            {paged || data.records.length === 0 ? (
              <p className="ops-records__summary">
                {data.records.length === 0
                  ? `אין ${noun} להצגה`
                  : `מוצגות ${first}–${last} מתוך ${total} ${noun}`}
              </p>
            ) : null}
            <div className="ops-records__scroll" role="region" aria-label="טבלת רשומות">
              <table className="ops-records__table">
                <thead>
                  <tr>
                    <th scope="col">מספר</th>
                    <th scope="col" data-align="start">
                      שם
                    </th>
                    <th scope="col">צוות</th>
                    {showImpact ? <th scope="col">{impactHeader}</th> : null}
                    {measured ? <th scope="col">{measureHeader ?? "ערך"}</th> : null}
                    <th scope="col">{dateHeader}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.records.map((record) => (
                    <RecordRow
                      key={record.sys_id}
                      record={record}
                      showImpact={showImpact}
                      measured={measured}
                      recordUrl={recordUrl}
                      timezone={timezone}
                      onOpen={
                        detailPage
                          ? () => setOpenId({ sysId: record.sys_id, number: record.number })
                          : activity
                            ? () =>
                                setOpenActivity({
                                  sysId: record.sys_id,
                                  title: record.short_description,
                                })
                            : undefined
                      }
                    />
                  ))}
                </tbody>
              </table>
            </div>
            {paged ? (
              <nav className="assistant-record-results__pager" aria-label="דפדוף ברשומות">
                <button
                  type="button"
                  aria-label="העמוד הקודם"
                  onClick={() => onOffset(Math.max(0, offset - PAGE))}
                  disabled={busy || page <= 1}
                >
                  <PagerArrow direction="previous" />
                </button>
                <span className="assistant-record-results__page" aria-live="polite">
                  {query.isError ? "הרשומות לא נטענו" : `עמוד ${page} מתוך ${pages}`}
                </span>
                <button
                  type="button"
                  aria-label="העמוד הבא"
                  onClick={() => onOffset(offset + PAGE)}
                  disabled={busy || page >= pages}
                >
                  <PagerArrow direction="next" />
                </button>
              </nav>
            ) : null}
          </>
        ) : null}
      </div>
    </ModalDialog>
  );
}

/** What the opened bar measured for one record: a duration, a quantity, a percentage. */
function measureText(record: StatusRecord): string {
  if (record.duration_seconds != null) return formatTableDuration(record.duration_seconds);
  if (record.quantity == null) return "—";
  if (record.unit === "seconds") return formatTableDuration(record.quantity);
  if (record.unit === "percent") return `${Number(record.quantity.toFixed(1))}%`;
  return formatQuantity(record.quantity, record.unit ?? "");
}

function RecordRow({
  record,
  showImpact,
  measured,
  recordUrl,
  timezone,
  onOpen,
}: {
  record: StatusRecord;
  showImpact: boolean;
  measured: boolean;
  recordUrl: (sysId: string) => string | null;
  timezone: string;
  onOpen?: () => void;
}) {
  return (
    <tr
      className={onOpen ? "ops-row-button" : undefined}
      tabIndex={onOpen ? 0 : undefined}
      onClick={
        onOpen
          ? (event) => {
              // The number is a link to the source system; following it is not opening the row.
              if (!(event.target as HTMLElement).closest("a")) onOpen();
            }
          : undefined
      }
      onKeyDown={
        onOpen
          ? (event) => {
              if (event.target !== event.currentTarget) return;
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                onOpen();
              }
            }
          : undefined
      }
    >
      <td>
        <RecordNumber number={record.number ?? record.sys_id} href={recordUrl(record.sys_id)} />
      </td>
      <td data-align="start" title={record.short_description ?? undefined}>
        <span className="ops-clip ops-clip--two" dir="auto">
          {record.short_description ?? "—"}
        </span>
      </td>
      <td>{resolveTeamLabel(record)}</td>
      {showImpact ? (
        <td>
          <ImpactPill impact={record.impact} label={record.impact_label} />
        </td>
      ) : null}
      {measured ? (
        <td>
          <bdi>{measureText(record)}</bdi>
        </td>
      ) : null}
      <td>
        <bdi>{formatStamp(record.date, timezone)}</bdi>
      </td>
    </tr>
  );
}
