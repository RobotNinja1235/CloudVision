import { useEffect, useRef, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";

import { useUiConfig } from "@/api/uiConfig";
import type { NavRoute } from "@/navigation/routes";
import { NAV_ROUTES } from "@/navigation/routes";

import { navIconFor } from "./navIcons";

/**
 * The product navigation.
 *
 * Rendered from `NAV_ROUTES`, so what the header offers and what the router
 * serves cannot disagree.
 *
 * Two decisions worth stating.
 *
 * **Future destinations are links, not disabled stubs.** They go somewhere
 * real - a placeholder that names the feature and the phase that owns it. A
 * greyed-out item tells the visitor nothing; a link that says "this arrives in
 * Phase 14" tells them exactly where they are. They carry a marker so the
 * navigation never implies the dashboard is built.
 *
 * **The submenu is a disclosure, not a hover menu.** Hover menus are
 * unreachable by keyboard and awkward on touch. This is a button that toggles,
 * with `aria-expanded`, and it starts open when a child route is active so a
 * deep link does not land the visitor in a collapsed group.
 *
 * *Starts* open - it is not held open. The two facts are separate: which route
 * is active, and whether the user wants the list showing. Deriving the second
 * from the first made the toggle inert on exactly the pages it matters on,
 * because a user standing on a child route could press the button and watch
 * nothing happen. The route still drives the initial value and the active
 * styling; only the user drives the disclosure after that.
 *
 * **It closes the way a menu is expected to.** Choosing a destination, clicking
 * anywhere outside it, or pressing Escape all dismiss it. Before, only the
 * toggle did: the menu followed the reader onto the page they had just chosen
 * and sat over its content until they went back and closed it by hand.
 */

/** The child of `group` the address is on, or on something below. */
function activeChildOf(group: NavRoute, pathname: string): NavRoute | undefined {
  // `startsWith`, so a route below a destination is still that destination: the Change
  // dashboard's old range addresses (`/statistics/changes/last-week`, which now redirect to
  // `/statistics/changes?range=last-week`) keep the group highlighted on the way.
  return (group.children ?? []).find(
    (child) => pathname === child.path || pathname.startsWith(`${child.path}/`),
  );
}

function itemClass(isActive: boolean, implemented: boolean): string {
  return [
    "app-nav__link",
    isActive ? "app-nav__link--active" : "",
    implemented ? "" : "app-nav__link--planned",
  ]
    .filter(Boolean)
    .join(" ");
}

function NavItem({
  route,
  icon = false,
  onNavigate,
}: {
  route: NavRoute;
  /** Whether to draw this destination's mark. Only the submenu does. */
  icon?: boolean;
  onNavigate?: () => void;
}) {
  return (
    <NavLink
      to={route.path}
      className={({ isActive }) => itemClass(isActive, route.implemented)}
      // Not `end`: a route below a destination (the Change dashboard's old
      // `/statistics/changes/today`) must keep its nav item highlighted. The
      // paths here are siblings rather than nested, so prefix matching cannot
      // highlight two of them at once.
      onClick={onNavigate}
    >
      {/* Before the label, so the mark sits on the leading edge of the row as
          it does in the reference. */}
      {icon ? navIconFor(route.path) : null}
      {route.label}
      {route.implemented ? null : (
        <span className="app-nav__planned-marker" aria-hidden="true">
          •
        </span>
      )}
    </NavLink>
  );
}

function NavGroup({ group }: { group: NavRoute }) {
  const { pathname } = useLocation();
  const activeChildRoute = activeChildOf(group, pathname);
  const activeChild = activeChildRoute !== undefined;
  // Seeded from the route, then owned by the user. `open || activeChild` held
  // it open forever on a child page: the click flipped the state and the
  // disjunction immediately overrode it.
  const [open, setOpen] = useState(activeChild);
  const panelId = `nav-group-${group.path.replace(/\W+/g, "-")}`;
  // The trigger and the panel together. One boundary rather than two refs
  // compared separately, so a click that lands on either - or on anything
  // inside the panel on its way to a link - is inside the menu.
  const boundary = useRef<HTMLLIElement | null>(null);
  const toggle = useRef<HTMLButtonElement | null>(null);

  /*
   * Dismissal, while the menu is open and only then.
   *
   * Both listeners are registered by one effect keyed on `open`, so a closed
   * menu costs nothing and a re-render cannot leave a second pair behind - the
   * cleanup removes exactly the handlers this run added.
   *
   * `mousedown` rather than `click`: a click that begins inside the menu and
   * ends outside it (a drag over a label) is not a dismissal, and pressing
   * down outside is the moment the reader has decided to leave.
   */
  useEffect(() => {
    if (!open) {
      return;
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        // Focus goes back to the trigger, not wherever it happened to be: a
        // keyboard user who dismisses a menu should still be standing on the
        // thing that opens it.
        toggle.current?.focus();
      }
    }
    function onPointerDown(event: MouseEvent) {
      if (boundary.current?.contains(event.target as Node)) {
        return;
      }
      setOpen(false);
    }
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onPointerDown);
    };
  }, [open]);

  return (
    <li className="app-nav__item app-nav__item--group" ref={boundary}>
      <button
        ref={toggle}
        // Drawn afresh when the page *within* the group changes. The group's link is already the
        // active one while the reader moves from one of its pages to another, so nothing about it
        // would change - and its arrival, which is how a click on this category is answered, would
        // play for the first page and never again. A new key is a new element, and a new element
        // plays it.
        key={activeChildRoute?.path ?? "outside"}
        type="button"
        className={`app-nav__link app-nav__group-toggle${
          activeChild ? " app-nav__link--active" : ""
        }`}
        aria-expanded={open}
        aria-controls={panelId}
        aria-haspopup="menu"
        onClick={() => setOpen((current) => !current)}
      >
        {group.label}
        {/* One chevron that turns, rather than two glyphs swapped in text:
            the turn is the click feedback, and `aria-expanded` already carries
            the state for anyone who cannot see it. */}
        <svg
          className="app-nav__chevron"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.6"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          focusable="false"
        >
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
      <ul id={panelId} className="app-nav__submenu" hidden={!open}>
        {(group.children ?? []).map((child) => (
          <li key={child.path} className="app-nav__item">
            {/* Closing on selection is what stops the menu following the
                reader onto the page they just chose. */}
            <NavItem route={child} icon onNavigate={() => setOpen(false)} />
          </li>
        ))}
      </ul>
    </li>
  );
}

/**
 * The "Sights" link, last in the header, after DCI: a word and a small chain beside it, opening an
 * address in a new tab. It is not a page of the application - no route, no active state - so it is
 * not in `NAV_ROUTES`; where it goes is the backend's setting (`SIGHTS_URL`, served by `/api/ui-config`),
 * so the owner can point it somewhere else later without a rebuild, and it is not drawn while
 * there is nowhere to point it.
 */
function SightsLink() {
  const href = useUiConfig().data?.sights_url ?? null;
  if (!href) return null;
  return (
    <li className="app-nav__item">
      <a
        className="app-nav__link app-nav__link--external"
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        title="נפתח בלשונית חדשה"
      >
        Sights
        <svg
          className="app-nav__external"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
          focusable="false"
        >
          <path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71" />
          <path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71" />
        </svg>
        <span className="visually-hidden">(נפתח בלשונית חדשה)</span>
      </a>
    </li>
  );
}

export function AppNav() {
  const list = useRef<HTMLUListElement | null>(null);
  const { pathname } = useLocation();

  // On a phone the links are one row that scrolls sideways (`mobile.css`); the page the reader is on is
  // brought to the middle of it, so the row never opens on a stretch that does not show where they are.
  // Where the links all fit - a desktop - there is nothing to scroll and nothing happens.
  useEffect(() => {
    const row = list.current;
    // The one that is drawn: on a phone the group's own button is hidden and its child is the link.
    const active = [...(row?.querySelectorAll<HTMLElement>(".app-nav__link--active") ?? [])].find(
      (link) => link.getClientRects().length > 0,
    );
    if (!row || !active || row.scrollWidth <= row.clientWidth) {
      return;
    }
    const rowBox = row.getBoundingClientRect();
    const box = active.getBoundingClientRect();
    row.scrollBy({ left: box.left + box.width / 2 - (rowBox.left + rowBox.width / 2) });
  }, [pathname]);

  return (
    <nav className="app-nav" aria-label="ניווט ראשי">
      <ul className="app-nav__list" ref={list}>
        {NAV_ROUTES.map((route) =>
          route.children?.length ? (
            <NavGroup key={route.path} group={route} />
          ) : (
            <li key={route.path} className="app-nav__item">
              <NavItem route={route} />
            </li>
          ),
        )}
        <SightsLink />
      </ul>
    </nav>
  );
}
