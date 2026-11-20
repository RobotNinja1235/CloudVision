import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";

import { bidiDir } from "@/components/bidi";
import { useDeleteSession, useRenameSession, useSessions } from "@/api/sessions";
import type { SessionSummary } from "@/types/sessions";

import { activityOf, groupSessions, sessionTimeLabel } from "./grouping";
import { MoreIcon, PlusIcon, SearchIcon } from "./icons";
import { sessionPath } from "./sessionPath";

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
  /**
   * Called when a conversation is chosen, in addition to the navigation. A row is a link to the
   * conversation's own address (`/ai/12`), so opening it - by click, keyboard, a new tab - is the
   * link's job; the page follows the address.
   */
  onOpenSession?: (id: number) => void;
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
  const menuButton = useRef<HTMLButtonElement | null>(null);
  const menu = useRef<HTMLDivElement | null>(null);

  const sessions = useSessions(debounced);
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = sessions;
  const sentinel = useRef<HTMLDivElement | null>(null);
  const list = useRef<HTMLDivElement | null>(null);

  // The history is the whole of it: reaching the end of the loaded conversations asks for the next
  // page, so scrolling down never stops at an arbitrary thirty.
  useEffect(() => {
    const target = sentinel.current;
    if (!target || !hasNextPage || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting) && !isFetchingNextPage) {
          void fetchNextPage();
        }
      },
      { root: list.current, rootMargin: "0px 0px 160px 0px" },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [hasNextPage, isFetchingNextPage, fetchNextPage, sessions.data?.sessions.length]);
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

  useEffect(() => {
    if (menuFor === null) return;
    function onMouseDown(event: MouseEvent) {
      const target = event.target as Node;
      if (menu.current?.contains(target) || menuButton.current?.contains(target)) return;
      setMenuFor(null);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      setMenuFor(null);
      menuButton.current?.focus();
    }
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onMouseDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [menuFor]);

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
        שיחה חדשה
        <PlusIcon className="ai-sidebar__new-icon" />
      </button>

      <div className="ai-sidebar__search">
        <input
          type="search"
          className="ai-sidebar__search-input"
          placeholder="חיפוש בשיחות..."
          aria-label="חיפוש בשיחות קודמות"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
        <SearchIcon className="ai-sidebar__search-icon" />
      </div>

      <h2 className="ai-sidebar__title">היסטוריית שיחות</h2>

      <div className="ai-sidebar__list" ref={list}>
        {sessions.isError ? (
          <p className="ai-sidebar__note" role="status">
            היסטוריית השיחות לא נטענה.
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
                    <Link
                      to={sessionPath(session.id)}
                      className="ai-sidebar__open"
                      onClick={() => onOpenSession?.(session.id)}
                      aria-current={session.id === activeSessionId ? "true" : undefined}
                      title={session.title}
                    >
                      <span className="ai-sidebar__row-text">
                        <span className="ai-sidebar__row-title" dir={bidiDir(session.title)}>
                          <span className="ai-sidebar__row-title-content">{session.title}</span>
                        </span>
                        <span className="ai-sidebar__row-time">
                          {sessionTimeLabel(activityOf(session), new Date())}
                        </span>
                      </span>
                    </Link>
                  )}

                  {/*
                    Deleting is never one click on the row. The row itself opens
                    a conversation; removing one takes the menu, then the
                    confirmation - two deliberate acts, because the thing being
                    removed is a record of what was asked and answered.
                  */}
                  <button
                    ref={menuFor === session.id ? menuButton : undefined}
                    type="button"
                    className="ai-sidebar__menu-button"
                    aria-label={`פעולות לשיחה ${session.title}`}
                    aria-expanded={menuFor === session.id}
                    onClick={() => {
                      setConfirmingDelete(null);
                      setMenuFor(menuFor === session.id ? null : session.id);
                    }}
                  >
                    <MoreIcon />
                  </button>

                  {menuFor === session.id ? (
                    <div
                      ref={menu}
                      className="ai-sidebar__menu"
                      role="group"
                      aria-label="פעולות לשיחה"
                    >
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
                    <div
                      className="ai-sidebar__confirm"
                      role="alertdialog"
                      aria-label="אישור מחיקה"
                    >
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

        {hasNextPage ? (
          <div ref={sentinel} className="ai-sidebar__more">
            <button
              type="button"
              className="ai-sidebar__more-button"
              disabled={isFetchingNextPage}
              onClick={() => void fetchNextPage()}
            >
              {isFetchingNextPage ? "טוען שיחות…" : "הצג שיחות קודמות"}
            </button>
          </div>
        ) : null}
      </div>
    </aside>
  );
}
