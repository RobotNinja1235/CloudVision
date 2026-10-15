import { resolveTeamLabel } from "@/features/teams/identity";
import type { TeamDuration } from "@/types/dashboards";

import type { BarDatum } from "./charts";
import { formatBarDuration, inUnit, pickUnit, UNIT_AXIS, type DurationUnit } from "./format";

/**
 * The bars of a duration-by-team chart: one unit for all of them, chosen from the longest, so the
 * bars can be compared, and the axis caption says which unit it is.
 */
export function durationBars(
  teams: readonly TeamDuration[],
  short = false,
): {
  bars: BarDatum[];
  unit: DurationUnit;
  axis: string;
} {
  const unit = pickUnit(Math.max(...teams.map((team) => team.average_seconds), 0));
  return {
    unit,
    axis: UNIT_AXIS[unit],
    bars: teams.map((team) => ({
      label: resolveTeamLabel(team),
      value: Number(inUnit(team.average_seconds, unit).toFixed(2)),
      // Written in the bar's own unit, not the axis's: a team whose average is twenty minutes on a
      // chart whose longest bar is seven days says "20 דק׳", not "0 ימים".
      text: formatBarDuration(team.average_seconds, pickUnit(team.average_seconds), short),
    })),
  };
}
