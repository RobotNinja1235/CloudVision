import type { SearchCondition, SearchJoin } from "@/api/dashboards";

import { MAX_CONDITIONS } from "./searchFilters";

/**
 * Where the advanced filter is kept outside the screen (2026-11-09, the owner).
 *
 * Two things, for two different promises:
 *
 * * **The applied filter is in the address** (`sp` the list, `sf` the conditions as JSON), so a
 *   filtered view can be sent as a link and comes back when the link is opened.
 * * **The draft is in the browser** (`localStorage`, one key per list): the rows a person was still
 *   choosing - not yet applied - survive closing the dialog, leaving the page and a refresh.
 *
 * Everything read from either place is untrusted: an address can be written by anyone and storage by
 * an older version. Anything that is not exactly a filter is ignored, and storage that is not
 * available is silence - the filter simply does not remember.
 */

/** The query parameters of the address: which list, and the conditions applied on it. */
export const LIST_PARAM = "sp";
export const FILTER_PARAM = "sf";

const JOINS: readonly SearchJoin[] = ["and", "or", "new"];
const DRAFT_KEY = "cv.searchDraft.";

const isStrings = (value: unknown): value is string[] =>
  Array.isArray(value) && value.every((item) => typeof item === "string");

/** One condition, or null when the value is not exactly one. */
function asCondition(value: unknown): SearchCondition | null {
  if (typeof value !== "object" || value === null) return null;
  const { field, operator, values, join } = value as Record<string, unknown>;
  if (typeof field !== "string" || typeof operator !== "string" || !isStrings(values)) return null;
  if (join !== undefined && !JOINS.includes(join as SearchJoin)) return null;
  return {
    field,
    operator,
    values,
    ...(join !== undefined ? { join: join as SearchJoin } : {}),
  };
}

/** The conditions a text holds, or null when it is not a whole, sound list of them. */
export function parseConditions(raw: string | null | undefined): SearchCondition[] | null {
  if (!raw) return null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed) || parsed.length === 0 || parsed.length > MAX_CONDITIONS) {
      return null;
    }
    const conditions = parsed.map(asCondition);
    return conditions.every((item) => item !== null) ? (conditions as SearchCondition[]) : null;
  } catch {
    return null;
  }
}

export const stringifyConditions = (conditions: readonly SearchCondition[]): string =>
  JSON.stringify(
    conditions.map(({ field, operator, values, join }) => ({
      field,
      operator,
      values,
      ...(join ? { join } : {}),
    })),
  );

/** The rows of a draft, without their identity on screen. */
export type StoredRow = SearchCondition;

export function readDraft(key: string): StoredRow[] | null {
  try {
    return parseConditions(window.localStorage.getItem(DRAFT_KEY + key));
  } catch {
    return null;
  }
}

/** Keeps the rows, or - with none - forgets them. Never throws. */
export function writeDraft(key: string, rows: readonly StoredRow[] | null): void {
  try {
    if (rows && rows.length > 0) {
      window.localStorage.setItem(DRAFT_KEY + key, stringifyConditions(rows));
    } else {
      window.localStorage.removeItem(DRAFT_KEY + key);
    }
  } catch {
    // Storage is blocked or full: the draft is not kept, nothing else is affected.
  }
}
