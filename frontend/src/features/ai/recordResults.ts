import type { AssistantSource, NameFilter } from "@/types/assistant";

export const RECORD_TABLES: Record<string, string> = {
  change_request: "פעילויות",
  incident: "טיקטים",
  problem: "תקלות",
  sc_req_item: "בקשות",
};

/** How many records one page of a table shows. The server pages in the same size. */
export const RECORD_PAGE_SIZE = 10;

export function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function listedRows(source: AssistantSource): Record<string, unknown>[] {
  if (
    source.evidence_type !== "structured" ||
    source.operation !== "list_records" ||
    !source.source_table ||
    !(source.source_table in RECORD_TABLES) ||
    !Array.isArray(source.value)
  ) {
    return [];
  }
  return source.value.filter(
    (row): row is Record<string, unknown> => typeof row === "object" && row !== null,
  );
}

/** The name searches a listing was computed under, the ones that say what the name *has*. */
export function nameSearches(source: AssistantSource): NameFilter[] {
  const names = source.filters?.names;
  if (!Array.isArray(names)) return [];
  return names.filter(
    (match) => !match.negate && typeof match.term === "string" && match.term.trim() !== "",
  );
}

/** A piece of a record's name, and whether a name search is what put the record on the page. */
export interface NameSegment {
  text: string;
  matched: boolean;
}

/**
 * A record's name cut into the words a name search matched and the rest.
 *
 * "שמתחילות ב" marks the start, "שנגמרות ב" the end and "שמכילות" the first place the words occur,
 * as the query compared them: without regard to case. A name the words cannot be found in whole is
 * returned unmarked - the table never claims a match it cannot show.
 */
export function nameSegments(name: string, matches: NameFilter[]): NameSegment[] {
  const lower = name.toLowerCase();
  // A few letters change length when lowered; their positions would no longer line up.
  if (lower.length !== name.length) return [{ text: name, matched: false }];

  const ranges: Array<[number, number]> = [];
  for (const { mode, term } of matches) {
    const needle = term.trim().toLowerCase();
    if (!needle) continue;
    let start = -1;
    if (mode === "starts") start = lower.startsWith(needle) ? 0 : -1;
    else if (mode === "ends") start = lower.endsWith(needle) ? lower.length - needle.length : -1;
    else if (mode === "equals") start = lower === needle ? 0 : -1;
    else start = lower.indexOf(needle);
    if (start >= 0) ranges.push([start, start + needle.length]);
  }
  if (ranges.length === 0) return [{ text: name, matched: false }];

  ranges.sort((a, b) => a[0] - b[0]);
  const merged: Array<[number, number]> = [];
  for (const range of ranges) {
    const last = merged[merged.length - 1];
    if (last && range[0] <= last[1]) last[1] = Math.max(last[1], range[1]);
    else merged.push([range[0], range[1]]);
  }

  const segments: NameSegment[] = [];
  let cursor = 0;
  for (const [from, to] of merged) {
    if (from > cursor) segments.push({ text: name.slice(cursor, from), matched: false });
    segments.push({ text: name.slice(from, to), matched: true });
    cursor = to;
  }
  if (cursor < name.length) segments.push({ text: name.slice(cursor), matched: false });
  return segments;
}

/**
 * The status of a record as the dashboards say it, and whether that is a word.
 *
 * A request has no verified status names, so it is shown as the original ServiceNow number -
 * exactly what the requests dashboard does. `named` tells the table which of the two it is
 * showing, so the number can say what it is.
 */
export function recordStatus(row: Record<string, unknown>): { label: string; named: boolean } {
  const label = text(row.state_label);
  if (label) return { label, named: true };
  const state = row.state;
  if (typeof state === "number" || (typeof state === "string" && state.trim() !== "")) {
    return { label: String(state).trim(), named: false };
  }
  return { label: "—", named: false };
}

/** The numbers (or ids) the table already shows, so the same rows are not read out twice. */
function listedNumbers(listedSources: AssistantSource[]): Set<string> {
  return new Set(
    listedSources.flatMap((source) =>
      listedRows(source)
        .map((row) => text(row.number) || text(row.sys_id))
        .filter(Boolean),
    ),
  );
}

function isListedRow(line: string, numbers: Set<string>): boolean {
  const match = /^- ([^:]+):/.exec(line);
  return match !== null && numbers.has((match[1] ?? "").trim());
}

/** The citation remains in the evidence payload, but is not a user-facing name. */
function withoutCitations(answer: string): string {
  return answer.replace(/\s*\[(?:S|Q)\d+\]/g, "").trim();
}

/** The citation remains in the evidence payload, but is not a user-facing name. */
export function readableAnswer(answer: string, listedSources: AssistantSource[]): string {
  const numbers = listedNumbers(listedSources);
  return withoutCitations(
    answer
      .split("\n")
      .filter((line) => !isListedRow(line, numbers))
      .join("\n"),
  );
}

/**
 * An answer around its table: what comes before the rows, and what comes after them.
 *
 * The rows are the table's own lines, drawn as a table by the page. The line that presents the
 * table stays above it, and the summary stays below it - so a page that has the table reads as
 * "line, table, summary", and one that has no table reads as the same text.
 */
export function splitAnswer(
  answer: string,
  listedSources: AssistantSource[],
): { before: string; after: string } {
  const numbers = listedNumbers(listedSources);
  const lines = answer.split("\n");
  const rowAt = lines.flatMap((line, index) => (isListedRow(line, numbers) ? [index] : []));
  if (rowAt.length === 0) {
    return { before: withoutCitations(answer), after: "" };
  }
  const first = rowAt[0] as number;
  const last = rowAt[rowAt.length - 1] as number;
  const before = lines.slice(0, first).join("\n");
  const after = [
    ...lines.slice(first, last + 1).filter((line) => !isListedRow(line, numbers)),
    ...lines.slice(last + 1),
  ].join("\n");
  return { before: withoutCitations(before), after: withoutCitations(after) };
}
