/**
 * One filter state for the Change dashboard, and the address is where it lives.
 *
 * Every widget on the page - the lifecycle strip, three charts, two tables and every ServiceNow
 * link - reads from here. None of them keeps its own range or team, which is what makes it
 * impossible for a chart and the table beneath it to describe different populations.
 *
 * **The address is the one the other dashboards have** (2026-10-23): the range is the `range`
 * parameter (`/statistics/changes?range=last-week`, with `from` and `to` beside `range=custom`) and
 * the team is `team`, exactly as on Tickets, Requests and Problems - the same hooks read and write
 * them, so the four pages cannot drift apart in how a filter is spelled. The Change dashboard used
 * to keep its range in the path (`/statistics/changes/last-week`); that address still opens, and is
 * replaced by the one above (see `App.tsx`).
 *
 * The address is the source of truth rather than a reflection of state, which is what makes Back,
 * Forward, refresh and a pasted link all work without any of them being handled separately.
 */

import { useDashboardUrl } from "@/features/dashboards/useDashboardUrl";
import { useRangeParam } from "@/features/dashboards/useRangeParam";
import { useTeamParam } from "@/features/statistics/useTeamParam";
import type { ResolvedTimeRange, TimePreset } from "@/types/timeRange";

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
  const rangeState = useRangeParam();
  const { team, setTeam } = useTeamParam();
  // Puts the address right, once: the range always written, a team named twice made one.
  useDashboardUrl();
  return {
    preset: rangeState.preset,
    custom: rangeState.custom,
    team,
    range: rangeState.range,
    error: rangeState.error,
    timezone: rangeState.timezone,
    setPreset: rangeState.setPreset,
    setCustom: rangeState.setCustom,
    setTeam,
  };
}
