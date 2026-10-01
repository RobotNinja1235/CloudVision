/**
 * One description of the product's navigation, used by the router and the nav.
 *
 * Two lists that must agree are one list too many. The router builds its
 * routes from this, the header renders its links from this, and a page added
 * in a later phase becomes real by changing `implemented` here rather than by
 * remembering to edit both.
 *
 * `implemented` is the field that keeps the navigation honest. A destination
 * whose analytics belong to Phase 14 is shown, reachable and clearly labelled
 * as not built yet - never rendered as a working dashboard with nothing in it.
 * `phase` is what the placeholder tells the visitor.
 */

export interface NavRoute {
  /** Router path. */
  path: string;
  /** Hebrew label shown in the product. */
  label: string;
  /** Stable English name for code and tests. */
  name: string;
  /** Whether the destination is a real implemented page. */
  implemented: boolean;
  /** Which phase owns the feature, for a truthful placeholder. */
  phase: number;
  /** Whether the page mounts the shared dashboard time filter. */
  usesTimeFilter: boolean;
  /** Nested destinations, for Cloud Statistics. */
  children?: NavRoute[];
}

/**
 * The product navigation.
 *
 * The Cloud Statistics group is a heading with destinations beneath it rather
 * than a page of its own: there is no "all statistics" view, and inventing one
 * would be a Phase 13+ decision made early.
 */
export const NAV_ROUTES: readonly NavRoute[] = [
  {
    /*
     * `AI`, and nothing else. The label read `AI / בית` while this was the
     * landing page and the assistant at once, and the slash made a nav item
     * look like a breadcrumb - a trail to a `בית` that has never existed as a
     * destination. Phase 15.2 gave the page a history sidebar and a hero of
     * its own, which is what it is: the assistant.
     */
    path: "/ai",
    label: "AI",
    name: "AI",
    implemented: true,
    phase: 11,
    usesTimeFilter: false,
  },
  {
    path: "/statistics",
    label: "סטטיסטיקות הענן",
    name: "Cloud Statistics",
    implemented: false,
    phase: 13,
    usesTimeFilter: false,
    children: [
      {
        path: "/statistics/changes",
        label: "פעילויות",
        name: "Change Activity Dashboard",
        implemented: true,
        phase: 13,
        usesTimeFilter: true,
      },
      {
        path: "/statistics/incidents",
        // `incident` is a customer's ticket. The label said תקלות, which is
        // the word for an internal fault - and the page next to it, over the
        // table that actually holds those, said טיקטים.
        label: "טיקטים",
        name: "Customer Ticket Dashboard",
        implemented: true,
        phase: 14,
        usesTimeFilter: true,
      },
      {
        path: "/statistics/requests",
        label: "בקשות",
        name: "Request Dashboard",
        implemented: true,
        phase: 15,
        usesTimeFilter: true,
      },
      {
        // **"תקלות", and the owner's word for it.** This destination is the
        // Problem dashboard - an internal cloud fault or outage - and the owner
        // names it `תקלות`; every word on the page follows. It was `בעיות`
        // through Phase 16.1, when `תקלה`/`טיקט` meant an Incident, and the
        // choice was reversed on purpose: `טיקטים` is the customer's ticket and
        // already has its own label, so the word `תקלה` is free for the fault.
        path: "/statistics/problems",
        label: "תקלות",
        name: "Internal Problem Dashboard",
        implemented: true,
        phase: 16,
        usesTimeFilter: true,
      },
    ],
  },
  {
    path: "/big-project",
    label: "הפרויקט הגדול",
    name: "Big Project",
    implemented: true,
    phase: 17,
    /*
     * True since the owner's review of 2026-10-01. It was deliberately false
     * from Phase 17, on the argument that the page's two sections run on
     * different clocks - a WhatsApp discussion happens when it is written, a
     * Change is planned for a window that may be months away - so one range
     * would have to mean two things. The owner asked for the dashboards' own
     * `טווח זמן` control, with the Activities page's logic, in the header. The
     * clocks are still different and the server still reads each on its own: a
     * message by when it was sent, an activity by its planned start.
     */
    usesTimeFilter: true,
  },
  {
    path: "/coordination",
    label: "תיאום פעילויות",
    name: "Activity Coordination",
    implemented: true,
    phase: 18,
    // The page has its own week presets and day/week/month calendar. Mounting
    // the dashboard filter here would give it two competing time controls, and
    // its window is a set of local dates rather than the shared `{from,to}`.
    usesTimeFilter: false,
  },
  {
    /*
     * Real since Phase 20. The shared range reaches the page's history section
     * only; the topology above it is the current state and ignores the range.
     */
    path: "/dci",
    label: "DCI",
    name: "DCI",
    implemented: true,
    phase: 20,
    usesTimeFilter: true,
  },
  {
    /*
     * Real since Phase 15.5, which gave the page its first working content:
     * knowledge management. `phase` still reads 21 because that is the phase
     * that owns team and organisation management itself - people, roles,
     * rosters - which is not built. The page says so above the section, which
     * is the right place for that caveat: the destination works, and marking
     * it unbuilt would hide a section people are meant to use.
     */
    path: "/teams",
    label: "צוותי הענן",
    name: "Cloud Teams",
    implemented: true,
    phase: 21,
    usesTimeFilter: false,
  },
] as const;

/** Every route with a page, flattened - groups themselves are not pages. */
export function routableRoutes(): NavRoute[] {
  const flattened: NavRoute[] = [];
  for (const route of NAV_ROUTES) {
    if (route.children?.length) {
      flattened.push(...route.children);
    } else {
      flattened.push(route);
    }
  }
  return flattened;
}

/** Look up a route by path, including nested destinations. */
export function findRoute(path: string): NavRoute | undefined {
  return routableRoutes().find((route) => route.path === path);
}
