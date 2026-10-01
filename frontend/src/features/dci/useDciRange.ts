import { useCallback, useEffect, useMemo, useState } from "react";

import { FALLBACK_TIMEZONE, useUiConfig, usableTimezone } from "@/api/uiConfig";
import { InvalidRangeError, resolveSelection } from "@/features/time-range/presets";
import { DEFAULT_PRESET, type TimeRangeState } from "@/features/time-range/timeRangeState";
import { formatZonedDate, zonedDateAt } from "@/features/time-range/zonedTime";
import type { CustomDateRange, TimePreset } from "@/types/timeRange";
import { HOUR_PRESETS } from "@/types/timeRange";

/**
 * The DCI page's own range selection.
 *
 * The other dashboards share one selection through the provider the shell mounts:
 * what a reader picks on one is what the next opens on. The DCI page cannot join
 * it. Its question is about hours - "which line fell in the last hour" - so its
 * selector offers three presets no other page has, and its custom range holds a
 * day *and a time* in each of its two fields. Putting either into the shared state
 * would let `שעה אחרונה` leak onto a page of Changes, which has no such option to
 * show it in and would be filtering by an hour it cannot name.
 *
 * So this is the same state, held separately: the same shape (`TimeRangeState`),
 * the same resolver (`resolveSelection`), the same default and the same
 * application timezone, in a hook of its own that only this page mounts. The
 * selector it feeds is the shared component.
 *
 * **A rolling hour keeps rolling.** `last_week` ends at the instant it was chosen
 * and stays there until the reader chooses again, which is right for a question
 * about days. "The last hour" that stopped moving would be an hour that ended when
 * the reader clicked, so while an hour preset is selected the clock is read again
 * every minute - and the history is asked again with it.
 */

/** How often a rolling hour moves. The source is read every five minutes. */
const ROLLING_REFRESH_MS = 60_000;

const HOUR_PRESET_SET: ReadonlySet<TimePreset> = new Set(HOUR_PRESETS);

/**
 * A reader opening "custom" gets today, from its first minute to its last. Both
 * are in the application's day, and the range is valid until they say otherwise.
 */
function defaultsFor(timezone: string, clock: number): CustomDateRange {
  const today = formatZonedDate(zonedDateAt(clock, timezone));
  return { start: `${today}T00:00`, end: `${today}T23:59` };
}

interface CustomSelection {
  value: CustomDateRange;
  /** True once the reader has edited either field. */
  touched: boolean;
  /** The zone the untouched defaults were derived under. */
  zone: string;
}

export function useDciRange(
  options: {
    /** A fixed clock, so a test can pin "now". The real one by default. */
    now?: number;
    /** Overrides the configured zone, for tests. */
    timezone?: string;
  } = {},
): TimeRangeState {
  const { data } = useUiConfig();
  const timezone = options.timezone
    ? usableTimezone(options.timezone)
    : (data?.timezone ?? FALLBACK_TIMEZONE);

  const [snapshot, setSnapshot] = useState(() => Date.now());
  const clock = options.now ?? snapshot;

  const [preset, setPresetState] = useState<TimePreset>(DEFAULT_PRESET);
  const [custom, setCustomSelection] = useState<CustomSelection>(() => ({
    value: defaultsFor(timezone, clock),
    touched: false,
    zone: timezone,
  }));

  // Adjusted during render, as the shared provider does it: the shell renders
  // before the configuration answers, and an untouched default must follow the
  // zone that arrives rather than stay on a day the application is not on.
  if (!custom.touched && custom.zone !== timezone) {
    setCustomSelection({ value: defaultsFor(timezone, clock), touched: false, zone: timezone });
  }

  const rolling = HOUR_PRESET_SET.has(preset);
  useEffect(() => {
    if (!rolling || options.now !== undefined) return;
    const timer = setInterval(() => setSnapshot(Date.now()), ROLLING_REFRESH_MS);
    return () => clearInterval(timer);
  }, [rolling, options.now]);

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
      return {
        range: resolveSelection(preset, custom.value, timezone, clock, "datetime-local"),
        error: "",
      };
    } catch (caught) {
      // An invalid custom selection is an ordinary UI state, not a crash: no
      // range is offered until the two moments make sense.
      const message =
        caught instanceof InvalidRangeError
          ? "טווח הזמן אינו תקין. מועד הסיום חייב להיות אחרי מועד ההתחלה."
          : "לא הצלחתי לפרש את טווח הזמן.";
      return { range: null, error: message };
    }
  }, [preset, custom.value, timezone, clock]);

  return useMemo<TimeRangeState>(
    () => ({ preset, custom: custom.value, range, error, timezone, setPreset, setCustom }),
    [preset, custom.value, range, error, timezone, setPreset, setCustom],
  );
}
