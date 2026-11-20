/**
 * The time presets, spelled as the `range` of a dashboard's address.
 *
 * A slug per preset, so a filter selection is a place rather than a hidden
 * piece of component state. The point is that the URL is reconstructable: a
 * refresh, a Back, or a pasted link all put the page back where it was,
 * because the page derives its filters from the address instead of the other
 * way round.
 *
 * The slugs are transliterations of the existing preset identifiers, not new
 * semantics. `last_week` means whatever `resolvePreset` already decided it
 * means; this module only decides how to spell it in an address. Inventing a
 * clearer-sounding name here would create a second definition of the same
 * window, which is exactly what the shared preset module exists to prevent.
 */

import { TIME_PRESETS, type TimePreset } from "@/types/timeRange";

/** Preset identifier to the value of `range` in the address. */
export const RANGE_SLUGS: Record<TimePreset, string> = {
  // The hour presets exist for the DCI page only. They have slugs because the
  // record is total, and no route is built from them: `BY_SLUG` below is made
  // from the shared list, which does not offer them.
  last_hour: "last-hour",
  last_3_hours: "last-3-hours",
  last_12_hours: "last-12-hours",
  today: "today",
  yesterday: "yesterday",
  last_week: "last-week",
  last_month: "last-month",
  last_2_months: "last-2-months",
  last_3_months: "last-3-months",
  last_6_months: "last-6-months",
  last_year: "last-year",
  custom: "custom",
};

const BY_SLUG: Record<string, TimePreset> = Object.fromEntries(
  TIME_PRESETS.map((preset) => [RANGE_SLUGS[preset], preset]),
);

/** The preset a slug names, or undefined when it names none. */
export function presetForSlug(slug: string | undefined): TimePreset | undefined {
  return slug === undefined ? undefined : BY_SLUG[slug];
}

/** The slug for a preset. Total, because every preset has one. */
export function slugForPreset(preset: TimePreset): string {
  return RANGE_SLUGS[preset];
}

/** Every slug, for the router and for tests that enumerate them. */
export const ALL_RANGE_SLUGS: readonly string[] = TIME_PRESETS.map(slugForPreset);

/** The Change dashboard's base path, without a range. */
export const CHANGE_BASE_PATH = "/statistics/changes";

/**
 * Build the canonical address for a filter selection: `/statistics/changes?range=last-week`.
 *
 * Custom carries its two calendar dates; every other preset needs nothing but
 * its slug, because the preset *is* the description of the window.
 *
 * A team is a query parameter, and "all teams" is
 * its absence rather than `team=all`. A sentinel value would be a second way
 * to spell the default, and the two spellings would eventually disagree about
 * which one a bare URL means.
 */
export function changeDashboardPath(options: {
  preset: TimePreset;
  custom?: { start: string; end: string };
  team?: string | null;
}): string {
  const { preset, custom, team } = options;
  // The range first, then what belongs to it, then the team: the order every dashboard writes.
  const search = new URLSearchParams({ range: slugForPreset(preset) });

  if (preset === "custom" && custom) {
    // Calendar dates, written exactly as the user picked them. Never routed
    // through `Date`, which would resolve them against a zone and can move the
    // day across a boundary.
    if (custom.start) search.set("from", custom.start);
    if (custom.end) search.set("to", custom.end);
  }
  if (team) search.set("team", team);

  return `${CHANGE_BASE_PATH}?${search.toString()}`;
}
