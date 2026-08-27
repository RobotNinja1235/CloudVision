import type { ReactNode } from "react";

/**
 * The exact numbers behind a chart.
 *
 * A bar encodes a value as a length. Reading it back requires seeing the bar,
 * comparing it to an axis, and estimating - which rules out anyone using a
 * screen reader, and gives everyone else an approximation of a number the
 * database computed exactly. A tooltip does not fix that: it needs a pointer,
 * and it shows one value at a time.
 *
 * So every chart on this page ships with its data as a real table. It is
 * collapsed by default because the chart is the point, and it is a plain
 * `<details>` rather than a custom disclosure because the built-in element is
 * already keyboard-operable and already announced correctly.
 */
export function DataTable({
  caption,
  columns,
  rows,
  summary,
}: {
  /** Names the table, so it can be found and announced by what it holds. */
  caption: string;
  columns: string[];
  /** Cell values, already formatted. Row order matches the chart. */
  rows: (string | number)[][];
  /** Optional line below the table, for counts that qualify the numbers. */
  summary?: ReactNode;
}) {
  if (rows.length === 0) {
    return null;
  }
  return (
    <details className="data-table">
      <summary className="data-table__toggle">הצג נתונים</summary>
      <div className="data-table__scroll">
        <table className="dashboard__table">
          <caption className="data-table__caption">{caption}</caption>
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column} scope="col">
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={String(row[0]) + String(index)}>
                {row.map((cell, cellIndex) =>
                  cellIndex === 0 ? (
                    <th key={cellIndex} scope="row">
                      {cell}
                    </th>
                  ) : (
                    <td key={cellIndex}>{cell}</td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {summary ? <p className="data-table__summary">{summary}</p> : null}
    </details>
  );
}
