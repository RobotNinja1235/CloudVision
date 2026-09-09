import { useEffect, useRef, useState } from "react";

import { useDeleteSession, useRenameSession, useSessions } from "@/api/sessions";
import type { SessionSummary } from "@/types/sessions";

import { activityOf, groupSessions, sessionTimeLabel } from "./grouping";

/**
 * The chat history.
 *
 * Reads persisted conversations and nothing else. There are no seeded titles
 * and no placeholder rows: an empty history renders as an empty history, which
 * is the truth about a deployment nobody has asked anything yet.
 *
 * Search is debounced rather than sent per keystroke, and the debounce is the
 * only timing this component owns. Stale-response protection is not: the query
 * is keyed by the search text, so a slow response for an abandoned query
 * resolves into a cache entry nobody is reading rather than overwriting the
 * current list.
 */

/** Long enough to stop typing, short enough not to feel like waiting. */
export const SEARCH_DEBOUNCE_MS = 300;

interface Props {
  activeSessionId: number | null;
  onOpenSession: (id: number) => void;
  onNewChat: () => void;
  /** Called when the conversation on screen is the one being deleted. */
  onActiveSessionDeleted: () => void;
}

export function SessionSidebar({
  activeSessionId,
  onOpenSession,
  onNewChat,
  onActiveSessionDeleted,
}: Props) {
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  const [menuFor, setMenuFor] = useState<number | null>(null);
  const [renaming, setRenaming] = useState<number | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [confirmingDelete, setConfirmingDelete] = useState<number | null>(null);
  const renameInput = useRef<HTMLInputElement | null>(null);

  const sessions = useSessions(debounced);
  const rename = useRenameSession();
  const remove = useDeleteSession();

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(search), SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    if (renaming !== null) {
      renameInput.current?.focus();
    }
  }, [renaming]);

  const groups = groupSessions(sessions.data?.sessions ?? [], new Date());

  function beginRename(session: SessionSummary) {
    setMenuFor(null);
    setConfirmingDelete(null);
    setRenaming(session.id);
    setDraftTitle(session.title);
  }

  function commitRename(id: number) {
    const title = draftTitle.trim();
    setRenaming(null);
    // A blank name would render as a row nobody can identify, and the backend
    // refuses it anyway. Keeping the old title is the useful outcome.
    if (title.length > 0) {
      rename.mutate({ id, title });
    }
  }

  function confirmDelete(id: number) {
    setConfirmingDelete(null);
    setMenuFor(null);
    remove.mutate(id, {
      onSuccess: () => {
        if (id === activeSessionId) {
          onActiveSessionDeleted();
        }
      },
    });
  }

  return (
    <aside className="ai-sidebar" aria-label="היסטוריית שיחות">
      <button type="button" className="ai-sidebar__new" onClick={onNewChat}>
        <span aria-hidden="true">+</span>
        שיחה חדשה
      </button>

      <div className="ai-sidebar__search">
        <span className="ai-sidebar__search-icon" aria-hidden="true">
          ⌕
        </span>
        <input
          type="search"
          className="ai-sidebar__search-input"
          placeholder="חיפוש בשיחות קודמות..."
          aria-label="חיפוש בשיחות קודמות"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>

      <div className="ai-sidebar__list">
        {sessions.isError ? (
          <p className="ai-sidebar__note" role="status">
            לא הצלחתי לטעון את היסטוריית השיחות.
          </p>
        ) : null}

        {!sessions.isError && groups.length === 0 ? (
          <p className="ai-sidebar__note">
            {debounced.trim().length > 0 ? "לא נמצאו שיחות תואמות." : "עדיין אין שיחות."}
          </p>
        ) : null}

        {groups.map((group) => (
          <section key={group.name} className="ai-sidebar__group">
            <h2 className="ai-sidebar__group-title">{group.name}</h2>
            <ul className="ai-sidebar__rows">
              {group.sessions.map((session) => (
                <li
                  key={session.id}
                  className={
                    session.id === activeSessionId
                      ? "ai-sidebar__row ai-sidebar__row--active"
                      : "ai-sidebar__row"
                  }
                >
                  {renaming === session.id ? (
                    <input
                      ref={renameInput}
                      className="ai-sidebar__rename"
                      aria-label={`שם חדש לשיחה ${session.title}`}
                      value={draftTitle}
                      onChange={(event) => setDraftTitle(event.target.value)}
                      onBlur={() => commitRename(session.id)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") {
                          commitRename(session.id);
                        }
                        if (event.key === "Escape") {
                          setRenaming(null);
                        }
                      }}
                    />
                  ) : (
                    <button
                      type="button"
                      className="ai-sidebar__open"
                      onClick={() => onOpenSession(session.id)}
                      aria-current={session.id === activeSessionId ? "true" : undefined}
                    >
                      <span className="ai-sidebar__row-icon" aria-hidden="true">
                        ▭
                      </span>
                      <span className="ai-sidebar__row-title">{session.title}</span>
                      <span className="ai-sidebar__row-time">
                        {sessionTimeLabel(activityOf(session), new Date())}
                      </span>
                    </button>
                  )}

                  {/*
                    Deleting is never one click on the row. The row itself opens
                    a conversation; removing one takes the menu, then the
                    confirmation - two deliberate acts, because the thing being
                    removed is a record of what was asked and answered.
                  */}
                  <button
                    type="button"
                    className="ai-sidebar__menu-button"
                    aria-label={`פעולות לשיחה ${session.title}`}
                    aria-expanded={menuFor === session.id}
                    onClick={() => {
                      setConfirmingDelete(null);
                      setMenuFor(menuFor === session.id ? null : session.id);
                    }}
                  >
                    ⋮
                  </button>

                  {menuFor === session.id ? (
                    <div className="ai-sidebar__menu" role="group" aria-label="פעולות לשיחה">
                      <button type="button" onClick={() => beginRename(session)}>
                        שינוי שם
                      </button>
                      <button
                        type="button"
                        className="ai-sidebar__danger"
                        onClick={() => setConfirmingDelete(session.id)}
                      >
                        מחיקה
                      </button>
                    </div>
                  ) : null}

                  {confirmingDelete === session.id ? (
                    <div className="ai-sidebar__confirm" role="alertdialog" aria-label="אישור מחיקה">
                      <p>למחוק את השיחה?</p>
                      <button
                        type="button"
                        className="ai-sidebar__danger"
                        onClick={() => confirmDelete(session.id)}
                      >
                        מחיקה
                      </button>
                      <button type="button" onClick={() => setConfirmingDelete(null)}>
                        ביטול
                      </button>
                    </div>
                  ) : null}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </aside>
  );
}
