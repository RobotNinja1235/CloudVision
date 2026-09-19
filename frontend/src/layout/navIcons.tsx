/**
 * The dashboard marks in the Cloud Statistics menu.
 *
 * Keyed by route path rather than carried on `NAV_ROUTES`, which is a `.ts`
 * module describing destinations - putting components in it would make the
 * navigation config a rendering concern and drag JSX into every consumer of
 * it, including the router's own tests.
 *
 * Inline SVG, never emoji: an emoji renders in the platform's own colour and
 * shape, and these are meant to read as one blue set. Each is `aria-hidden`,
 * because it sits beside the destination's name and announcing "bar chart,
 * activities" would only add noise.
 *
 * Elements rather than components. There are four fixed marks and no props to
 * vary, so a component per glyph would be indirection for its own sake - and
 * it would make this a module that exports a function beside four components,
 * which is the shape fast refresh cannot follow.
 *
 * A destination with no mark here simply renders without one, so adding a
 * route never breaks the menu.
 */

import type { ReactNode } from "react";

const STROKE = {
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.9,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": true,
  focusable: false,
  className: "app-nav__icon",
} as const;

const MARKS: Record<string, ReactNode> = {
  // פעילויות - the analytics dashboard.
  "/statistics/changes": (
    <svg {...STROKE} fill="currentColor" stroke="none">
      <rect x="3" y="12" width="4.4" height="9" rx="1" />
      <rect x="9.8" y="7" width="4.4" height="14" rx="1" />
      <rect x="16.6" y="3" width="4.4" height="18" rx="1" />
    </svg>
  ),
  // בעיות - an internal fault.
  "/statistics/problems": (
    <svg {...STROKE}>
      <path d="M12 3.6 21 19.4H3z" />
      <path d="M12 9.6v4.2" />
      <path d="M12 16.6h.01" />
    </svg>
  ),
  // בקשות - a submitted service request.
  "/statistics/requests": (
    <svg {...STROKE}>
      <path d="M14 3H7a1.6 1.6 0 0 0-1.6 1.6v14.8A1.6 1.6 0 0 0 7 21h10a1.6 1.6 0 0 0 1.6-1.6V7.6z" />
      <path d="M14 3v4.6h4.6" />
      <path d="M8.8 12.5h6.4M8.8 16h4.6" />
    </svg>
  ),
  // טיקטים - a customer's ticket.
  "/statistics/incidents": (
    <svg {...STROKE}>
      <path d="M3 8.4V6.2h18v2.2a2.6 2.6 0 0 0 0 5.2v2.2H3v-2.2a2.6 2.6 0 0 0 0-5.2z" />
      <path d="M14.4 6.2v11.6" />
    </svg>
  ),
};

/** The mark for a destination, or null when it has none. */
export function navIconFor(path: string): ReactNode {
  return MARKS[path] ?? null;
}
