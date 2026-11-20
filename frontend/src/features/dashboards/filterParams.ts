import { presetForSlug, slugForPreset } from "@/navigation/changeRanges";
import type { CustomDateRange, TimePreset } from "@/types/timeRange";

/**
 * What the Tickets, Requests and Problems dashboards write to the address, and how they read it.
 *
 * Pure functions over `URLSearchParams`, so the whole contract - the names, the defaults, what an
 * unusable value falls back to - can be tested without rendering a page. The hooks that put it to
 * work are `useRangeParam`, `useTeamParam`, `useImpactParam`, `useRequesterParam` and
 * `useDashboardUrl`; none of them has an opinion of its own about a value.
 *
 * | filter    | parameter          | default (written as)                | invalid value              |
 * | --------- | ------------------ | ----------------------------------- | -------------------------- |
 * | range     | `range`            | the reader's range (always written) | the reader's range         |
 * | custom    | `from`, `to`       | only with `range=custom`            | that date: the reader's    |
 * | team      | `team`             | every team (absent)                 | every team                 |
 * | impact    | `impact`           | every level (absent)                | every level                |
 * | requester | `requester`        | customers (absent)                  | the customers              |
 * | cluster   | `cluster`          | every cluster (absent)              | that text: it is data      |
 *
 * **The range is always written**, as the Activities dashboard writes its path. A bare address
 * means "the range the reader had", which is not the same range for two readers, so a copied link
 * has to say which window it shows. Every other filter is the *absence* of its parameter at its
 * default: a sentinel such as `team=all` would be a second spelling of the default.
 *
 * A records dialog left open is in the address too (`records=<stage>`, `urgent=<group>`, and their
 * `_page`), but it is not a filter: `useUrlRecordsDialog` owns it, and to the functions here it is
 * one more parameter that is not ours.
 *
 * **A parameter that is not ours is never touched.** Another page's filter, a tracking tag, a
 * future parameter: all are kept, in their order, and none is read.
 *
 * **The first of a repeated parameter wins**, which is what `URLSearchParams.get` does and what
 * the canonical form then writes, so `?team=a&team=b` is `?team=a` after one replace.
 */

export const RANGE_KEY = "range";
export const FROM_KEY = "from";
export const TO_KEY = "to";
export const TEAM_KEY = "team";
export const IMPACT_KEY = "impact";
export const REQUESTER_KEY = "requester";
export const CLUSTER_KEY = "cluster";

/** The longest identity the API accepts. Anything longer cannot be a group. */
export const MAX_TEAM_LENGTH = 64;

/** The longest cluster name the API accepts (the same bound as any value of a filter). */
export const MAX_CLUSTER_LENGTH = 200;

export const REQUESTER_KINDS = ["all", "customers", "supporters"] as const;
export type RequesterKind = (typeof REQUESTER_KINDS)[number];

/** What Requests shows until the reader chooses: the customers (the owner, 2026-11-09). "All" is written. */
export const DEFAULT_REQUESTER: RequesterKind = "customers";

/** A real calendar day written `YYYY-MM-DD`: `2026-02-30` and `2026-1-5` are not. */
export function isCalendarDate(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const [year, month, day] = value.split("-").map(Number) as [number, number, number];
  const date = new Date(Date.UTC(year, month - 1, day));
  return (
    date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
  );
}

export interface RangeSelection {
  preset: TimePreset;
  custom: CustomDateRange;
}

export interface ParsedRange extends RangeSelection {
  /** True when the address named a range itself rather than leaving it to the reader's. */
  explicit: boolean;
}

/**
 * The range the address names. An unknown or missing `range` is no selection at all and the
 * reader's own is used; an unusable `from` or `to` falls back to the reader's date for that field
 * alone, so a link with one good date keeps it.
 */
export function parseRange(params: URLSearchParams, fallback: RangeSelection): ParsedRange {
  const preset = presetForSlug(params.get(RANGE_KEY) ?? undefined);
  if (preset === undefined) return { ...fallback, explicit: false };
  const from = params.get(FROM_KEY) ?? "";
  const to = params.get(TO_KEY) ?? "";
  return {
    preset,
    custom: {
      start: isCalendarDate(from) ? from : fallback.custom.start,
      end: isCalendarDate(to) ? to : fallback.custom.end,
    },
    explicit: true,
  };
}

/** The team the address names, or null for every team. */
export function parseTeam(params: URLSearchParams): string | null {
  const raw = params.get(TEAM_KEY)?.trim() ?? "";
  return raw.length > 0 && raw.length <= MAX_TEAM_LENGTH ? raw : null;
}

/**
 * The Impact levels the address names, in the order the filter offers them. Every level when none
 * is written, and when none of what is written is a level of this page: a mangled link lands on
 * the page, not on an error. Repeats collapse, because the result is the page's levels, filtered.
 */
export function parseImpact(params: URLSearchParams, levels: readonly string[]): readonly string[] {
  const raw = params.get(IMPACT_KEY);
  if (!raw) return levels;
  const wanted = new Set(raw.split(",").map((value) => value.trim().toLowerCase()));
  const kept = levels.filter((level) => wanted.has(level));
  return kept.length > 0 ? kept : levels;
}

export function parseRequester(params: URLSearchParams): RequesterKind {
  const raw = params.get(REQUESTER_KEY);
  return REQUESTER_KINDS.find((kind) => kind === raw) ?? DEFAULT_REQUESTER;
}

/**
 * The cluster the address names, or null for every cluster. A cluster is data - the name of one the
 * requests carry - not a closed list, so any text the API accepts is kept as written (trimmed); only
 * a blank or an impossibly long one is no selection.
 */
export function parseCluster(params: URLSearchParams): string | null {
  const raw = params.get(CLUSTER_KEY)?.trim() ?? "";
  return raw.length > 0 && raw.length <= MAX_CLUSTER_LENGTH ? raw : null;
}

/** What `impact` is written as: the chosen levels in the filter's order, or nothing for all. */
export function impactValue(selected: readonly string[], levels: readonly string[]): string | null {
  const ordered = levels.filter((level) => selected.includes(level));
  return ordered.length === 0 || ordered.length === levels.length ? null : ordered.join(",");
}

/** Set a parameter, or remove it when it has no value. */
export function setOrDelete(params: URLSearchParams, key: string, value: string | null): void {
  if (value) params.set(key, value);
  else params.delete(key);
}

/** Write a range into the parameters: `from` and `to` only when the range is custom. */
export function writeRange(params: URLSearchParams, selection: RangeSelection): void {
  params.set(RANGE_KEY, slugForPreset(selection.preset));
  if (selection.preset === "custom") {
    params.set(FROM_KEY, selection.custom.start);
    params.set(TO_KEY, selection.custom.end);
  } else {
    params.delete(FROM_KEY);
    params.delete(TO_KEY);
  }
}

/** The filters a page has, which are the parameters it owns. */
export interface FilterSpec {
  /** The page's Impact levels, when it has the filter. */
  impactLevels?: readonly string[];
  /** Whether the page has the type-of-requester filter. */
  requester?: boolean;
  /** Whether the page has the cluster filter (Requests). */
  cluster?: boolean;
}

/**
 * The one spelling of an address for the state it describes.
 *
 * The address as it is, corrected: a parameter that is not the page's is kept where it is; one that
 * is the page's keeps its place and takes its canonical value, or goes when that value is the
 * default, a repeat or unreadable; and the page's parameters the address lacks follow, in a fixed
 * order. Parsing this gives back the state it was written from, and an address that is already
 * canonical comes back the same, so rewriting the address to it is done once and then left alone.
 */
export function canonicalParams(
  params: URLSearchParams,
  spec: FilterSpec,
  fallback: RangeSelection,
): URLSearchParams {
  const range = parseRange(params, fallback);
  const wanted = new Map<string, string | null>();
  wanted.set(RANGE_KEY, slugForPreset(range.preset));
  wanted.set(FROM_KEY, range.preset === "custom" ? range.custom.start : null);
  wanted.set(TO_KEY, range.preset === "custom" ? range.custom.end : null);
  wanted.set(TEAM_KEY, parseTeam(params));
  if (spec.requester) {
    const kind = parseRequester(params);
    wanted.set(REQUESTER_KEY, kind === DEFAULT_REQUESTER ? null : kind);
  }
  if (spec.cluster) {
    wanted.set(CLUSTER_KEY, parseCluster(params));
  }
  if (spec.impactLevels) {
    wanted.set(IMPACT_KEY, impactValue(parseImpact(params, spec.impactLevels), spec.impactLevels));
  }

  const next = new URLSearchParams();
  const placed = new Set<string>();
  for (const [key, value] of params) {
    if (!wanted.has(key)) next.append(key, value);
    else if (!placed.has(key)) {
      placed.add(key);
      const canonical = wanted.get(key);
      if (canonical) next.append(key, canonical);
    }
  }
  for (const [key, canonical] of wanted) {
    if (!placed.has(key) && canonical) next.append(key, canonical);
  }
  return next;
}
