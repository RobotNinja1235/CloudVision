import type { ReactNode } from "react";

import { BidiText } from "@/components/BidiText";

import { useRowSequence, type RowStepping } from "./recordSequence";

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

/** A cell that is plain text (a team's name, say) is written the way its script reads. */
function bidiCell(content: ReactNode): ReactNode {
  return typeof content === "string" ? <BidiText>{content}</BidiText> : content;
}

export function RankingTable<T extends { sys_id: string }>({
  rows,
  columns,
  caption,
  onRowClick,
  stepping,
}: {
  rows: readonly T[];
  columns: readonly RankingColumn<T>[];
  /** What the table is, for a screen reader; the visible title is the bar above it. */
  caption: string;
  /**
   * Makes every row a button that opens the record in full. The number is still a link to the
   * source system, and following it does not open the row.
   */
  onRowClick?: (row: T) => void;
  /**
   * Makes the rows a list the open record can be stepped through: the kind of record they are and
   * what a dialog may show of one while it loads. The arrows of the opened record's dialog then
   * go to the row before and after it.
   */
  stepping?: RowStepping<T>;
}) {
  const raise = useRowSequence(rows, stepping);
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
                  key={column.key}
                  // The figure's name, said on the cell: on a phone a row is a card and the heading
                  // row is gone (`mobile.css`).
                  data-label={column.header}
                  data-align={column.align ?? "center"}
                  title={column.title?.(row) ?? undefined}
                >
                  {bidiCell(column.cell(row))}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
