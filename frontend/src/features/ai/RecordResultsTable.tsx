import { Fragment, useMemo, useRef, useState, type CSSProperties } from "react";
import { useInRouterContext } from "react-router-dom";

import { useRecordPage } from "@/api/assistant";
import { bidiDir } from "@/components/bidi";
import type { RecordKind } from "@/features/dashboards/recordParams";
import {
  useOpenWhenLoaded,
  useRegisterRecordSequence,
  type RecordSequence,
  type SequenceItem,
} from "@/features/dashboards/recordSequence";
import type { AssistantSource, NameFilter, RecordCellKind, RecordColumn } from "@/types/assistant";

import {
  isShown,
  listedColumns,
  listedRows,
  nameSearches,
  nameSegments,
  RECORD_KIND_OF_TABLE,
  RECORD_PAGE_SIZE,
  RECORD_TABLES,
  recordStatus,
  stateNumber,
  text,
} from "./recordResults";
import { statusSkin } from "./statusSkin";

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

/** A moment as the day and the hour, or nothing when there is none to show. */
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

/** The day and the hour on one line, each read left to right so the digits never reorder inside Hebrew. */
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
  /**
   * Opens the record a row is, in the dialog of its own page (the same one the Cloud Statistics
   * pages open). Absent: the rows are not pressable - a table drawn where there is no address to
   * open a record in.
   */
  onOpen?: (row: Record<string, unknown>) => void;
  /** The answer has just been written: its first page comes in, once (see `entering`). */
  fresh?: boolean;
}

/**
 * What the two drawings of a table share beyond `TableProps`: whether the rows are still coming in,
 * and what ends it. They come in once, with the answer, and never again - not when a conversation
 * is opened from the history and not when the arrows turn a page - so the table keeps one boolean
 * and the first press of an arrow turns it off.
 */
interface Entering {
  entering: boolean;
  onLeave: () => void;
}

/**
 * The records of an answer, ten to a page, newest first.
 *
 * Stored rows are split into pages of ten, including answers made before that page size existed.
 * The arrows ask the server for rows beyond the stored ones by the answer and its evidence.
 */
export function RecordResultsTable(props: TableProps) {
  const { source, conversationId, messageId, fresh } = props;
  const [entering, setEntering] = useState(fresh === true);
  if (listedRows(source).length === 0) return null;
  const motion: Entering = { entering, onLeave: () => setEntering(false) };
  if (typeof conversationId === "number" && typeof messageId === "number") {
    return (
      <PagedRecordResults
        {...props}
        {...motion}
        conversationId={conversationId}
        messageId={messageId}
      />
    );
  }
  return <StoredRecordResults {...props} {...motion} />;
}

function StoredRecordResults({
  source,
  timezone,
  serviceNowBaseUrl,
  onOpen,
  entering,
  onLeave,
}: TableProps & Entering) {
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
      onOpen={onOpen}
      entering={entering}
      pager={{
        page,
        pages,
        busy: false,
        failed: false,
        onPrevious: () => {
          onLeave();
          setOffset((current) => Math.max(base, current - pageSize));
        },
        onNext: () => {
          onLeave();
          setOffset((current) => current + pageSize);
        },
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
  onOpen,
  entering,
  onLeave,
}: TableProps & Entering & { conversationId: number; messageId: number }) {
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
    onPrevious: () => {
      onLeave();
      setOffset((current) => Math.max(0, current - pageSize));
    },
    onNext: () => {
      onLeave();
      setOffset((current) => current + pageSize);
    },
  };

  return (
    <ResultsTable
      source={source}
      rows={rows}
      total={knownTotal}
      offset={shownOffset}
      timezone={timezone}
      serviceNowBaseUrl={serviceNowBaseUrl}
      onOpen={onOpen}
      entering={entering}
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

/**
 * How wide each column is, in rem (the app's rem is 12.8px). The table is laid out fixed, so every
 * row is one line whatever its text: what does not fit is cut with dots, and the full text is the
 * cell's tooltip. The name takes what is left, and no less than `NAME_MIN_REM`.
 */
const COLUMN_REM: Record<string, number> = {
  number: 9.8,
  status: 8.8,
  service: 8.2,
  team: 8.4,
  project: 9.4,
  cluster: 9.4,
  opened: 10,
  planned_start: 10,
  actual_start: 10,
};
const KIND_REM: Record<RecordCellKind, number> = {
  number: 9.8,
  name: 0,
  status: 8.8,
  text: 8.4,
  moment: 10,
};

/** The name's share of the row, in the same units as the columns (it takes more than its rest). */
const NAME_MIN_REM = 20;

function widthOf(column: RecordColumn): number {
  return COLUMN_REM[column.key] ?? KIND_REM[column.kind];
}

/**
 * A text on one line: cut with dots when it does not fit, written the way its script reads, with
 * its full text as the tooltip. Nothing wraps - a record is one row high whatever it says.
 */
function Clip({ value }: { value: string }) {
  if (!value) return <span className="assistant-record-results__none">—</span>;
  return (
    <span className="assistant-record-results__clip" dir={bidiDir(value)} title={value}>
      {value}
    </span>
  );
}

/**
 * The status as a chip, in the colour of its own page (`statusSkin`): an activity wears the
 * Activities page's chip - its words and the colour of its `u_state` - and a ticket, a request and
 * a problem the pill of their dashboard, in the colour of the stage the state is drawn at. A state
 * no page draws is a plain pill. A state with no word is the number it is, read left to right, in
 * the quieter style.
 */
function StatusCell({ table, row }: { table: string; row: Record<string, unknown> }) {
  const status = recordStatus(row);
  if (!status.named) {
    return (
      <span
        className="assistant-record-results__chip assistant-record-results__status assistant-record-results__status--raw"
        dir="ltr"
        title="המספר המקורי מ-ServiceNow"
      >
        {status.label}
      </span>
    );
  }
  const skin = statusSkin(table, { key: status.key, states: [stateNumber(row)] });
  return (
    <span
      className={`assistant-record-results__chip ${skin.className}`}
      style={skin.style}
      data-status={skin.statusKey}
      title={status.label}
    >
      {status.label}
    </span>
  );
}

/** One cell, drawn by the kind of its column. */
function Cell({
  column,
  row,
  table,
  timezone,
  serviceNowBaseUrl,
  matches,
}: {
  column: RecordColumn;
  row: Record<string, unknown>;
  table: string;
  timezone: string;
  serviceNowBaseUrl: string | null;
  matches: NameFilter[];
}) {
  switch (column.kind) {
    case "number": {
      const number = text(row.number) || text(row.sys_id) || "—";
      const href = recordUrl(serviceNowBaseUrl, table, row.sys_id);
      return href ? (
        <a href={href} target="_blank" rel="noopener noreferrer">
          {number}
        </a>
      ) : (
        <>{number}</>
      );
    }
    case "name": {
      const title = text(row[column.field]);
      if (!title) return <span className="assistant-record-results__none">—</span>;
      return (
        <span className="assistant-record-results__clip" dir={bidiDir(title)} title={title}>
          <strong>
            <RecordName name={title} matches={matches} />
          </strong>
        </span>
      );
    }
    case "status":
      return <StatusCell table={table} row={row} />;
    case "moment":
      // A cell only some rows have is a dash for the others (the column says which).
      return isShown(column, row) ? (
        <When value={row[column.field]} timezone={timezone} />
      ) : (
        <span className="assistant-record-results__none">—</span>
      );
    default:
      return <Clip value={text(row[column.field])} />;
  }
}

/**
 * Offers the rows on screen to the dialog of the one that is opened: its arrows step through them,
 * and past the last row of a page into the next page of the table. Draws nothing.
 */
function TableSequence({
  kind,
  rows,
  offset,
  total,
  pager,
  raised,
}: {
  kind: RecordKind;
  rows: Record<string, unknown>[];
  offset: number;
  total: number;
  pager: Pager | undefined;
  /** Where this table puts the function that makes it the list the arrows follow. */
  raised: { current: () => void };
}) {
  const items = useMemo<SequenceItem[]>(
    () =>
      rows.flatMap((row) => {
        const sysId = text(row.sys_id);
        return sysId
          ? [
              {
                sysId,
                number: text(row.number) || null,
                title: text(row.short_description) || null,
              },
            ]
          : [];
      }),
    [rows],
  );
  // The pager's handlers are new on every render; the sequence reads the latest through a ref, so
  // it is registered again only when the rows change.
  const latest = useRef(pager);
  latest.current = pager;
  const { want } = useOpenWhenLoaded(kind, items, !pager?.busy);
  const sequence = useMemo<RecordSequence | null>(
    () =>
      items.length === 0
        ? null
        : {
            kind,
            items,
            first: offset,
            total,
            reach: pager
              ? (direction) => {
                  want(direction === 1 ? "first" : "last");
                  if (direction === 1) latest.current?.onNext();
                  else latest.current?.onPrevious();
                }
              : undefined,
          },
    [kind, items, offset, total, want, pager !== undefined], // eslint-disable-line react-hooks/exhaustive-deps
  );
  raised.current = useRegisterRecordSequence(sequence);
  return null;
}

function ResultsTable({
  source,
  rows,
  total,
  offset,
  timezone,
  serviceNowBaseUrl,
  onOpen,
  entering = false,
  pager,
}: Pick<TableProps, "source" | "timezone" | "serviceNowBaseUrl" | "onOpen"> & {
  rows: Record<string, unknown>[];
  total?: number;
  offset: number;
  entering?: boolean;
  pager?: Pager;
}) {
  const table = source.source_table ?? "";
  const columns = listedColumns(source);
  const searches = nameSearches(source);
  const everything = Math.max(total ?? source.contributing_count ?? rows.length, rows.length);
  const noun = RECORD_TABLES[table];
  const summary =
    rows.length === 0
      ? `אין ${noun} להצגה בעמוד הזה`
      : offset === 0 && rows.length >= everything
        ? `מוצגות ${rows.length} מתוך ${everything} ${noun}`
        : `מוצגות ${offset + 1}–${offset + rows.length} מתוך ${everything} ${noun}`;
  // The columns share the width of the list in proportion: it never needs a scrollbar, across or down.
  const weight = NAME_MIN_REM + columns.reduce((sum, column) => sum + widthOf(column), 0);
  const share = (rem: number) => `${((rem / weight) * 100).toFixed(2)}%`;
  // A record is opened in the address, so only where there is a router can the table step through
  // its rows with the dialog's arrows.
  const kind = RECORD_KIND_OF_TABLE[table];
  const routed = useInRouterContext();
  // When the same record is in two tables of the conversation, the arrows follow the one pressed.
  const raise = useRef<() => void>(() => undefined);

  return (
    <section
      className="assistant-record-results"
      aria-label={`רשימת ${noun}`}
      aria-busy={pager?.busy ? true : undefined}
      // Only a table that has just been written moves, and only its first page (`Entering`).
      data-enter={entering ? "true" : undefined}
    >
      {onOpen && kind && routed ? (
        <TableSequence
          kind={kind}
          rows={rows}
          offset={offset}
          total={everything}
          pager={pager}
          raised={raise}
        />
      ) : null}
      <p className="assistant-record-results__summary">{summary}</p>
      <div className="assistant-record-results__scroll" role="region" aria-label="טבלת רשומות">
        <table className="assistant-record-results__table">
          <colgroup>
            {columns.map((column) => (
              <col
                key={column.key}
                style={{ width: share(column.kind === "name" ? NAME_MIN_REM : widthOf(column)) }}
              />
            ))}
          </colgroup>
          <thead>
            <tr>
              {columns.map((column) => (
                <th
                  key={column.key}
                  scope="col"
                  className={cellClass(column)}
                  data-column={column.key}
                  data-kind={column.kind}
                  data-align={column.kind === "name" ? "start" : undefined}
                >
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => {
              // A record with an identity can be opened; one without has nothing to open.
              const open =
                onOpen && text(row.sys_id)
                  ? () => {
                      raise.current();
                      onOpen(row);
                    }
                  : undefined;
              return (
                <tr
                  key={`${text(row.sys_id) || text(row.number)}-${index}`}
                  // The row's place on the page, so a page of ten comes in one after another.
                  style={{ "--row": Math.min(index, 9) } as CSSProperties}
                  className={open ? "assistant-record-results__row--open" : undefined}
                  tabIndex={open ? 0 : undefined}
                  onClick={
                    open
                      ? (event) => {
                          // The number is a link into ServiceNow; following it is not opening the row.
                          if (!(event.target as HTMLElement).closest("a")) open();
                        }
                      : undefined
                  }
                  onKeyDown={
                    open
                      ? (event) => {
                          if (event.target !== event.currentTarget) return;
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            open();
                          }
                        }
                      : undefined
                  }
                >
                  {columns.map((column) => (
                    <td
                      key={column.key}
                      className={cellClass(column)}
                      data-column={column.key}
                      data-kind={column.kind}
                      data-align={column.kind === "name" ? "start" : undefined}
                      dir={column.kind === "number" ? "ltr" : undefined}
                    >
                      <Cell
                        column={column}
                        row={row}
                        table={table}
                        timezone={timezone}
                        serviceNowBaseUrl={serviceNowBaseUrl}
                        matches={searches}
                      />
                    </td>
                  ))}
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

/** The classes a column's heading and cells share: the number is tight, the name reads from its start. */
function cellClass(column: RecordColumn): string | undefined {
  if (column.kind === "number") return "assistant-record-results__number";
  if (column.kind === "name") return "assistant-record-results__name";
  return undefined;
}
