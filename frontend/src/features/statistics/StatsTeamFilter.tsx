import { teamOptionLabel, useTeamOptions, type TeamOptionsSource } from "@/api/teamOptions";
import { UNMAPPED_LABEL, shortIdentity } from "@/features/teams/identity";

/**
 * The team field of the shared filter card, for the three dashboards that filter
 * by ServiceNow assignment group.
 *
 * It renders *inside* the card rather than beside it, with the same classes the
 * Change dashboard's field wears, so the card lays the two fields out as equal
 * columns and the four pages' filters are the same control - which is what the
 * reference shows and what the grid in `.stats-filters` is written for.
 *
 * The value is the group's identity and the label is only its name. A group
 * nobody can name is still offered, under its identity.
 *
 * A team in the address that the list does not hold - a stale link, or a list
 * still on its way - is kept as a selectable option of its own, so the field
 * never displays "every team" over a page that is in fact narrowed to one.
 */

/** The value that means "no team restriction". Absent from the URL. */
const ALL_TEAMS = "";

export function StatsTeamFilter({
  source,
  id,
  value,
  onChange,
}: {
  source: TeamOptionsSource;
  /** Unique on the page, because the label points at it. */
  id: string;
  value: string | null;
  onChange: (team: string | null) => void;
}) {
  const options = useTeamOptions(source);
  const known = options.data ?? [];
  const missing = value !== null && !known.some((option) => option.team_id === value);

  return (
    <div className="stats-filters__field">
      <label className="stats-filters__label" htmlFor={id}>
        שם צוות
      </label>
      <select
        id={id}
        className="stats-filters__select stats-filters__select--team"
        value={value ?? ALL_TEAMS}
        onChange={(event) => onChange(event.target.value || null)}
      >
        <option value={ALL_TEAMS}>כל הצוותים</option>
        {known.map((option) => (
          <option key={option.team_id} value={option.team_id}>
            {teamOptionLabel(option)}
          </option>
        ))}
        {missing ? (
          <option value={value}>{`${UNMAPPED_LABEL} · ${shortIdentity(value)}`}</option>
        ) : null}
      </select>
    </div>
  );
}
