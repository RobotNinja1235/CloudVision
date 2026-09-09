import { useChangeTeams } from "@/api/changeDashboard";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";

import type { ChangeFilters } from "./useChangeFilters";

/**
 * The filter card: one time range, one team, for the whole page.
 *
 * It offers no "apply" button. Each control writes the URL, and the URL is
 * what the page reads, so there is no intermediate state that could be
 * displayed but not yet in effect.
 *
 * The time control is the *shared* `TimeRangeSelector`, not a copy of it. Four
 * dashboards mount that component and must agree on what "last month" means; a
 * second implementation here, written to match a card's appearance, is exactly
 * where they would start to differ. So this file only places it, and the card
 * appearance is CSS scoped under `.change-filters` - including the leading
 * icons, which are background images rather than markup for the same reason:
 * putting them in the shared component would put a calendar on every other
 * dashboard's toolbar too.
 *
 * The team control is local because it always was: only this dashboard filters
 * by assignment group.
 *
 * The applied-window sentence is turned off here. The card is two labelled
 * fields; a sentence under one of them reads as a third, and the preset's own
 * label already says which window is in force.
 */

/** The value that means "no team restriction". Absent from the URL. */
export const ALL_TEAMS = "";

export function ChangeDashboardFilters({ filters }: { filters: ChangeFilters }) {
  const teams = useChangeTeams();

  return (
    <div className="change-filters" data-testid="change-filters">
      {/* Wired to the URL-backed filter state, not the shared provider:
          this page's range lives in the address, and a control writing
          somewhere else would be overwritten on the next render. */}
      <TimeRangeSelector state={filters} showAppliedWindow={false} />

      <div className="change-filters__field">
        <label className="change-filters__label" htmlFor="change-team">
          שם צוות
        </label>
        <select
          id="change-team"
          className="change-filters__select change-filters__select--team"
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
