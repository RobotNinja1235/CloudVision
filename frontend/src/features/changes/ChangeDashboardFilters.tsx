import { useChangeTeams } from "@/api/changeDashboard";

import type { ChangeFilters } from "./useChangeFilters";

/**
 * The Change dashboard's team field.
 *
 * Only this dashboard filters by assignment group, and that is a fact about the
 * API rather than a design choice: Incident and Request Item expose no team
 * parameter on any endpoint, so a team control on those pages could only be
 * decoration that changes nothing.
 *
 * It renders *inside* the shared statistics filter card rather than beside it,
 * so the card lays the two fields out as equal columns - which is what the
 * reference shows and what the grid in `.stats-filters` is written for.
 *
 * The card's appearance, including the leading icons, is CSS scoped under
 * `.stats-filters`. The icons are background images rather than markup because
 * the time control belongs to the shared `TimeRangeSelector`, and decorating it
 * in JSX would put a calendar on every surface that mounts it.
 */

/** The value that means "no team restriction". Absent from the URL. */
export const ALL_TEAMS = "";

export function ChangeTeamFilter({ filters }: { filters: ChangeFilters }) {
  const teams = useChangeTeams();

  return (
    <div className="stats-filters__field">
      <label className="stats-filters__label" htmlFor="change-team">
        שם צוות
      </label>
      <select
        id="change-team"
        className="stats-filters__select stats-filters__select--team"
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
  );
}
