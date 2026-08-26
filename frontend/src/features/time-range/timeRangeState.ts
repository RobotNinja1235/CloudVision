import { createContext, useContext } from "react";

import type { CustomDateRange, ResolvedTimeRange, TimePreset } from "@/types/timeRange";

/**
 * The shape of the shared dashboard time-range state, and the hook to read it.
 *
 * Separate from the provider component so this module exports no components.
 * That keeps fast refresh working for the provider and gives consumers
 * something to import that does not drag a component in with it.
 */

export interface TimeRangeState {
  preset: TimePreset;
  custom: CustomDateRange;
  /** The resolved window, or null when the custom dates are not yet valid. */
  range: ResolvedTimeRange | null;
  /** Why the current selection does not resolve, in Hebrew. */
  error: string;
  timezone: string;
  setPreset: (preset: TimePreset) => void;
  setCustom: (custom: CustomDateRange) => void;
}

export const TimeRangeContext = createContext<TimeRangeState | null>(null);

/** The preset a dashboard opens on, until a page asks for something else. */
export const DEFAULT_PRESET: TimePreset = "last_week";

/**
 * The shared range, for a page that opted into the dashboard toolbar.
 *
 * Throws outside a provider rather than inventing a default. A dashboard
 * silently rendering "last week" because it was mounted outside the shell
 * would be a wrong answer with no symptom to notice.
 */
export function useTimeRange(): TimeRangeState {
  const value = useContext(TimeRangeContext);
  if (value === null) {
    throw new Error("useTimeRange must be used inside a TimeRangeProvider");
  }
  return value;
}
