import type { ReactNode } from "react";

/**
 * The table under a chart: the records behind the figure above it.
 *
 * Columns are declared with their own width, because the tables are read across two cards at once
 * and a column that moves with its content makes the two impossible to compare. The text columns
 * clip and keep their full text as the cell's `title`; the record number is a link into the source
 * system, and the ranked figure is the chip the Top tables use.
 */

export interface RankingColumn<T> {
  key: string;
  header: string;
  cell: (row: T) => ReactNode;
  /** A CSS width: a share of the table, or a length. The remaining columns share what is left. */
  width?: string;
  /**
   * Where the column's text sits. Centred by default, as the references draw the short values;
   * the one column of running text (a title, a name) starts at the leading edge.
   */
  align?: "start" | "center";
  /** The row's full text for this column, as the cell's tooltip when the cell may clip. */
  title?: (row: T) => string | null | undefined;
}

export function RankingTable<T extends { sys_id: string }>({
  rows,
  columns,
  caption,
}: {
  rows: readonly T[];
  columns: readonly RankingColumn<T>[];
  /** What the table is, for a screen reader; the visible title is the bar above it. */
  caption: string;
}) {
  return (
    <div className="table-scroll">
      <table className="top-table ops-table">
        <caption className="visually-hidden">{caption}</caption>
        <colgroup>
          {columns.map((column) => (
            <col key={column.key} style={column.width ? { width: column.width } : undefined} />
          ))}
        </colgroup>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column.key} scope="col" data-align={column.align ?? "center"}>
                {column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.sys_id}>
              {columns.map((column) => (
                <td
                  key={column.key}
                  data-align={column.align ?? "center"}
                  title={column.title?.(row) ?? undefined}
                >
                  {column.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
