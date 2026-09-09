import type { ReactNode } from "react";

import type { TimeAxis } from "@/types/analytics";
import { AXIS_LABELS } from "@/types/analytics";

/**
 * The frame every dashboard panel renders inside, and its states.
 *
 * The states matter more than the frame. A chart drawn from an empty array is
 * indistinguishable from a chart of real zeroes, and a chart still holding the
 * previous range's numbers is indistinguishable from one showing the new
 * range - so loading, empty and error are rendered *instead of* the chart,
 * never behind or beneath it.
 *
 * Each panel also names the timestamp it filtered on. Two panels here answer
 * questions about different populations by design, and without that label the
 * numbers beside each other look like they should add up.
 */
export function Panel({
  title,
  axis,
  note,
  isLoading,
  error,
  onRetry,
  isEmpty,
  emptyMessage = "אין נתונים בטווח שנבחר.",
  children,
}: {
  title: string;
  axis?: TimeAxis;
  note?: string;
  isLoading: boolean;
  error: unknown;
  onRetry: () => void;
  isEmpty: boolean;
  emptyMessage?: string;
  children: ReactNode;
}) {
  return (
    <section className="panel" aria-label={title}>
      <header className="panel__header">
        <h2 className="panel__title">{title}</h2>
        {axis ? <span className="panel__axis">{AXIS_LABELS[axis]}</span> : null}
      </header>
      {note ? <p className="panel__note">{note}</p> : null}

      {isLoading ? (
        // A placeholder the shape of the chart, not a chart of zeroes: zeroes
        // are a claim about the data, and a bare line of text lets the page
        // jump by the height of a panel when the answer lands.
        <div className="panel__loading" role="status" aria-label="טוען…">
          <span className="skeleton panel__loading-bar" />
          <span className="skeleton panel__loading-bar panel__loading-bar--short" />
          <span className="skeleton panel__loading-bar" />
          <span className="visually-hidden">טוען…</span>
        </div>
      ) : error ? (
        <div className="panel__state panel__state--error" role="alert">
          <p>לא הצלחתי לטעון את הנתונים.</p>
          <button type="button" className="panel__retry" onClick={onRetry}>
            נסה שוב
          </button>
        </div>
      ) : isEmpty ? (
        <p className="panel__state">{emptyMessage}</p>
      ) : (
        children
      )}
    </section>
  );
}

/**
 * What a panel's population actually contains.
 *
 * Used where the honest answer is surprising - most of all on the scheduled
 * axis, which counts activities that were planned and then cancelled. That is
 * the right population for a question about planning, but nobody would assume
 * it from a bar chart, so the panel says it in words.
 *
 * This replaced a count of "records excluded from this range for want of a
 * timestamp". That number could not be true: a record with no timestamp has no
 * position on the axis, so no range includes or excludes it - and the count
 * never changed when the range did.
 */
export function PopulationNote({ children }: { children: ReactNode }) {
  return <p className="panel__population">{children}</p>;
}
