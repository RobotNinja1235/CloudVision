/**
 * Choosing a service from the catalogue. Choosing - never naming.
 *
 * This is the one control that enforces the source boundary at the point an
 * operator meets it. There is no free-text field here and no "add a service"
 * affordance, because a service typed into a box is not a service: the
 * catalogue is ServiceNow's, and accepting one would start a second list
 * beside the authoritative one that drifts away from it.
 *
 * The search is debounced - see `useDebounced` - because typing "postgres" is
 * eight keystrokes and a request per keystroke is seven answers nobody reads.
 *
 * Results show the number and the owning team beside the name because service
 * names repeat - two "Gateway" entries are told apart by their number, not by
 * hope.
 */

import { useMemo, useState } from "react";

import { useServices } from "@/api/knowledge";
import type { CloudService } from "@/types/knowledge";

import { useDebounced } from "./useDebounced";

export function ServiceSelector({
  label,
  onSelect,
  /** Services already chosen, or the service being edited. Shown, never selectable. */
  excluded = [],
  busy = false,
}: {
  label: string;
  onSelect: (service: CloudService) => void;
  excluded?: string[];
  busy?: boolean;
}) {
  const [query, setQuery] = useState("");
  const debounced = useDebounced(query);
  const services = useServices(debounced);
  const blocked = useMemo(() => new Set(excluded), [excluded]);

  const results = services.data?.services ?? [];

  return (
    <div className="service-selector">
      <label className="knowledge-field">
        <span className="knowledge-field__label">{label}</span>
        <input
          type="search"
          className="knowledge-input"
          value={query}
          placeholder="חיפוש בקטלוג ServiceNow"
          onChange={(event) => setQuery(event.target.value)}
          disabled={busy}
        />
      </label>

      {services.isError ? (
        <p className="knowledge-note knowledge-note--error" role="status">
          לא הצלחתי לטעון את קטלוג השירותים.
        </p>
      ) : null}

      {services.isFetching && results.length === 0 ? (
        <p className="knowledge-note" role="status">
          טוען…
        </p>
      ) : null}

      {!services.isFetching && !services.isError && results.length === 0 ? (
        <p className="knowledge-note" role="status">
          לא נמצא שירות מתאים. שירותים מגיעים מ-ServiceNow ולא ניתן ליצור אותם כאן.
        </p>
      ) : null}

      {results.length > 0 ? (
        <ul className="service-selector__results">
          {results.map((service) => {
            const alreadyChosen = blocked.has(service.sys_id);
            return (
              <li key={service.sys_id}>
                <button
                  type="button"
                  className="service-selector__option"
                  onClick={() => onSelect(service)}
                  disabled={alreadyChosen || busy}
                  aria-disabled={alreadyChosen}
                >
                  <span className="service-selector__name">{service.name ?? service.sys_id}</span>
                  {service.number ? (
                    <span className="technical" dir="ltr">
                      {service.number}
                    </span>
                  ) : null}
                  {service.assignment_group ? (
                    <span className="service-selector__team">{service.assignment_group}</span>
                  ) : null}
                  {alreadyChosen ? <span className="service-selector__chosen">נבחר</span> : null}
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
