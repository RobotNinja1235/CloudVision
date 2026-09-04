import { useState } from "react";
import { NavLink, useLocation } from "react-router-dom";

import type { NavRoute } from "@/navigation/routes";
import { NAV_ROUTES } from "@/navigation/routes";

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
 */

function isGroupActive(group: NavRoute, pathname: string): boolean {
  // `startsWith`, because the Change dashboard now carries its filter state in
  // the path - `/statistics/changes/today` is the same destination as
  // `/statistics/changes`, and the group must stay highlighted on both.
  return (group.children ?? []).some(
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

function NavItem({ route }: { route: NavRoute }) {
  return (
    <NavLink
      to={route.path}
      className={({ isActive }) => itemClass(isActive, route.implemented)}
      // Not `end`: the Change dashboard's range lives in the path, so
      // `/statistics/changes/today` must keep its nav item highlighted. The
      // paths here are siblings rather than nested, so prefix matching cannot
      // highlight two of them at once.
    >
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
  const activeChild = isGroupActive(group, pathname);
  // Seeded from the route, then owned by the user. `open || activeChild` held
  // it open forever on a child page: the click flipped the state and the
  // disjunction immediately overrode it.
  const [open, setOpen] = useState(activeChild);
  const panelId = `nav-group-${group.path.replace(/\W+/g, "-")}`;

  return (
    <li className="app-nav__item app-nav__item--group">
      <button
        type="button"
        className={`app-nav__link app-nav__group-toggle${
          activeChild ? " app-nav__link--active" : ""
        }`}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((current) => !current)}
      >
        {group.label}
        <span className="app-nav__chevron" aria-hidden="true">
          {open ? "▾" : "◂"}
        </span>
      </button>
      <ul id={panelId} className="app-nav__submenu" hidden={!open}>
        {(group.children ?? []).map((child) => (
          <li key={child.path} className="app-nav__item">
            <NavItem route={child} />
          </li>
        ))}
      </ul>
    </li>
  );
}

export function AppNav() {
  return (
    <nav className="app-nav" aria-label="ניווט ראשי">
      <ul className="app-nav__list">
        {NAV_ROUTES.map((route) =>
          route.children?.length ? (
            <NavGroup key={route.path} group={route} />
          ) : (
            <li key={route.path} className="app-nav__item">
              <NavItem route={route} />
            </li>
          ),
        )}
      </ul>
    </nav>
  );
}
