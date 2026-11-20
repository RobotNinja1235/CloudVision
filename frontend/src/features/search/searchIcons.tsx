/**
 * The mark on each of the four buttons in the header of the search list.
 *
 * To change a mark, change its entry below and nothing else: the buttons read this table and no
 * other file draws them. They start as the marks of the Cloud Statistics menu, in the same colour,
 * so a button and the tab it stands for look alike. Inline SVG that takes the text colour
 * (`currentColor`), never an emoji, which would draw in the platform's own colours.
 */

import type { ReactNode } from "react";

import type { SearchPage } from "@/api/dashboards";

const STROKE = {
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.9,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  "aria-hidden": true,
  focusable: false,
  className: "ops-records__tab-icon",
} as const;

export const SEARCH_ICONS: Record<SearchPage, ReactNode> = {
  // פעילויות
  changes: (
    <svg {...STROKE} fill="currentColor" stroke="none">
      <rect x="3" y="12" width="4.4" height="9" rx="1" />
      <rect x="9.8" y="7" width="4.4" height="14" rx="1" />
      <rect x="16.6" y="3" width="4.4" height="18" rx="1" />
    </svg>
  ),
  // טיקטים
  incidents: (
    <svg {...STROKE}>
      <path d="M3 8.4V6.2h18v2.2a2.6 2.6 0 0 0 0 5.2v2.2H3v-2.2a2.6 2.6 0 0 0 0-5.2z" />
      <path d="M14.4 6.2v11.6" />
    </svg>
  ),
  // בקשות
  requests: (
    <svg {...STROKE}>
      <path d="M14 3H7a1.6 1.6 0 0 0-1.6 1.6v14.8A1.6 1.6 0 0 0 7 21h10a1.6 1.6 0 0 0 1.6-1.6V7.6z" />
      <path d="M14 3v4.6h4.6" />
      <path d="M8.8 12.5h6.4M8.8 16h4.6" />
    </svg>
  ),
  // תקלות
  problems: (
    <svg {...STROKE}>
      <path d="M12 3.6 21 19.4H3z" />
      <path d="M12 9.6v4.2" />
      <path d="M12 16.6h.01" />
    </svg>
  ),
};
