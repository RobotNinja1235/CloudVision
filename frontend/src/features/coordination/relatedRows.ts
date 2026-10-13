import type { RecordSection, RelatedRow, RelatedSection } from "@/types/coordination";

/**
 * The rows a record carried for a section, then the rows loaded after them - each
 * row once, in the place it first appeared.
 *
 * Once only because the table can move under a reader: a row inserted above the
 * ones already shown pushes the last of them into the next page, and the same row
 * must not be drawn twice.
 */
export function mergeRows(
  first: readonly RelatedRow[],
  pages: readonly RelatedSection[],
): RelatedRow[] {
  const seen = new Set<string>();
  const rows: RelatedRow[] = [];
  for (const row of [...first, ...pages.flatMap((page) => page.rows)]) {
    if (seen.has(row.sys_id)) continue;
    seen.add(row.sys_id);
    rows.push(row);
  }
  return rows;
}

/**
 * How a column's values want to be set, decided from the values themselves:
 *
 * - `number` - a figure: every value is a short number (an order, a severity). Centred, on one line;
 * - `short` - a word or two (a status, a team, a type, a phone number). Kept on one line, so the
 *   column is as wide as its longest value and never wraps a word;
 * - `text` - a sentence or more (an action, a risk, a comment). Given room to read and wrapped at
 *   word boundaries; the column takes whatever width the short ones leave.
 *
 * The labels on the instance are the company's own and the values are free text, so no column is
 * known to be one or the other in advance.
 */
export type ColumnShape = "number" | "short" | "text";

/** Past this many characters a value is read as a sentence, not as a label. */
export const SHORT_VALUE_LENGTH = 16;
const FIGURE = /^-?\d+(?:[.,]\d+)?$/;
const FIGURE_LENGTH = 6;

export function columnShape(values: readonly (string | null)[]): ColumnShape {
  const present = values.map((value) => (value ?? "").trim()).filter((value) => value !== "");
  if (present.length === 0) return "short";
  if (present.every((value) => FIGURE.test(value) && value.length <= FIGURE_LENGTH))
    return "number";
  return present.every((value) => [...value].length <= SHORT_VALUE_LENGTH) ? "short" : "text";
}

/**
 * A section and the sections drawn inside its card. A section the server marks `attached` -
 * the total of the rollback steps - belongs to the one before it: it is drawn under it, after a
 * dashed divider, in the same card. One with nothing before it to belong to stands on its own.
 */
export interface SectionGroup {
  main: RecordSection;
  attached: RecordSection[];
}

export function groupSections(sections: readonly RecordSection[]): SectionGroup[] {
  const groups: SectionGroup[] = [];
  for (const section of sections) {
    const previous = groups[groups.length - 1];
    if (section.layout === "attached" && previous) previous.attached.push(section);
    else groups.push({ main: section, attached: [] });
  }
  return groups;
}
