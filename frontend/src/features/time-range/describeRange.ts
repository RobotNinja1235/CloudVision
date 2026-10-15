import type { CustomDateRange, ResolvedTimeRange, TimePreset } from "@/types/timeRange";

import { InvalidRangeError, resolveSelection } from "./presets";

/**
 * A selection resolved to the window an API is asked for, or to the reason it does not resolve.
 *
 * An invalid custom selection is an ordinary UI state, not a crash. No range is offered until the
 * dates make sense, so a consumer can never receive a window the user did not actually describe.
 * Shared by the provider and by every page that keeps its selection in the address, so the two
 * cannot word the same failure differently.
 */
export function describeRange(
  preset: TimePreset,
  custom: CustomDateRange,
  timezone: string,
  clock: number,
): { range: ResolvedTimeRange | null; error: string } {
  try {
    return { range: resolveSelection(preset, custom, timezone, clock), error: "" };
  } catch (caught) {
    const error =
      caught instanceof InvalidRangeError
        ? "טווח התאריכים אינו תקין. תאריך הסיום חייב להיות אחרי תאריך ההתחלה."
        : "לא ניתן לפרש את טווח התאריכים.";
    return { range: null, error };
  }
}
