import { useEffect, useId, useMemo, useRef, type CSSProperties, type ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { BidiText } from "@/components/BidiText";

import type { DashboardPage } from "@/api/dashboards";
import { ModalDialog } from "@/components/ModalDialog";
import { PagerArrow } from "@/features/ai/RecordResultsTable";
import { RecordNumber } from "@/features/statistics/panels";
import { resolveTeamLabel } from "@/features/teams/identity";
import type { RecordsDateKind, RecordsPage, StageKey, StatusRecord } from "@/types/dashboards";

import { formatQuantity, formatStamp, formatTableDuration } from "./format";
import { stateTone } from "@/features/coordination/fieldLayout";

import { ImpactPill, StatusPill } from "./Pills";
import { OpenRecordDialog } from "./OpenRecordDialog";
import { useRegisterRecordList } from "./recordListRegistry";
import { withPlannedDates, withStatus } from "./recordLists";
import { KIND_OF_PAGE, type RecordKind } from "./recordParams";
import {
  useOpenWhenLoaded,
  useRegisterRecordSequence,
  type RecordSequence,
  type SequenceItem,
} from "./recordSequence";
import { useOpenRecord } from "./useOpenRecord";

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
  created: "נפתחה בתאריך",
  planned_start: "התחלה מתוכננת",
  completed: "הסתיים בתאריך",
};

const PAGE = 10;

/**
 * The columns a list can show, and the order a list that names its own columns draws them in. A
 * list that names none gets the number, the name, the team, the Impact when the page has one, what
 * the opened bar measured and the date - as before.
 */
export type RecordColumn =
  | "number"
  | "name"
  | "status"
  | "activity_status"
  | "team"
  | "service"
  | "project"
  | "cluster"
  | "impact"
  | "measure"
  | "nature"
  | "date"
  | "planned_start"
  | "planned_end";

/**
 * The headings of a list that can be ordered: which field each column orders by, which is ordering
 * now and how, and what a press does. A heading is a button for a column that can be ordered by.
 */
export interface RecordsSort {
  /** The field a column orders by, or null for a column that cannot be ordered by. */
  fieldOf: (column: RecordColumn) => string | null;
  active: { field: string; direction: "asc" | "desc" } | null;
  onSort: (field: string) => void;
}

/** The words typed above a list that is a search; the list below follows them. */
export interface RecordsSearch {
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
}

function RecordsSearchBox({ value, onChange, placeholder }: RecordsSearch) {
  const input = useRef<HTMLInputElement>(null);
  // The dialog puts focus on its title as it opens, after this component mounted; the box takes it
  // back so the reader can type at once.
  useEffect(() => {
    const timer = window.setTimeout(() => input.current?.focus(), 0);
    return () => window.clearTimeout(timer);
  }, []);
  return (
    <div className="ops-records__search">
      <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <circle cx="11" cy="11" r="6.5" />
        <path d="M16 16l4.5 4.5" />
      </svg>
      <input
        ref={input}
        type="search"
        value={value}
        placeholder={placeholder}
        aria-label={placeholder}
        autoComplete="off"
        spellCheck={false}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}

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
  columns,
  adjust,
  natureColour,
  nameHeader = "שם",
  search,
  tabBar,
  toolbar,
  sort,
  errorText,
  fixedSize = false,
}: {
  /** What was clicked, in words: a stage, or a team's False Urgent tickets. */
  title: string;
  /** The shape's fill, which the title's badge wears; absent for the neutral blue. */
  colour?: string;
  /** The words' colour on that fill. */
  ink?: string;
  query: UseQueryResult<RecordsPage>;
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
  /** The columns, in order, for a list that says its own; absent: the usual ones. */
  columns?: readonly RecordColumn[];
  /** Changes the columns the list would have drawn (a page that leaves one out or adds one). */
  adjust?: (layout: readonly RecordColumn[]) => readonly RecordColumn[];
  /** The colour a nature has in its chart, by its label: the dot beside it in the nature column. */
  natureColour?: (label: string) => string | undefined;
  /** What the name column is called: a ticket's list says "שם טיקט", an activity's "שם הפעילות". */
  nameHeader?: string;
  /** A list that is a search: the box above it, and what is typed in it. */
  search?: RecordsSearch;
  /** A row of tabs between the header and the search box (the search list's four lists). */
  tabBar?: ReactNode;
  /** What sits under the search box: the deep filter of a search list. */
  toolbar?: ReactNode;
  /** The headings that order the list. Absent: the headings are plain text. */
  sort?: RecordsSort;
  /**
   * Said in place of "the records could not be loaded" when the list was asked for something it
   * cannot do (a filter it refuses): the reason, and no button to ask again - asking again would say
   * the same. It is shown even while the list before it is still on screen.
   */
  errorText?: string | null;
  /** One width and one height whatever the list holds, so switching lists does not resize it. */
  fixedSize?: boolean;
}) {
  const titleId = useId();
  // The record a row opens is the address's (`?problem=<sys_id>`): opening one is an entry in the
  // history, and the list below stays where it was, ready for the way back.
  const open = useOpenRecord();
  useRegisterRecordList();
  const recordKind: RecordKind | null = activity
    ? "activity"
    : detailPage
      ? KIND_OF_PAGE[detailPage]
      : null;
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

  const base: readonly RecordColumn[] = columns ?? [
    "number",
    "name",
    "team",
    ...(showImpact ? (["impact"] as const) : []),
    ...(measured ? (["measure"] as const) : []),
    "date",
  ];
  // Every list says the status of its records (2026-11-20), whatever else its page leaves out.
  const withStatusColumn = withStatus(adjust ? adjust(base) : base, activity !== undefined);
  // And an activity's list always says when it starts and when it ends (2026-11-20).
  const layout =
    activity !== undefined
      ? withPlannedDates(withStatusColumn, data?.date_kind ?? "opened")
      : withStatusColumn;
  const headers: Record<RecordColumn, string> = {
    number: "מספר",
    name: nameHeader,
    status: "סטטוס",
    activity_status: "סטטוס",
    team: "צוות",
    service: "שירות",
    project: "פרויקט",
    cluster: "קלאסטר",
    impact: impactHeader,
    measure: measureHeader ?? "ערך",
    nature: "מהות",
    date: dateHeader,
    planned_start: "תאריך התחלה",
    planned_end: "תאריך סיום",
  };
  // An activity's delay and overrun are the exceptions the Activities tables draw in red.
  const flagged = activity !== undefined && (data?.records ?? []).some(isException);

  // The records of this page, offered to the dialog of whichever one is opened: its arrows step
  // through them, and past the last of a page into the next page of the list.
  const items = useMemo<SequenceItem[]>(
    () =>
      (data?.records ?? []).map((record) => ({
        sysId: record.sys_id,
        number: record.number,
        title: record.short_description,
      })),
    [data?.records],
  );
  const { want } = useOpenWhenLoaded(
    recordKind,
    items,
    !query.isFetching && !query.isPlaceholderData,
  );
  const sequence = useMemo<RecordSequence | null>(
    () =>
      recordKind === null || items.length === 0
        ? null
        : {
            kind: recordKind,
            items,
            first: offset,
            total,
            reach: (direction) => {
              // The page beyond is loaded, and its first (or last) record is opened when it is here.
              want(direction === 1 ? "first" : "last");
              onOffset(Math.max(0, offset + direction * PAGE));
            },
          },
    [recordKind, items, offset, total, want, onOffset],
  );
  useRegisterRecordSequence(sequence);

  // A record of this list's kind is open: it takes the list's place, with a way back to it.
  if (recordKind !== null && open.record?.kind === recordKind) {
    return <OpenRecordDialog kinds={[recordKind]} inList onCloseAll={onClose} />;
  }

  return (
    <ModalDialog
      titleId={titleId}
      onClose={onClose}
      className={`ops-records${fixedSize ? " ops-records--search" : ""}`}
    >
      <header className="ops-records__header">
        {/* First, so on a page that reads right to left it is the rightmost thing in the header. */}
        <button type="button" className="ops-records__close" aria-label="סגירה" onClick={onClose}>
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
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
      </header>

      {tabBar}

      {search ? <RecordsSearchBox {...search} /> : null}

      {toolbar}

      <div className="ops-records__body" aria-busy={busy ? true : undefined}>
        {query.isPending ? (
          <div role="status" className="ops-records__state">
            <span className="visually-hidden">טוען את הרשומות…</span>
            {Array.from({ length: 6 }, (_, index) => (
              <span key={index} className="skeleton ops-records__skeleton" />
            ))}
          </div>
        ) : query.isError && errorText ? (
          <div role="alert" className="ops-records__state">
            <p>{errorText}</p>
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
            {/* A line of its own even when a list of one page has nothing to say: the table starts at
                the same place in every list. */}
            <p className="ops-records__summary">
              {data.records.length === 0
                ? `אין ${noun} להצגה`
                : paged
                  ? `מוצגות ${first}–${last} מתוך ${total} ${noun}`
                  : null}
            </p>
            <div className="ops-records__scroll" role="region" aria-label="טבלת רשומות">
              <table className="ops-records__table" data-kind={recordKind ?? undefined}>
                <colgroup>
                  {layout.map((column) => (
                    <col key={column} data-column={column} />
                  ))}
                </colgroup>
                <thead>
                  <tr>
                    {layout.map((column) => {
                      const field = sort?.fieldOf(column) ?? null;
                      const direction =
                        field !== null && sort?.active?.field === field
                          ? sort.active.direction
                          : null;
                      return (
                        <th
                          key={column}
                          scope="col"
                          data-align={column === "name" ? "start" : undefined}
                          aria-sort={
                            field === null
                              ? undefined
                              : direction === "asc"
                                ? "ascending"
                                : direction === "desc"
                                  ? "descending"
                                  : "none"
                          }
                        >
                          {field !== null && sort ? (
                            <button
                              type="button"
                              className="ops-records__sort"
                              data-direction={direction ?? undefined}
                              title={SORT_TITLES[direction ?? "none"]}
                              onClick={() => sort.onSort(field)}
                            >
                              <span>{headers[column]}</span>
                              <SortMark direction={direction} />
                            </button>
                          ) : (
                            headers[column]
                          )}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  {data.records.map((record) => (
                    <RecordRow
                      key={record.sys_id}
                      record={record}
                      layout={layout}
                      headers={headers}
                      flagged={flagged}
                      recordUrl={recordUrl}
                      timezone={timezone}
                      natureColour={natureColour}
                      onOpen={
                        recordKind
                          ? () =>
                              open.open(recordKind, record.sys_id, {
                                number: record.number,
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
            ) : (
              <div className="ops-records__spacer" aria-hidden="true" />
            )}
          </>
        ) : null}
      </div>
    </ModalDialog>
  );
}

/** What a press on a heading does, said before it is pressed: ascending, then descending, then off. */
const SORT_TITLES = {
  none: "מיון בסדר עולה",
  asc: "ממוין בסדר עולה - לחיצה למיון בסדר יורד",
  desc: "ממוין בסדר יורד - לחיצה לביטול המיון",
} as const;

/** Two small arrows: the one the list is ordered by is drawn solid, both are faint when it is not. */
function SortMark({ direction }: { direction: "asc" | "desc" | null }) {
  return (
    <svg
      className="ops-records__sort-mark"
      viewBox="0 0 10 14"
      aria-hidden="true"
      focusable="false"
    >
      <path d="M5 1L9 6H1z" data-on={direction === "asc" ? "true" : undefined} />
      <path d="M5 13L1 8h8z" data-on={direction === "desc" ? "true" : undefined} />
    </svg>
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

/** A delay or an overrun, which the Activities tables draw in red. */
function isException(record: StatusRecord): boolean {
  return record.quantity != null && (record.unit === "seconds" || record.unit === "percent");
}

function RecordRow({
  record,
  layout,
  headers,
  flagged,
  recordUrl,
  timezone,
  natureColour,
  onOpen,
}: {
  record: StatusRecord;
  layout: readonly RecordColumn[];
  /** The heading of every column: a cell carries its own, for the list that is drawn as cards. */
  headers: Record<RecordColumn, string>;
  flagged: boolean;
  recordUrl: (sysId: string) => string | null;
  timezone: string;
  natureColour?: (label: string) => string | undefined;
  onOpen?: () => void;
}) {
  const cell = (column: RecordColumn) => {
    switch (column) {
      case "number":
        return (
          <RecordNumber number={record.number ?? record.sys_id} href={recordUrl(record.sys_id)} />
        );
      case "name":
        return <BidiText className="ops-clip">{record.short_description ?? "—"}</BidiText>;
      case "status":
        return record.state_label ? (
          <StatusPill
            statusKey={(record.state_key ?? null) as StageKey | null}
            label={record.state_label}
            value={record.state_label}
          />
        ) : (
          "—"
        );
      case "activity_status":
        return record.state_label ? (
          <span
            className={`coord-state coord-state--${stateTone(record.state_value ?? null)}`}
            title={record.state_label}
          >
            {record.state_label}
          </span>
        ) : (
          "—"
        );
      case "team":
        return <BidiText className="ops-clip">{resolveTeamLabel(record)}</BidiText>;
      case "service":
        return <BidiText className="ops-clip">{record.service ?? "—"}</BidiText>;
      case "project":
        return <BidiText className="ops-clip">{record.project ?? "—"}</BidiText>;
      case "cluster":
        return <BidiText className="ops-clip">{record.cluster ?? "—"}</BidiText>;
      case "impact":
        return <ImpactPill impact={record.impact} label={record.impact_label} />;
      case "measure":
        return flagged && isException(record) ? (
          <span className="top-table__flag top-table__flag-chip">
            <bdi>{measureText(record)}</bdi>
          </span>
        ) : (
          <bdi>{measureText(record)}</bdi>
        );
      case "nature": {
        const colour = record.nature_label ? natureColour?.(record.nature_label) : undefined;
        return (
          <span className="ops-records__nature">
            {colour ? (
              <span
                className="ops-records__nature-dot"
                style={{ backgroundColor: colour }}
                aria-hidden="true"
              />
            ) : null}
            <BidiText className="ops-clip">{record.nature_label ?? "—"}</BidiText>
          </span>
        );
      }
      case "date":
        return <bdi>{formatStamp(record.date, timezone)}</bdi>;
      case "planned_start":
        return <bdi>{formatStamp(record.planned_start ?? null, timezone)}</bdi>;
      case "planned_end":
        return <bdi>{formatStamp(record.planned_end ?? null, timezone)}</bdi>;
    }
  };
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
      {layout.map((column) => (
        <td
          key={column}
          data-column={column}
          data-label={headers[column]}
          data-align={column === "name" ? "start" : undefined}
          title={
            column === "name"
              ? (record.short_description ?? undefined)
              : column === "team"
                ? resolveTeamLabel(record)
                : column === "cluster"
                  ? (record.cluster ?? undefined)
                  : undefined
          }
        >
          {cell(column)}
        </td>
      ))}
    </tr>
  );
}
