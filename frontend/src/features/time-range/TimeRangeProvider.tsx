import { useCallback, useMemo, useState, type ReactNode } from "react";

import { FALLBACK_TIMEZONE, useUiConfig, usableTimezone } from "@/api/uiConfig";
import type { CustomDateRange, TimePreset } from "@/types/timeRange";

import { InvalidRangeError, resolveSelection } from "./presets";
import { DEFAULT_PRESET, TimeRangeContext, type TimeRangeState } from "./timeRangeState";
import { formatZonedDate, zonedDateAt } from "./zonedTime";

/**
 * Shared dashboard time-range state.
 *
 * A provider rather than a module-level singleton: a singleton survives across
 * tests and across route changes in ways nobody intends, and it cannot be
 * rendered twice for a comparison view later.
 *
 * The state held is a *selection* - a preset, plus the dates a custom
 * selection needs. The resolved range is derived from it, so the two can never
 * drift apart. Consumers receive the resolved range and never the raw preset,
 * which is what stops a future dashboard re-deriving "last week" for itself.
 *
 * Mounted once by the shell. AI/Home does not read it: the assistant has its
 * own per-turn timezone contract from Phase 11, and a dashboard selection is
 * not conversation context.
 */

/** The custom dates, plus enough context to know whether they are still ours. */
interface CustomSelection {
  value: CustomDateRange;
  /** True once the user has edited either date. */
  touched: boolean;
  /** The timezone the untouched defaults were derived under. */
  zone: string;
}

function defaultsFor(timezone: string, clock: number): CustomDateRange {
  const today = formatZonedDate(zonedDateAt(clock, timezone));
  return { start: today, end: today };
}

export function TimeRangeProvider({
  children,
  /** Injectable clock, so tests can pin "now". Defaults to the real one. */
  now,
  /** Overrides the configured zone. Tests use it; the app takes the API's. */
  timezone: timezoneOverride,
}: {
  children: ReactNode;
  now?: number;
  timezone?: string;
}) {
  const { data } = useUiConfig();
  // The override is validated too: a caller passing something unusable should
  // not be able to do what a bad API response cannot.
  const timezone = timezoneOverride
    ? usableTimezone(timezoneOverride)
    : (data?.timezone ?? FALLBACK_TIMEZONE);

  /*
   * One clock reading, held in state.
   *
   * `last_week` and `last_month` now end at `now`, so the resolved window is
   * only as stable as the instant it was resolved from. Calling `Date.now()`
   * during render would give every render a different `from`/`to`, and since
   * those two strings are the dashboard query keys, the page would refetch
   * every one of its panels on every render, for ever.
   *
   * The snapshot is refreshed when the user changes the selection - a new
   * preset or new custom dates is a fresh question, and deserves a fresh
   * reading of the clock. Re-rendering is not.
   */
  const [snapshot, setSnapshot] = useState(() => Date.now());
  const clock = now ?? snapshot;

  const [preset, setPresetState] = useState<TimePreset>(DEFAULT_PRESET);
  const [custom, setCustomSelection] = useState<CustomSelection>(() => ({
    value: defaultsFor(timezone, clock),
    touched: false,
    zone: timezone,
  }));

  /*
   * Reconcile the defaults when the authoritative timezone arrives.
   *
   * The shell renders before `/api/ui-config` answers, so the first defaults
   * come from the product fallback. Presets recompute on their own because
   * they are derived every render; these dates are state, and state does not.
   * Left alone, an untouched custom range stays anchored to a day the
   * application is not on - visible whenever the two zones differ by a
   * calendar date.
   *
   * Adjusted during render rather than in an effect: React re-runs the
   * component before committing, so no consumer ever observes the stale value,
   * and there is no frame where a dashboard could fetch against it. The
   * condition converges immediately, since the new state records the zone it
   * was built for.
   *
   * `touched` is an explicit flag rather than a comparison against whatever
   * the defaults *would* have been. Equality would call a user's deliberate
   * choice a default whenever it happened to match today's date, and silently
   * overwrite it.
   */
  if (!custom.touched && custom.zone !== timezone) {
    setCustomSelection({ value: defaultsFor(timezone, clock), touched: false, zone: timezone });
  }

  const setPreset = useCallback((next: TimePreset) => {
    setSnapshot(Date.now());
    setPresetState(next);
  }, []);
  const setCustom = useCallback((next: CustomDateRange) => {
    setSnapshot(Date.now());
    setCustomSelection((current) => ({ value: next, touched: true, zone: current.zone }));
  }, []);

  const { range, error } = useMemo(() => {
    try {
      return { range: resolveSelection(preset, custom.value, timezone, clock), error: "" };
    } catch (caught) {
      // An invalid custom selection is an ordinary UI state, not a crash. No
      // range is offered until the dates make sense, so a consumer can never
      // receive a window the user did not actually describe.
      const message =
        caught instanceof InvalidRangeError
          ? "טווח התאריכים אינו תקין. תאריך הסיום חייב להיות אחרי תאריך ההתחלה."
          : "לא הצלחתי לפרש את טווח התאריכים.";
      return { range: null, error: message };
    }
  }, [preset, custom.value, timezone, clock]);

  const value = useMemo<TimeRangeState>(
    () => ({
      preset,
      custom: custom.value,
      range,
      error,
      timezone,
      setPreset,
      setCustom,
    }),
    [preset, custom.value, range, error, timezone, setPreset, setCustom],
  );

  return <TimeRangeContext.Provider value={value}>{children}</TimeRangeContext.Provider>;
}
