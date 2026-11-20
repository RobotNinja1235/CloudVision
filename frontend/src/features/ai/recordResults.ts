import type {
  AssistantSource,
  NameFilter,
  RecordCellKind,
  RecordColumn,
  StatusGroup,
} from "@/types/assistant";

export const RECORD_TABLES: Record<string, string> = {
  change_request: "פעילויות",
  incident: "טיקטים",
  problem: "תקלות",
  sc_req_item: "בקשות",
};

/**
 * The kind of record each table opens as, in the address (`?incident=<sys_id>`): a click on a row of
 * the table opens the record in the dialog its own Cloud Statistics page draws.
 */
export const RECORD_KIND_OF_TABLE: Record<string, "activity" | "incident" | "problem" | "request"> =
  {
    change_request: "activity",
    incident: "incident",
    problem: "problem",
    sc_req_item: "request",
  };

/** How many records one page of a table shows. The server pages in the same size. */
export const RECORD_PAGE_SIZE = 10;

const CELL_KINDS: readonly RecordCellKind[] = ["number", "name", "status", "text", "moment"];

const column = (key: string, label: string, kind: RecordCellKind, field: string): RecordColumn => ({
  key,
  label,
  kind,
  field,
});

const HEAD: readonly RecordColumn[] = [
  column("number", "מספר", "number", "number"),
  column("name", "שם", "name", "short_description"),
  column("status", "סטטוס", "status", "state_label"),
  column("team", "צוות", "text", "team"),
  column("service", "שירות", "text", "service"),
];

const PROJECT = column("project", "פרויקט", "text", "project");
const CLUSTER = column("cluster", "קלאסטר", "text", "cluster");
const OPENED = column("opened", "נפתח בתאריך", "moment", "opened_at");

/**
 * The columns of each table, **for a listing that arrives without its own**.
 *
 * The server sends them with every listing (`record_tables.RECORD_TABLE_COLUMNS`) and that is the
 * definition: a stored conversation is brought to it on the way out, so this is only what a page
 * running ahead of its API falls back to. It is held equal to the server's list by
 * `recordColumnsParity.test.ts`, which reads the same file the server's test does.
 */
export const DEFAULT_COLUMNS: Record<string, readonly RecordColumn[]> = {
  change_request: [
    ...HEAD,
    column("planned_start", "התחלה מתוכננת", "moment", "planned_start"),
    {
      ...column("actual_start", "התחלה בפועל", "moment", "actual_start"),
      visible_when: { field: "state", in: [-1, 3] },
    },
  ],
  incident: [...HEAD, PROJECT, OPENED],
  problem: [...HEAD, OPENED],
  sc_req_item: [...HEAD, PROJECT, CLUSTER, OPENED],
};

function isRule(value: unknown): boolean {
  if (value === undefined) return true;
  if (typeof value !== "object" || value === null) return false;
  const rule = value as Record<string, unknown>;
  return typeof rule.field === "string" && Array.isArray(rule.in);
}

function isColumn(value: unknown): value is RecordColumn {
  if (typeof value !== "object" || value === null) return false;
  const item = value as Record<string, unknown>;
  return (
    typeof item.key === "string" &&
    typeof item.label === "string" &&
    typeof item.field === "string" &&
    CELL_KINDS.includes(item.kind as RecordCellKind) &&
    isRule(item.visible_when)
  );
}

/**
 * Whether a column's cell is drawn for this row: always, unless the column has a rule and the row's
 * value for it is not one the rule lists. (The start in fact of an activity is drawn only for one
 * that has started; the server says which states those are.)
 */
export function isShown(column: RecordColumn, row: Record<string, unknown>): boolean {
  const rule = column.visible_when;
  if (!rule) return true;
  const value = row[rule.field];
  return rule.in.some((allowed) => allowed === value || String(allowed) === String(value));
}

/**
 * The columns a listing's table is drawn with: the ones the server sent, in its order, or - when it
 * sent none that can be drawn - this table's fallback. A column of a kind this page does not know
 * is left out rather than drawn as something it is not.
 */
export function listedColumns(source: AssistantSource): readonly RecordColumn[] {
  const sent = Array.isArray(source.columns) ? source.columns.filter(isColumn) : [];
  if (sent.length > 0) return sent;
  return DEFAULT_COLUMNS[source.source_table ?? ""] ?? [];
}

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
 * Every table has its words (an activity's own six, and the registry's for the other three), sent
 * with the row as `state_label`. A state the profile does not list has no word: it is shown as the
 * original ServiceNow number, never guessed into one. `named` tells the table which of the two it
 * is showing, so the number can say what it is.
 */
export function recordStatus(row: Record<string, unknown>): {
  label: string;
  named: boolean;
  /** The stage the dashboards colour the status by; none for an activity and for a state no page draws. */
  key: string | null;
} {
  const label = text(row.state_label);
  if (label) return { label, named: true, key: text(row.state_key) || null };
  const state = row.state;
  if (typeof state === "number" || (typeof state === "string" && state.trim() !== "")) {
    return { label: String(state).trim(), named: false, key: null };
  }
  return { label: "—", named: false, key: null };
}

/** A row's state as a number, or null when it has none: the key an activity's chip is coloured by. */
export function stateNumber(row: Record<string, unknown>): number | null {
  const state = row.state;
  if (typeof state === "number" && Number.isFinite(state)) return state;
  if (typeof state === "string" && /^-?\d+$/.test(state.trim())) return Number(state.trim());
  return null;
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

function isGroup(value: unknown): value is StatusGroup {
  if (typeof value !== "object" || value === null) return false;
  const item = value as Record<string, unknown>;
  return (
    typeof item.label === "string" &&
    item.label !== "" &&
    (item.key === null || typeof item.key === "string") &&
    Array.isArray(item.states) &&
    item.states.every((state) => typeof state === "number" && Number.isFinite(state)) &&
    typeof item.count === "number" &&
    Number.isFinite(item.count)
  );
}

/**
 * The statuses an answer divides its records by, as the chips under its table: the breakdown by
 * status, one group per word, with the colour key and the stored states a click asks for - and
 * the table the records are of. `null` when the answer carries none (an answer from before they
 * existed is brought to them by the server when it is read, so this is only a page running ahead of
 * its API).
 */
export function statusBreakdownOf(
  sources: AssistantSource[],
): { table: string; groups: StatusGroup[] } | null {
  for (const source of sources) {
    if (
      source.operation !== "group_count" ||
      source.unit !== "state" ||
      !source.source_table ||
      !Array.isArray(source.groups)
    ) {
      continue;
    }
    const groups = source.groups.filter(isGroup);
    if (groups.length > 0) return { table: source.source_table, groups };
  }
  return null;
}
