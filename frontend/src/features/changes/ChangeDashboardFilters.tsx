import { useChangeTeams } from "@/api/changeDashboard";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";

import type { ChangeFilters } from "./useChangeFilters";

/**
 * The sticky filter bar: one time range, one team, for the whole page.
 *
 * Sticky rather than scrolling away, because every number below it is only
 * meaningful with the filters in view - a reader who has scrolled to the type
 * chart should not have to remember which team they picked.
 *
 * It offers no "apply" button. Each control writes the URL, and the URL is
 * what the page reads, so there is no intermediate state that could be
 * displayed but not yet in effect.
 */

/** The value that means "no team restriction". Absent from the URL. */
export const ALL_TEAMS = "";

export function ChangeDashboardFilters({ filters }: { filters: ChangeFilters }) {
  const teams = useChangeTeams();

  return (
    <div className="change-filters" data-testid="change-filters">
      <div className="change-filters__group">
        {/* Wired to the URL-backed filter state, not the shared provider:
            this page's range lives in the address, and a control writing
            somewhere else would be overwritten on the next render. */}
        <TimeRangeSelector state={filters} />
      </div>

      <div className="change-filters__group">
        <label className="change-filters__label" htmlFor="change-team">
          שם צוות
        </label>
        <select
          id="change-team"
          className="change-filters__select"
          value={filters.team ?? ALL_TEAMS}
          onChange={(event) => filters.setTeam(event.target.value || null)}
        >
          <option value={ALL_TEAMS}>כל הצוותים</option>
          {(teams.data ?? []).map((team) => (
            <option key={team} value={team}>
              {team}
            </option>
          ))}
        </select>
      </div>
    </div>
  );
}
