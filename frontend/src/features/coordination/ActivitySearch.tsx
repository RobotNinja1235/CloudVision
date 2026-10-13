import { useEffect, useId, useMemo, useRef, useState } from "react";

import { MIN_SEARCH_LENGTH, useCoordinationSearch } from "@/api/coordination";
import type { SearchHit } from "@/types/coordination";

import { fullDateTime } from "./calendar";
import { highlightSegments, queryWords } from "./searchHighlight";

/**
 * The page's search: every field of every activity, not only the ones on the board.
 *
 * It looks in what CloudVision holds of each activity - the Change's own fields, its six
 * related tables and its files' names - and finds an activity that contains **every word**
 * typed, wherever they are in it. A hit says where it matched, with the words around the
 * match, and opens the activity's record. It reads PostgreSQL only: typing here never
 * reaches ServiceNow.
 *
 * **The query is the address bar's** (`q`), so a reload, Back and a shared link keep the
 * search; the box itself is the person's typing, applied after a short pause so each key
 * is not a request.
 */

/** How long typing must pause before the search is made. */
export const SEARCH_DELAY_MS = 300;

export interface ActivitySearchProps {
  /** The search in the address bar. */
  query: string;
  onQueryChange: (query: string) => void;
  onOpen: (sysId: string) => void;
  timeZone: string;
}

function Marked({ text, terms }: { text: string; terms: readonly string[] }) {
  return (
    <>
      {highlightSegments(text, terms).map((segment, index) =>
        segment.hit ? (
          <mark key={index} className="coord-search__mark">
            {segment.text}
          </mark>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  );
}

/** The interval, each date kept left-to-right inside the right-to-left line. */
function When({ hit, timeZone }: { hit: SearchHit; timeZone: string }) {
  if (!hit.planned_start || !hit.planned_end) return <>ללא תזמון תקין</>;
  return (
    <>
      <bdi dir="ltr">{fullDateTime(Date.parse(hit.planned_start), timeZone)}</bdi>
      {" – "}
      <bdi dir="ltr">{fullDateTime(Date.parse(hit.planned_end), timeZone)}</bdi>
    </>
  );
}

function Magnifier() {
  return (
    <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" focusable="false">
      <circle cx="11" cy="11" r="6.5" fill="none" stroke="currentColor" strokeWidth="2.2" />
      <path
        d="M16 16l5 5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function ActivitySearch({ query, onQueryChange, onOpen, timeZone }: ActivitySearchProps) {
  const [text, setText] = useState(query);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  // The latest callback, without making the typing timer start over whenever the page renders.
  const apply = useRef(onQueryChange);
  apply.current = onQueryChange;

  // The address bar changed under us (Back, a link): the box follows it.
  useEffect(() => {
    setText((current) =>
      queryWords(current).join(" ") === queryWords(query).join(" ") ? current : query,
    );
  }, [query]);

  // Typing is applied after a pause.
  useEffect(() => {
    if (text === query) return;
    const timer = window.setTimeout(() => apply.current(text), SEARCH_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [text, query]);

  const words = useMemo(() => queryWords(text), [text]);
  const searchable = queryWords(query).join(" ").length >= MIN_SEARCH_LENGTH;
  const settled = queryWords(query).join(" ") === words.join(" ");
  const search = useCoordinationSearch(query);
  const hits = useMemo(
    () => (searchable && settled ? (search.data?.items ?? []) : []),
    [searchable, settled, search.data],
  );

  useEffect(() => setActive(-1), [hits]);

  // A click outside closes the list; a click inside, or focus moving within, keeps it.
  useEffect(() => {
    if (!open) return;
    const away = (event: Event) => {
      if (root.current && !root.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  const choose = (hit: SearchHit) => {
    setOpen(false);
    onOpen(hit.sys_id);
  };

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === "Escape") {
      if (open) setOpen(false);
      else if (text) setText("");
      return;
    }
    if (hits.length === 0) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      setOpen(true);
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive((current) => (current + step + hits.length) % hits.length);
    } else if (event.key === "Enter") {
      const hit = hits[active >= 0 ? active : 0];
      if (hit) {
        event.preventDefault();
        choose(hit);
      }
    }
  };

  const showPanel = open && words.join(" ").length > 0;
  const typedEnough = words.join(" ").length >= MIN_SEARCH_LENGTH;
  const waiting =
    typedEnough && (!settled || search.isPending || search.isFetching) && !search.isError;
  const terms = search.data?.terms ?? words;

  let body: React.ReactNode;
  if (!typedEnough) {
    body = <p className="coord-search__note">{`הקלידו לפחות ${MIN_SEARCH_LENGTH} תווים`}</p>;
  } else if (search.isError && settled) {
    body = (
      <p className="coord-search__note coord-search__note--error" role="alert">
        <span>החיפוש נכשל</span>{" "}
        <button type="button" className="coord-link-button" onClick={() => void search.refetch()}>
          נסה שוב
        </button>
      </p>
    );
  } else if (waiting && hits.length === 0) {
    body = (
      <p className="coord-search__note" role="status">
        מחפש…
      </p>
    );
  } else if (search.data && settled && hits.length === 0) {
    body = (
      <p className="coord-search__note" role="status">
        {`לא נמצאו פעילויות עבור "${search.data.query}"`}
      </p>
    );
  } else {
    body = (
      <>
        <p className="coord-search__count" role="status">
          {search.data?.truncated
            ? `מוצגות ${hits.length} מתוך ${search.data.total} פעילויות. כדי לצמצם, הוסיפו מילים לחיפוש.`
            : search.data?.total === 1
              ? "נמצאה פעילות אחת"
              : `נמצאו ${search.data?.total ?? hits.length} פעילויות`}
        </p>
        <ul className="coord-search__list" role="listbox" id={listId} aria-label="תוצאות החיפוש">
          {hits.map((hit, index) => (
            <li
              key={hit.sys_id}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === active}
              className={`coord-search__hit${index === active ? " coord-search__hit--active" : ""}`}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(hit)}
            >
              <span className="coord-search__headline">
                <bdi dir="ltr" className="coord-search__number">
                  <Marked text={hit.number ?? "—"} terms={terms} />
                </bdi>
                <span className="coord-search__title">
                  <Marked text={hit.title ?? "ללא כותרת"} terms={terms} />
                </span>
              </span>
              <span className="coord-search__meta">
                {[hit.team, hit.state_label].filter(Boolean).join(" · ")}
                {hit.team || hit.state_label ? " · " : ""}
                <When hit={hit} timeZone={timeZone} />
              </span>
              {hit.matches.length > 0 ? (
                <ul className="coord-search__matches">
                  {hit.matches.map((match) => (
                    <li key={`${match.field}:${match.snippet}`}>
                      <span className="coord-search__where">{match.label}</span>
                      <span className="coord-search__snippet">
                        <Marked text={match.snippet} terms={terms} />
                      </span>
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ul>
      </>
    );
  }

  return (
    <div className="coord-search" ref={root} role="search" onKeyDown={onKeyDown}>
      <div className="coord-search__field">
        <span className="coord-search__icon">
          <Magnifier />
        </span>
        <input
          ref={input}
          type="search"
          aria-label="חיפוש פעילות"
          className="coord-search__input"
          placeholder="חיפוש פעילות..."
          value={text}
          maxLength={120}
          autoComplete="off"
          spellCheck={false}
          role="combobox"
          aria-expanded={showPanel}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
          onChange={(event) => {
            setText(event.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
        />
        {text ? (
          <button
            type="button"
            className="coord-search__clear"
            aria-label="ניקוי החיפוש"
            onClick={() => {
              setText("");
              onQueryChange("");
              input.current?.focus();
            }}
          >
            ×
          </button>
        ) : null}
      </div>
      {showPanel ? <div className="coord-search__panel">{body}</div> : null}
    </div>
  );
}
