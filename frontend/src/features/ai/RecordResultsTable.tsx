import { Fragment, useRef, useState } from "react";

import { useRecordPage } from "@/api/assistant";
import type { AssistantSource, NameFilter } from "@/types/assistant";

import {
  listedRows,
  nameSearches,
  nameSegments,
  RECORD_PAGE_SIZE,
  RECORD_TABLES,
  recordStatus,
  text,
} from "./recordResults";

const MOMENT_FORMATS = new Map<string, { day: Intl.DateTimeFormat; hour: Intl.DateTimeFormat }>();

function momentFormats(timezone: string) {
  let formats = MOMENT_FORMATS.get(timezone);
  if (!formats) {
    formats = {
      day: new Intl.DateTimeFormat("he-IL", { timeZone: timezone, dateStyle: "short" }),
      hour: new Intl.DateTimeFormat("he-IL", { timeZone: timezone, timeStyle: "short" }),
    };
    MOMENT_FORMATS.set(timezone, formats);
  }
  return formats;
}

/** A moment as the day and the hour on separate lines, or nothing when there is none to show. */
function shownMoment(
  value: unknown,
  timezone: string,
): { day: string; hour: string; iso: string } | null {
  const raw = text(value);
  if (!raw) return null;
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return null;
  try {
    const { day, hour } = momentFormats(timezone);
    return { day: day.format(date), hour: hour.format(date), iso: date.toISOString() };
  } catch {
    return null;
  }
}

/** The day over the hour, each read left to right so the digits never reorder inside Hebrew. */
function When({ value, timezone }: { value: unknown; timezone: string }) {
  const moment = shownMoment(value, timezone);
  if (!moment) return <span className="assistant-record-results__none">—</span>;
  return (
    <time className="assistant-record-results__when" dateTime={moment.iso} dir="ltr">
      <span className="assistant-record-results__day">{moment.day}</span>
      <span className="assistant-record-results__hour">{moment.hour}</span>
    </time>
  );
}

/** The record's name, with the words a name search matched marked where they occur. */
function RecordName({ name, matches }: { name: string; matches: NameFilter[] }) {
  if (!name) return <>—</>;
  return (
    <>
      {nameSegments(name, matches).map((segment, index) => (
        <Fragment key={index}>
          {segment.matched ? (
            <mark className="assistant-record-results__match">{segment.text}</mark>
          ) : (
            segment.text
          )}
        </Fragment>
      ))}
    </>
  );
}

function recordUrl(baseUrl: string | null, table: string, sysId: unknown): string | null {
  if (!baseUrl || !(table in RECORD_TABLES) || !/^[0-9a-f]{32}$/i.test(text(sysId))) {
    return null;
  }
  return `${baseUrl.replace(/\/$/, "")}/${table}.do?sys_id=${encodeURIComponent(text(sysId))}`;
}

/** What the arrows under a table need to know, and what they do. */
interface Pager {
  page: number;
  pages: number;
  busy: boolean;
  failed: boolean;
  onPrevious: () => void;
  onNext: () => void;
}

interface TableProps {
  source: AssistantSource;
  timezone: string;
  serviceNowBaseUrl: string | null;
  /** Which answer the table belongs to. Without them only stored rows can be paged. */
  conversationId?: number | null;
  messageId?: number | null;
}

/**
 * The records of an answer, ten to a page, newest first.
 *
 * Stored rows are split into pages of ten, including answers made before that page size existed.
 * The arrows ask the server for rows beyond the stored ones by the answer and its evidence.
 */
export function RecordResultsTable(props: TableProps) {
  const { source, conversationId, messageId } = props;
  if (listedRows(source).length === 0) return null;
  if (typeof conversationId === "number" && typeof messageId === "number") {
    return <PagedRecordResults {...props} conversationId={conversationId} messageId={messageId} />;
  }
  return <StoredRecordResults {...props} />;
}

function StoredRecordResults({ source, timezone, serviceNowBaseUrl }: TableProps) {
  const stored = listedRows(source);
  const base = source.offset ?? 0;
  const [offset, setOffset] = useState(base);
  const pageSize = RECORD_PAGE_SIZE;
  const pages = Math.max(1, Math.ceil(stored.length / pageSize));
  const page = Math.floor((offset - base) / pageSize) + 1;
  return (
    <ResultsTable
      source={source}
      rows={stored.slice(offset - base, offset - base + pageSize)}
      offset={offset}
      timezone={timezone}
      serviceNowBaseUrl={serviceNowBaseUrl}
      pager={{
        page,
        pages,
        busy: false,
        failed: false,
        onPrevious: () => setOffset((current) => Math.max(base, current - pageSize)),
        onNext: () => setOffset((current) => current + pageSize),
      }}
    />
  );
}

function PagedRecordResults({
  source,
  timezone,
  serviceNowBaseUrl,
  conversationId,
  messageId,
}: TableProps & { conversationId: number; messageId: number }) {
  const first = listedRows(source);
  const base = source.offset ?? 0;
  const total = Math.max(source.contributing_count ?? first.length, first.length + base);
  const [offset, setOffset] = useState(base);
  const localIndex = offset - base;
  const storedRows = localIndex >= 0 ? first.slice(localIndex, localIndex + RECORD_PAGE_SIZE) : [];
  const localPage =
    offset === base ||
    (storedRows.length > 0 &&
      storedRows.length >= Math.min(RECORD_PAGE_SIZE, Math.max(0, total - offset)));
  const query = useRecordPage(
    conversationId,
    messageId,
    source.evidence_id,
    localPage ? null : offset,
  );

  const page = localPage ? undefined : query.data;
  // The first page beyond the answer's own has nothing to keep on screen while it loads - the
  // query that was showing the stored rows was never fetched - so a table that drew only what
  // had arrived collapsed to its header, the conversation below it got shorter, and the browser
  // moved the reader up the page to fit. The page that was showing stays until the next is here.
  const settled = useRef<{ rows: Record<string, unknown>[]; offset: number; total: number }>({
    rows: storedRows,
    offset,
    total,
  });
  const loading = !localPage && page === undefined && !query.isError;
  const current = {
    rows: localPage ? storedRows : (page?.rows.slice(0, RECORD_PAGE_SIZE) ?? []),
    offset: localPage ? offset : (page?.offset ?? offset),
    total: page?.total ?? total,
  };
  if (!loading) settled.current = current;
  const shown = loading ? settled.current : current;
  const rows = shown.rows;
  const shownOffset = shown.offset;
  const knownTotal = shown.total;
  const pageSize = RECORD_PAGE_SIZE;
  const pages = Math.max(1, Math.ceil(knownTotal / pageSize));
  const busy = !localPage && (loading || query.isFetching || query.isPlaceholderData);
  const pager: Pager = {
    page: Math.floor(shownOffset / pageSize) + 1,
    pages,
    busy,
    failed: !localPage && query.isError,
    onPrevious: () => setOffset((current) => Math.max(0, current - pageSize)),
    onNext: () => setOffset((current) => current + pageSize),
  };

  return (
    <ResultsTable
      source={source}
      rows={rows}
      total={knownTotal}
      offset={shownOffset}
      timezone={timezone}
      serviceNowBaseUrl={serviceNowBaseUrl}
      pager={pager}
    />
  );
}

export function PagerArrow({ direction }: { direction: "previous" | "next" }) {
  // Hebrew reads right to left: "back" points right and "forward" points left.
  return (
    <svg
      viewBox="0 0 16 16"
      width="14"
      height="14"
      aria-hidden="true"
      focusable="false"
      className="assistant-record-results__arrow"
    >
      <path
        d={direction === "previous" ? "M6 3l5 5-5 5" : "M10 3L5 8l5 5"}
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function ResultsTable({
  source,
  rows,
  total,
  offset,
  timezone,
  serviceNowBaseUrl,
  pager,
}: Pick<TableProps, "source" | "timezone" | "serviceNowBaseUrl"> & {
  rows: Record<string, unknown>[];
  total?: number;
  offset: number;
  pager?: Pager;
}) {
  const table = source.source_table ?? "";
  const isChange = table === "change_request";
  const searches = nameSearches(source);
  const everything = Math.max(total ?? source.contributing_count ?? rows.length, rows.length);
  const noun = RECORD_TABLES[table];
  const summary =
    rows.length === 0
      ? `אין ${noun} להצגה בעמוד הזה`
      : offset === 0 && rows.length >= everything
        ? `מוצגות ${rows.length} מתוך ${everything} ${noun}`
        : `מוצגות ${offset + 1}–${offset + rows.length} מתוך ${everything} ${noun}`;

  return (
    <section
      className="assistant-record-results"
      aria-label={`רשימת ${noun}`}
      aria-busy={pager?.busy ? true : undefined}
    >
      <p className="assistant-record-results__summary">{summary}</p>
      <div className="assistant-record-results__scroll" role="region" aria-label="טבלת רשומות">
        <table className="assistant-record-results__table">
          <thead>
            <tr>
              <th scope="col" className="assistant-record-results__number">
                מספר
              </th>
              <th scope="col" className="assistant-record-results__name">
                שם
              </th>
              <th scope="col" className="assistant-record-results__status-column">
                סטטוס
              </th>
              <th scope="col" className="assistant-record-results__label">
                שירות
              </th>
              <th scope="col" className="assistant-record-results__label">
                צוות
              </th>
              {isChange ? (
                <>
                  <th scope="col">התחלה מתוכננת</th>
                  <th scope="col">התחלה בפועל</th>
                </>
              ) : (
                <th scope="col">מועד פתיחה</th>
              )}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              const number = text(row.number) || text(row.sys_id) || "—";
              const href = recordUrl(serviceNowBaseUrl, table, row.sys_id);
              const title = text(row.short_description);
              const status = recordStatus(row);
              return (
                <tr key={`${text(row.sys_id) || number}-${index}`}>
                  <td className="assistant-record-results__number" dir="ltr">
                    {href ? (
                      <a href={href} target="_blank" rel="noopener noreferrer">
                        {number}
                      </a>
                    ) : (
                      number
                    )}
                  </td>
                  <td className="assistant-record-results__name">
                    <strong>
                      <RecordName name={title} matches={searches} />
                    </strong>
                  </td>
                  <td className="assistant-record-results__status-column">
                    <span
                      className={`assistant-record-results__status${
                        status.named ? "" : " assistant-record-results__status--raw"
                      }`}
                      title={status.named ? undefined : "המספר המקורי מ-ServiceNow"}
                    >
                      {status.label}
                    </span>
                  </td>
                  <td className="assistant-record-results__label">{text(row.service) || "—"}</td>
                  <td className="assistant-record-results__label">{text(row.team) || "—"}</td>
                  {isChange ? (
                    <>
                      <td className="assistant-record-results__date">
                        <When value={row.planned_start} timezone={timezone} />
                      </td>
                      <td className="assistant-record-results__date">
                        <When value={row.actual_start} timezone={timezone} />
                      </td>
                    </>
                  ) : (
                    <td className="assistant-record-results__date">
                      <When value={row.opened_at} timezone={timezone} />
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {pager ? (
        <nav className="assistant-record-results__pager" aria-label="דפדוף בטבלה">
          <button
            type="button"
            aria-label="העמוד הקודם"
            onClick={pager.onPrevious}
            disabled={pager.busy || pager.page <= 1}
          >
            <PagerArrow direction="previous" />
          </button>
          <span className="assistant-record-results__page" aria-live="polite">
            {pager.failed ? "הרשומות לא נטענו" : `עמוד ${pager.page} מתוך ${pager.pages}`}
          </span>
          <button
            type="button"
            aria-label="העמוד הבא"
            onClick={pager.onNext}
            disabled={pager.busy || pager.page >= pager.pages}
          >
            <PagerArrow direction="next" />
          </button>
        </nav>
      ) : null}
    </section>
  );
}
