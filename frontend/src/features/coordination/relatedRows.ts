import type { RelatedRow, RelatedSection } from "@/types/coordination";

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
