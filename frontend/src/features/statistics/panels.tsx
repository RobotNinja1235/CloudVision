import { useState, type ReactNode } from "react";

import { ChevronIcon } from "@/features/changes/icons";
import { bidiDir } from "@/components/bidi";
import { useRowSequence, type RowStepping } from "@/features/dashboards/recordSequence";

/**
 * The cards every Cloud Statistics page is built from.
 *
 * They were the Change dashboard's own - a titled card with its loading, empty
 * and error states, and the collapsible Top table inside it - and the other
 * three dashboards are now built from the same pieces, so they live here rather
 * than in a feature that the others would have to reach into.
 *
 * Nothing in this file knows what a row is. A caller hands over its columns and
 * its states, and the card says what is true of them: a failure, a quiet range
 * and a pending request are three different things and never the same sentence.
 */

/** Which population a card describes: the chosen range, or the state of things right now. */
export type CardScope = "range" | "now";

const SCOPE_LABELS: Record<CardScope, string> = {
  range: "בטווח שנבחר",
  now: "מצב נוכחי",
};

function ScopeBadge({ scope, className = "" }: { scope: CardScope; className?: string }) {
  return (
    <span className={`panel__badge${className}`} data-scope={scope}>
      {SCOPE_LABELS[scope]}
    </span>
  );
}

/** The colour a status wears: the one its shape wears on the page's rail. Gray is "not narrowed". */
export type StatusTone = "green" | "orange" | "gray";

/**
 * Which records a chart is about, said in the card's top corner (the owner, 2026-10-27): the status
 * every record in the chart and in the table under it is in - "נסגרו", "בתחקור", "הסתיימו" - or
 * "כל הסטטוסים" where the card is not narrowed by one. The colour is the status's own on the page.
 */
export interface PanelStatus {
  label: string;
  tone: StatusTone;
}

/**
 * How much the chart rests on, said in its bottom corner: `סה"כ 185 TB`, `סה"כ 124 טיקטים`. `value`
 * is the figure with its unit when it has one; `noun` follows it when it is a count of records.
 */
export interface PanelTotal {
  value: string;
  noun?: string;
}

function StatusChip({ status }: { status: PanelStatus }) {
  return (
    <span className="panel__status" data-tone={status.tone} title="הסטטוס של הרשומות בכרטיס">
      {status.label}
    </span>
  );
}

function TotalTile({ total }: { total: PanelTotal }) {
  // A count of records is one sentence, `סה"כ 124 טיקטים`; a quantity has a unit that is not
  // Hebrew (`53.7 GB`), which is isolated so it reads as one figure inside the Hebrew line.
  return (
    <p className="panel__total">
      {total.noun ? (
        `סה"כ ${total.value} ${total.noun}`
      ) : (
        <>
          {'סה"כ '}
          <bdi>{total.value}</bdi>
        </>
      )}
    </p>
  );
}

/**
 * A card with a title, a muted subtitle, and its own loading/error states.
 *
 * `children` are gated on the card's own query. `footer` is not, and that is the
 * whole point of it: the Top table beneath a chart reads a *different* endpoint,
 * and gating it on the chart's query made one request's outcome stand in for the
 * other's. A card is a layout, not a claim that everything inside it came from
 * one call.
 *
 * `scope` says which population the card describes - the selected range or the
 * state of things right now - because two cards side by side can answer
 * different questions and nothing in a bar chart reveals it.
 */
export function ChartPanel({
  title,
  subtitle,
  icon,
  scope,
  status,
  total,
  titleMark,
  action,
  note,
  isLoading,
  isError,
  isEmpty,
  emptyMessage = "אין נתונים בטווח שנבחר.",
  onRetry,
  children,
  footer,
}: {
  title: string;
  subtitle?: string;
  icon?: ReactNode;
  scope?: CardScope;
  /** The status of every record the card is about, in the card's top corner. */
  status?: PanelStatus;
  /** How much the chart rests on, in the chart's bottom corner; only while the chart is drawn. */
  total?: PanelTotal;
  /** A small mark beside the title, such as the one that says a model made the figures. */
  titleMark?: ReactNode;
  /** Something the card offers beside its title - closing it, for a drill-down. */
  action?: ReactNode;
  /** A sentence of context under the header - what the numbers are not. */
  note?: ReactNode;
  isLoading: boolean;
  isError: boolean;
  isEmpty: boolean;
  emptyMessage?: string;
  onRetry?: () => void;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <section className="panel" aria-label={title}>
      <header className="panel__header">
        {/* Before the title, so the mark sits at the leading edge of the
            heading line as it does in the reference. */}
        {icon}
        <h2 className="panel__title">{title}</h2>
        {titleMark}
        {scope ? <ScopeBadge scope={scope} /> : null}
        {status ? <StatusChip status={status} /> : null}
        {action ? <div className="panel__action">{action}</div> : null}
        {subtitle ? <p className="panel__subtitle">{subtitle}</p> : null}
      </header>
      {note ? <p className="panel__note">{note}</p> : null}
      {isError ? (
        // A failure and an empty result are different states and stay
        // different: turning one into the other hides an outage as a quiet
        // zero.
        <div className="panel__state panel__state--error" role="alert">
          <p>לא ניתן לטעון את הנתונים.</p>
          {onRetry ? (
            <button type="button" className="panel__retry" onClick={onRetry}>
              נסה שוב
            </button>
          ) : null}
        </div>
      ) : isLoading ? (
        <p className="panel__state" role="status">
          טוען…
        </p>
      ) : isEmpty ? (
        <p className="panel__state">{emptyMessage}</p>
      ) : total ? (
        // The frame is only there when there is a total to put in its corner: a card that says
        // none keeps exactly the markup it had.
        <div className="panel__frame">
          {children}
          <TotalTile total={total} />
        </div>
      ) : (
        children
      )}
      {footer}
    </section>
  );
}

/**
 * The Top table's own titled section, open by default.
 *
 * Open, because the reference shows the rows: they are half of what each
 * analytics card is for, and a reader who has to click to see them will mostly
 * not. Still collapsible, because the table is long and the cards are meant to
 * be comparable side by side.
 *
 * The heading is a button rather than a heading with a button in it, so the
 * whole bar is the target and its accessible name is the title a reader sees.
 */
export function TopPanel({
  title,
  scope,
  children,
}: {
  title: string;
  scope?: CardScope;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(true);
  return (
    <section className="top-panel">
      <button
        type="button"
        className="top-panel__toggle"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        <span className="top-panel__title">{title}</span>
        {scope ? <ScopeBadge scope={scope} className=" top-panel__badge" /> : null}
        <ChevronIcon className={`top-panel__chevron${open ? "" : " top-panel__chevron--closed"}`} />
      </button>
      {open ? <div className="top-panel__body">{children}</div> : null}
    </section>
  );
}

export interface TopColumn<T> {
  header: string;
  cell: (row: T) => ReactNode;
  /** Marks the column the panel is ranked by; drawn in the alert colour. */
  flag?: boolean;
}

/**
 * The Top table, answering for its own request.
 *
 * Three states, because they mean different things to whoever is looking: a
 * failure is an outage to chase, no rows is a quiet range, and pending is
 * neither. A failed request must not be displayed as the sentence "nothing
 * happened in the selected range" - that is a claim about the data, and it would
 * be made with no data at all.
 *
 * Deliberately not worded like the card's own error. An operator seeing a chart
 * drawn above and an error below should be able to tell which of the two
 * requests failed.
 */
export function TopSection<T extends { sys_id: string }>({
  isPending,
  isError,
  rows,
  columns,
  variant,
  errorMessage,
  emptyMessage,
  onRetry,
  onRowClick,
  stepping,
}: {
  isPending: boolean;
  isError: boolean;
  rows: T[];
  columns: TopColumn<T>[];
  /** Which table this is; they size their columns differently. */
  variant: string;
  errorMessage: string;
  emptyMessage: string;
  onRetry?: () => void;
  /** Makes every row a button that opens the record. The number stays a link. */
  onRowClick?: (row: T) => void;
  /** What the rows are, so the opened record's dialog can step through them with its arrows. */
  stepping?: RowStepping<T>;
}) {
  if (isError) {
    return (
      <div className="panel__state panel__state--error" role="alert">
        <p>{errorMessage}</p>
        {onRetry ? (
          <button type="button" className="panel__retry" onClick={onRetry}>
            נסה שוב
          </button>
        ) : null}
      </div>
    );
  }
  if (isPending) {
    return (
      <p className="panel__state" role="status">
        טוען…
      </p>
    );
  }
  return (
    <TopTable
      rows={rows}
      columns={columns}
      variant={variant}
      emptyMessage={emptyMessage}
      onRowClick={onRowClick}
      stepping={stepping}
    />
  );
}

function TopTable<T extends { sys_id: string }>({
  rows,
  columns,
  variant,
  emptyMessage,
  onRowClick,
  stepping,
}: {
  rows: T[];
  columns: TopColumn<T>[];
  variant: string;
  emptyMessage: string;
  onRowClick?: (row: T) => void;
  stepping?: RowStepping<T>;
}) {
  const raise = useRowSequence(rows, stepping);
  if (rows.length === 0) {
    return <p className="panel__state">{emptyMessage}</p>;
  }
  return (
    <div className="table-scroll">
      <table className={`top-table top-table--${variant}`}>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.header} scope="col">
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={row.sys_id}
              className={onRowClick ? "ops-row-button" : undefined}
              tabIndex={onRowClick ? 0 : undefined}
              onClick={
                onRowClick
                  ? (event) => {
                      if ((event.target as HTMLElement).closest("a")) return;
                      raise();
                      onRowClick(row);
                    }
                  : undefined
              }
              onKeyDown={
                onRowClick
                  ? (event) => {
                      if (event.target !== event.currentTarget) return;
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        raise();
                        onRowClick(row);
                      }
                    }
                  : undefined
              }
            >
              {columns.map((column) => (
                <td
                  key={column.header}
                  // Said on the cell, so a phone - where a row is a card, not a line of a table - can
                  // put each figure's name beside it (`mobile.css`).
                  data-label={column.header}
                  className={column.flag ? "top-table__flag" : undefined}
                >
                  {column.flag ? (
                    <span className="top-table__flag-chip">{column.cell(row)}</span>
                  ) : (
                    column.cell(row)
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * The record number, as a link into the ServiceNow form.
 *
 * Plain text when no instance is configured, for the same reason the lifecycle
 * strip drops its links: a link to nowhere looks like it should work.
 */
export function RecordNumber({ number, href }: { number: string | null; href: string | null }) {
  if (!number) return <>—</>;
  if (!href) return <>{number}</>;
  return (
    <a className="top-table__record" href={href} target="_blank" rel="noopener noreferrer">
      {number}
    </a>
  );
}

/**
 * A record's own words, on two lines.
 *
 * Real descriptions are a sentence long and the table is meant to be scanned
 * across two cards at once, so the column takes the largest share of the table
 * and clips what still does not fit. The full text stays reachable: it is the
 * element's `title`, and the row's number links to the record that carries it.
 */
export function Description({ text }: { text: string | null }) {
  if (!text) return <>—</>;
  return (
    <span className="top-table__description" title={text} dir={bidiDir(text)}>
      {text}
    </span>
  );
}
