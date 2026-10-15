import { useCallback, useEffect, useMemo, useState } from "react";

import { describeRange } from "@/features/time-range/describeRange";
import { useTimeRange, type TimeRangeState } from "@/features/time-range/timeRangeState";
import type { CustomDateRange, TimePreset } from "@/types/timeRange";

import { isCalendarDate, parseRange, writeRange } from "./filterParams";
import { useUrlParams } from "./useUrlParams";

/**
 * The page's time range, and the address is where it lives.
 *
 * Like the team, the Impact and the requester, the selection is read from the address on every
 * render rather than copied into state, so Back, Forward, refresh and a pasted link put the page
 * back where it was - and the window is resolved from the address in the same render, so the first
 * request a page makes is already the one the link describes.
 *
 * **The shared provider is the reader's range, not the page's.** It is what a page with no `range`
 * in its address falls back to (so a range chosen on one dashboard follows the reader to the next
 * through the navigation, which links to bare paths), and what this hook pushes the address's
 * range into, one way, so that the next page opens on it. An explicit `range` always wins over it,
 * and `useDashboardUrl` then writes the one the page is showing into the address.
 *
 * **Typing a date is not an address.** A custom range is written when both dates are real days. A
 * field that is half typed or cleared is held here until it is whole again, with the message the
 * selector always showed, so the address never carries a date nobody chose and the reader can still
 * clear a field to retype it.
 *
 * **The clock.** A rolling preset ends at the instant it was resolved from, and the window is the
 * query key, so the instant is read once per selection - on arrival and whenever the selection
 * changes, by the reader or by Back - and not on every render.
 */
export function useRangeParam(): TimeRangeState {
  const shared = useTimeRange();
  const { params, write } = useUrlParams();
  const search = params.toString();

  const parsed = parseRange(params, { preset: shared.preset, custom: shared.custom });
  const { preset } = parsed;

  // Dates being typed: held with the address they were typed under, and dropped with it.
  const [draft, setDraft] = useState<{ search: string; value: CustomDateRange } | null>(null);
  const custom =
    draft && draft.search === search && preset === "custom" ? draft.value : parsed.custom;

  const selectionKey = preset === "custom" ? `custom|${custom.start}|${custom.end}` : preset;
  const [clock, setClock] = useState(() => ({ key: selectionKey, at: Date.now() }));
  // Adjusted during render, as the provider does it: no consumer sees a window from a clock that
  // belongs to another selection, and the state converges at once.
  if (clock.key !== selectionKey) setClock({ key: selectionKey, at: Date.now() });
  const now = clock.key === selectionKey ? clock.at : Date.now();

  const { range, error } = useMemo(
    () => describeRange(preset, custom, shared.timezone, now),
    [preset, custom, shared.timezone, now],
  );

  // One way: the address into the reader's range. Never the reverse, which would be a loop.
  const { setPreset: shareRange, setCustom: shareCustom } = shared;
  const { explicit } = parsed;
  const { start, end } = parsed.custom;
  useEffect(() => {
    if (!explicit) return;
    if (shared.preset !== preset) shareRange(preset);
    if (preset === "custom" && (shared.custom.start !== start || shared.custom.end !== end)) {
      shareCustom({ start, end });
    }
  }, [explicit, preset, start, end, shared.preset, shared.custom, shareRange, shareCustom]);

  const setPreset = useCallback(
    (next: TimePreset) => {
      setDraft(null);
      write((draftParams) => writeRange(draftParams, { preset: next, custom: parsed.custom }));
    },
    [write, parsed.custom],
  );

  const setCustom = useCallback(
    (next: CustomDateRange) => {
      if (!isCalendarDate(next.start) || !isCalendarDate(next.end)) {
        setDraft({ search, value: next });
        return;
      }
      setDraft(null);
      // Moving a date of a custom range goes on from the entry it is on; arriving at one is a choice.
      write((draftParams) => writeRange(draftParams, { preset: "custom", custom: next }), {
        replace: parsed.explicit && parsed.preset === "custom",
      });
    },
    [write, search, parsed.explicit, parsed.preset],
  );

  return useMemo<TimeRangeState>(
    () => ({
      preset,
      custom,
      range,
      error,
      timezone: shared.timezone,
      setPreset,
      setCustom,
    }),
    [preset, custom, range, error, shared.timezone, setPreset, setCustom],
  );
}
