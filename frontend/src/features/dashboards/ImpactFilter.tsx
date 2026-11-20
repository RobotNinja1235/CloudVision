import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { SLA_FIRST_RESPONSE, impactColourStyle } from "./constants";

/**
 * The Impact filter: a multi-select that shows what it holds.
 *
 * The selected levels are chips with a remove mark, as the design draws them, and the field opens a
 * listbox to add or drop any level. Several levels are an OR; the filter as a whole is an AND with
 * the team and the range, which the API applies.
 *
 * **At least one level stays selected.** The last chip's mark is disabled: an empty selection would
 * have to mean "nothing" or "everything", and both are the wrong thing to show on a control that
 * lists what it contains.
 *
 * It is a field inside the shared filter card, wearing that card's classes, so the three fields -
 * range, team, impact - are laid out by one grid and read as one control.
 *
 * Keyboard: the toggle opens the list and moves focus into it; arrows move, space and enter toggle
 * a level, escape closes and gives focus back. A click outside closes it.
 */

export interface ImpactOption {
  value: string;
  label: string;
}

/**
 * A grey circle with a "?" beside the field's name. Hovering it - or focusing it - shows how long a first answer
 * may take for each SLA before it turns yellow and before it turns red. On Requests only the two
 * levels a request has are listed, with the same times.
 */
function SlaInfo({ levels }: { levels: readonly string[] }) {
  const tipId = useId();
  const rows = SLA_FIRST_RESPONSE.filter((row) => levels.includes(row.value));
  return (
    <span
      className="ops-sla-info"
      tabIndex={0}
      role="note"
      aria-label="זמני תגובה ראשונה לפי SLA"
      aria-describedby={tipId}
    >
      <span className="ops-sla-info__mark" aria-hidden="true">
        ?
      </span>
      <span id={tipId} role="tooltip" className="ops-sla-info__tip">
        <strong className="ops-sla-info__title">זמן תגובה ראשונה לפי SLA</strong>
        <table className="ops-sla-info__table">
          <thead>
            <tr>
              <th scope="col">SLA</th>
              <th scope="col">
                <span className="ops-sla-info__dot" data-state="warn" aria-hidden="true" />
                הופך לצהוב אחרי
              </th>
              <th scope="col">
                <span className="ops-sla-info__dot" data-state="late" aria-hidden="true" />
                הופך לאדום אחרי
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.value}>
                <th scope="row">
                  <span
                    className="ops-impact__dot"
                    data-level={row.value}
                    style={impactColourStyle(row.value)}
                    aria-hidden="true"
                  />
                  {row.label}
                </th>
                <td>{row.yellow}</td>
                <td>{row.red}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </span>
    </span>
  );
}

export function ImpactFilter({
  options,
  selected,
  onChange,
}: {
  options: readonly ImpactOption[];
  selected: readonly string[];
  onChange: (levels: readonly string[]) => void;
}) {
  const labelId = useId();
  const menuId = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLUListElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  useEffect(() => {
    if (open) menu.current?.focus();
  }, [open]);

  const chosen = options.filter((option) => selected.includes(option.value));
  const only = chosen.length === 1;

  function flip(value: string) {
    if (selected.includes(value)) {
      // Never down to nothing: see the module note.
      if (selected.length > 1) onChange(selected.filter((level) => level !== value));
    } else {
      onChange([...selected, value]);
    }
  }

  function close() {
    setOpen(false);
    toggle.current?.focus();
  }

  function onKey(event: KeyboardEvent<HTMLUListElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((index) => (index + 1) % options.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => (index - 1 + options.length) % options.length);
    } else if (event.key === " " || event.key === "Enter") {
      event.preventDefault();
      const current = options[active];
      if (current) flip(current.value);
    } else if (event.key === "Tab") {
      setOpen(false);
    }
  }

  return (
    <div
      className={`stats-filters__field ops-impact${options.length >= 4 ? " ops-impact--four" : ""}`}
      ref={root}
    >
      <span className="ops-impact__heading">
        <span id={labelId} className="stats-filters__label ops-impact__label">
          SLA
        </span>
        <SlaInfo levels={options.map((option) => option.value)} />
      </span>

      <div className="ops-impact__control" data-open={open}>
        <ul className="ops-impact__chips" aria-label="רמות Impact שנבחרו">
          {chosen.map((option) => (
            <li
              key={option.value}
              className="ops-impact__chip"
              data-level={option.value}
              style={impactColourStyle(option.value)}
            >
              <span>{option.label}</span>
              <button
                type="button"
                className="ops-impact__remove"
                aria-label={`הסר ${option.label}`}
                disabled={only}
                onClick={() => flip(option.value)}
              >
                <svg viewBox="0 0 12 12" aria-hidden="true" focusable="false">
                  <path d="M2.5 2.5l7 7M9.5 2.5l-7 7" />
                </svg>
              </button>
            </li>
          ))}
        </ul>
        <button
          ref={toggle}
          type="button"
          className="ops-impact__toggle"
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={open ? menuId : undefined}
          aria-labelledby={labelId}
          onClick={() => setOpen((current) => !current)}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M5 9l7 7 7-7" />
          </svg>
        </button>
      </div>

      {open ? (
        <ul
          ref={menu}
          id={menuId}
          className="ops-impact__menu"
          role="listbox"
          aria-multiselectable="true"
          aria-labelledby={labelId}
          aria-activedescendant={`${menuId}-${options[active]?.value ?? ""}`}
          tabIndex={0}
          onKeyDown={onKey}
        >
          {options.map((option, index) => {
            const isSelected = selected.includes(option.value);
            return (
              <li
                key={option.value}
                id={`${menuId}-${option.value}`}
                role="option"
                aria-selected={isSelected}
                className="ops-impact__option"
                data-active={index === active}
                onMouseEnter={() => setActive(index)}
                onClick={() => flip(option.value)}
              >
                <span className="ops-impact__check" aria-hidden="true">
                  {isSelected ? "✓" : ""}
                </span>
                <span
                  className="ops-impact__dot"
                  data-level={option.value}
                  style={impactColourStyle(option.value)}
                  aria-hidden="true"
                />
                {option.label}
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}
