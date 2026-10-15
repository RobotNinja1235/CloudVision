/**
 * One filter state for the Change dashboard, and the URL is where it lives.
 *
 * Every widget on the page - the lifecycle strip, three charts, two tables and
 * every ServiceNow link - reads from here. None of them keeps its own range or
 * team, which is what makes it impossible for a chart and the table beneath it
 * to describe different populations.
 *
 * The URL is the source of truth rather than a reflection of state. That
 * distinction is what makes Back, Forward, refresh and a pasted link all work
 * without any of them being handled separately: React state is derived from
 * the address on every render, so a history entry restores the page simply by
 * being the address again.
 *
 * The shared `TimeRangeProvider` still owns preset resolution - this hook
 * pushes the URL's selection into it and never re-derives a window itself.
 */

import { useCallback, useEffect, useMemo } from "react";
import { useParams, useSearchParams } from "react-router-dom";

import { useUrlLocation, type UrlTarget } from "@/features/dashboards/useUrlParams";

import { useTimeRange } from "@/features/time-range/timeRangeState";
import { DEFAULT_PRESET } from "@/features/time-range/timeRangeState";
import { CHANGE_BASE_PATH, presetForSlug, slugForPreset } from "@/navigation/changeRanges";
import type { ResolvedTimeRange, TimePreset } from "@/types/timeRange";

/** `YYYY-MM-DD`, and nothing that merely looks like it. */
const CALENDAR_DATE = /^\d{4}-\d{2}-\d{2}$/;

export interface ChangeFilters {
  preset: TimePreset;
  custom: { start: string; end: string };
  /** The selected team, or null for "כל הצוותים". */
  team: string | null;
  /** The resolved window, or null while a custom selection is incomplete. */
  range: ResolvedTimeRange | null;
  /** Why the current selection does not resolve, in Hebrew. */
  error: string;
  timezone: string;
  setPreset: (preset: TimePreset) => void;
  setCustom: (custom: { start: string; end: string }) => void;
  setTeam: (team: string | null) => void;
}

export function useChangeFilters(): ChangeFilters {
  const { rangeSlug } = useParams<{ rangeSlug?: string }>();
  const [search] = useSearchParams();
  const { write } = useUrlLocation();
  const shared = useTimeRange();

  const urlPreset = presetForSlug(rangeSlug);
  const team = search.get("team")?.trim() || null;

  /*
   * Custom dates come from the query string, and only when they are real
   * calendar dates. A malformed value is dropped rather than passed on: the
   * resolver would raise on it, and the page would render an error for
   * something the user did not type.
   */
  const from = search.get("from") ?? "";
  const to = search.get("to") ?? "";
  const custom = useMemo(
    () => ({
      start: CALENDAR_DATE.test(from) ? from : shared.custom.start,
      end: CALENDAR_DATE.test(to) ? to : shared.custom.end,
    }),
    [from, to, shared.custom.start, shared.custom.end],
  );

  const preset = urlPreset ?? DEFAULT_PRESET;

  /*
   * Canonicalise a bare `/statistics/changes` to its default range.
   *
   * Canonicalised to whatever the shared provider currently holds, not to a
   * hardcoded default. The provider is mounted by the shell and survives
   * navigation, so a user who picked "yesterday", visited the incident
   * dashboard and came back through the nav link gets yesterday - the
   * cross-dashboard persistence the shell was built for. On a cold load the
   * provider is already on the default, so this is the default.
   *
   * `replace`, so the un-ranged address does not become a history entry the
   * user has to press Back through twice to leave. An unknown slug is treated
   * the same way rather than 404ing: a stale bookmark should land on the
   * dashboard, not on an error.
   */
  useEffect(() => {
    if (urlPreset === undefined) {
      write((target) => writeChangeRange(target, shared.preset, shared.custom), { replace: true });
    }
  }, [urlPreset, shared.preset, shared.custom, write]);

  /*
   * Push the URL's selection into the shared provider.
   *
   * One direction only. The provider resolves windows and validates custom
   * dates; this hook decides what it is resolving. Letting the provider write
   * back to the URL as well would close a loop, and the two would fight over
   * every navigation.
   */
  useEffect(() => {
    // Only once the URL actually names a preset. While it does not, `preset`
    // is a fallback rather than a selection, and writing it to the provider
    // would overwrite the very value canonicalisation is about to restore -
    // silently resetting a user's range to the default every time they
    // returned to the dashboard through the nav link.
    if (urlPreset !== undefined && shared.preset !== urlPreset) {
      shared.setPreset(urlPreset);
    }
  }, [urlPreset, shared]);

  useEffect(() => {
    if (
      urlPreset === "custom" &&
      (shared.custom.start !== custom.start || shared.custom.end !== custom.end)
    ) {
      shared.setCustom(custom);
    }
  }, [urlPreset, custom, shared]);

  /*
   * Every change edits the address as it will be once the earlier ones have landed (see
   * `useUrlLocation`), so two filters changed in one tick - a team and a range - both survive,
   * and what is not a filter of this page (a parameter, the hash) is left as it is.
   */
  const setPreset = useCallback(
    (next: TimePreset) => write((target) => writeChangeRange(target, next, custom)),
    [write, custom],
  );

  const setCustom = useCallback(
    (next: { start: string; end: string }) =>
      write((target) => writeChangeRange(target, "custom", next)),
    [write],
  );

  const setTeam = useCallback(
    (next: string | null) =>
      write((target) => {
        if (next) target.params.set("team", next);
        else target.params.delete("team");
      }),
    [write],
  );

  return {
    preset,
    custom,
    team,
    // The provider is the only thing that resolves a window, so a page can
    // never ask an API for a range the shared contract did not produce.
    range: shared.range,
    error: shared.error,
    timezone: shared.timezone,
    setPreset,
    setCustom,
    setTeam,
  };
}

/**
 * Put a range into the address: its slug in the path, and the two calendar days only for a custom
 * one. Dates are written exactly as the user picked them, never routed through `Date`, which would
 * resolve them against a zone and can move the day across a boundary.
 */
function writeChangeRange(
  target: UrlTarget,
  preset: TimePreset,
  custom: { start: string; end: string },
): void {
  target.pathname = `${CHANGE_BASE_PATH}/${slugForPreset(preset)}`;
  if (preset === "custom") {
    if (custom.start) target.params.set("from", custom.start);
    else target.params.delete("from");
    if (custom.end) target.params.set("to", custom.end);
    else target.params.delete("to");
  } else {
    target.params.delete("from");
    target.params.delete("to");
  }
}
