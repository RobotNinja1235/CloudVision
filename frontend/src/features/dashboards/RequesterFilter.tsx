import type { Requester } from "@/api/dashboards";

import { REQUESTER_OPTIONS } from "./constants";

/**
 * The type-of-requester field of the Requests header: every request, the customers' only, or the
 * supporters' only.
 *
 * A request is a supporter's when its team sits under the support group in ServiceNow, and a
 * customer's when its team sits anywhere else - the server decides, from the group's parent, so
 * the browser never classifies anything. It is a plain select in the shared filter card, wearing
 * the classes the team field wears, so the fields read as one control.
 */
export function RequesterFilter({
  id,
  value,
  onChange,
}: {
  /** Unique on the page, because the label points at it. */
  id: string;
  value: Requester;
  onChange: (kind: Requester) => void;
}) {
  return (
    <div className="stats-filters__field ops-requester">
      <label className="stats-filters__label" htmlFor={id}>
        סוג פונה
      </label>
      <select
        id={id}
        className="stats-filters__select stats-filters__select--team"
        value={value}
        onChange={(event) => onChange(event.target.value as Requester)}
      >
        {REQUESTER_OPTIONS.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  );
}
