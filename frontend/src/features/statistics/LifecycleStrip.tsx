import type { ReactNode } from "react";

/**
 * The lifecycle strip: how many records sit at each stage.
 *
 * The Change dashboard's chevrons and terminal circle, drawn from a list of
 * stages so Tickets, Requests and Faults can show the same picture of their own
 * lifecycle. Running right to left: the page is RTL and so is the process, and
 * each chevron points the way the reader is already moving.
 *
 * A stage is a count and a label. It is a link into the source system when the
 * caller can build one and plain text when it cannot, because a link to nowhere
 * looks like it should work.
 *
 * `tone` is the stage's colour, chosen by the caller from the five the product
 * has approved. Colour is never the only signal: every stage carries its label
 * and its count, and a linked one carries both in its accessible name.
 */

/**
 * The approved stage colours.
 *
 * The first five are the Change dashboard's and are addressed by the rules the Change strip
 * owns. The last five are the Tickets, Requests and Problems rails' - named for the colour the
 * design draws, because on those pages the colour *is* the stage's identity - and nothing but
 * those pages' stylesheet addresses them.
 */
export type StageTone =
  | "open"
  | "approve"
  | "execute"
  | "progress"
  | "done"
  | "red"
  | "yellow"
  | "blue"
  | "green"
  | "orange";

export interface LifecycleStage {
  /** Stable identity for the stage's key and its tests. */
  key: string;
  label: string;
  count: number;
  tone: StageTone;
  /** A line of small print under the label. */
  footnote?: string;
  /** This stage's share of the records, already written - `(27%)`. Under the label. */
  percent?: string;
  /** The last stage is drawn as a circle set apart from the chain. */
  terminal?: boolean;
  /** Where the stage opens in the source system, or null/absent for none. */
  href?: string | null;
  /** The accessible name of a linked stage. */
  linkLabel?: string;
  /**
   * Makes the stage a button, for a dashboard whose stages open a list of the
   * records behind them rather than a page in the source system. The name is
   * `selectLabel`, because "3" and "In Progress" are not what the button does.
   */
  onSelect?: () => void;
  selectLabel?: string;
  /** Carried onto the shape for the one dashboard whose stylesheet addresses it. */
  dataState?: number;
}

export function LifecycleStrip({
  label,
  title,
  stages,
  isError,
  isLoading = false,
  emptyMessage,
  errorMessage,
  onRetry,
  className,
  children,
}: {
  /** The card's accessible name. */
  label: string;
  /**
   * The card's visible heading. Absent means *no heading element*, not an empty
   * one: an unnamed `<h2>` is a stop on the heading tour that announces nothing.
   */
  title?: string;
  stages: LifecycleStage[];
  isError: boolean;
  /**
   * While the counts are on their way the stages say so. A zero would be a claim
   * about the data - "nothing is at this stage" - made before the data exists.
   */
  isLoading?: boolean;
  /**
   * What to say when there are no stages at all - a dashboard whose stages are
   * whatever states its data holds has none when the data holds nothing. Without
   * it the strip is drawn empty, which looks like a failure to draw.
   */
  emptyMessage?: string;
  errorMessage: string;
  onRetry?: () => void;
  /** A page's own class on the card, for the rules only that page's strip follows. */
  className?: string;
  /** Whatever belongs in the card beneath the strip - the page's key figures. */
  children?: ReactNode;
}) {
  return (
    <section className={`panel lifecycle${className ? ` ${className}` : ""}`} aria-label={label}>
      {title ? (
        <header className="panel__header">
          <h2 className="panel__title">{title}</h2>
        </header>
      ) : null}
      {isError ? (
        <div className="panel__state panel__state--error" role="alert">
          <p>{errorMessage}</p>
          {onRetry ? (
            <button type="button" className="panel__retry" onClick={onRetry}>
              נסה שוב
            </button>
          ) : null}
        </div>
      ) : stages.length === 0 && emptyMessage && !isLoading ? (
        <p className="panel__state">{emptyMessage}</p>
      ) : (
        <ol className={`lifecycle__flow${stages.length <= 3 ? " lifecycle__flow--few" : ""}`}>
          {stages.map((stage) => {
            const body = (
              <>
                <span className="lifecycle__count">{isLoading ? "…" : stage.count}</span>
                <span className="lifecycle__label">{stage.label}</span>
                {stage.percent && !isLoading ? (
                  <span className="lifecycle__percent">{stage.percent}</span>
                ) : null}
                {stage.footnote ? (
                  <span className="lifecycle__footnote">{stage.footnote}</span>
                ) : null}
              </>
            );
            const shapeClass = `lifecycle__shape lifecycle__shape--${
              stage.terminal ? "circle" : "arrow"
            }`;
            const data = {
              "data-tone": stage.tone,
              ...(stage.dataState === undefined ? {} : { "data-u-state": stage.dataState }),
            };

            return (
              <li
                key={stage.key}
                className={`lifecycle__stage${stage.terminal ? " lifecycle__stage--terminal" : ""}`}
              >
                {/* The terminal stage is a circle set apart from the chain, so
                    the strip needs something to reach it with. A drawn bar
                    rather than a border on the circle: the gap is wider than a
                    border and the reference shows it in the stage's own grey. */}
                {stage.terminal ? <span className="lifecycle__link" aria-hidden="true" /> : null}
                {stage.onSelect ? (
                  <button
                    type="button"
                    className={shapeClass}
                    onClick={stage.onSelect}
                    aria-label={stage.selectLabel}
                    {...data}
                  >
                    {body}
                  </button>
                ) : stage.href ? (
                  <a
                    className={shapeClass}
                    href={stage.href}
                    target="_blank"
                    // `noopener` matters: without it the opened tab gets a
                    // handle back to this one and can navigate it.
                    rel="noopener noreferrer"
                    aria-label={isLoading ? undefined : stage.linkLabel}
                    {...data}
                  >
                    {body}
                  </a>
                ) : (
                  <div className={shapeClass} {...data}>
                    {body}
                  </div>
                )}
              </li>
            );
          })}
        </ol>
      )}
      {children}
    </section>
  );
}
