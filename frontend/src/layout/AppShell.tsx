import { useEffect, useRef } from "react";
import { Outlet, useLocation, useNavigationType } from "react-router-dom";

import { KnowledgeSourcesButton } from "@/features/ai/KnowledgeSources";
import { PageSearch, PageSearchProvider } from "@/features/search/PageSearch";
import { SyncBanner } from "@/features/sync/SyncBanner";
import { usePresence } from "@/features/presence/usePresence";
import { ThemeToggle } from "@/features/theme/ThemeToggle";
import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";

import { AppNav } from "./AppNav";

/**
 * A page opens at its top.
 *
 * The browser keeps the scroll position across a client-side navigation, so a reader who had
 * scrolled down one dashboard and chose another landed in the middle of it - and the page's
 * entrance, which plays from the top, happened off the screen. Choosing a destination now starts
 * it where its title is.
 *
 * Only when the *path* changes: a new range, team or filter is the same page asking for different
 * data, and the reader who changed it from the sticky header is where they meant to stay. And not
 * on Back or Forward, where the browser's own restoration is what the reader expects.
 */
function ScrollToTopOnNavigation() {
  const { pathname } = useLocation();
  const navigationType = useNavigationType();
  const latestType = useRef(navigationType);
  latestType.current = navigationType;

  useEffect(() => {
    if (latestType.current === "POP") {
      return;
    }
    const scroller = document.scrollingElement;
    if (scroller) {
      scroller.scrollTop = 0;
    }
  }, [pathname]);

  return null;
}

/**
 * The shared CloudVision chrome.
 *
 * A layout route: routed pages render into the `Outlet` below rather than each
 * page importing a header for itself. That is what makes the shell one thing
 * to change instead of one thing per page.
 *
 * **The provider wraps the outlet; the control does not live here.** Selection
 * has to survive navigation between dashboards - mounting the provider per page
 * would reset the range every time the user moved between two that share it -
 * but since Phase 17.1 the *control* belongs to each statistics page's own
 * sticky header (`StatisticsHeader`), beside the title it filters.
 *
 * The shell used to render a floating toolbar above the outlet for routes
 * declaring `usesTimeFilter`. Keeping it would now show two range selectors on
 * every dashboard: one in the strip and one in the header. The flag survives
 * because it still says which routes take part in the shared range - it is read
 * by the pages and by the navigation - it simply no longer summons a second
 * control.
 */
export function AppShell() {
  usePresence();
  return (
    <TimeRangeProvider>
      <PageSearchProvider>
        <div className="app-shell" dir="rtl" lang="he">
          <ScrollToTopOnNavigation />
          {/*
          Named explicitly. Phase 11's page renders its own <header> inside its
          <main>, and the accessibility mapping some tooling uses still treats
          that as a second banner. Labelling this one keeps the shell's
          landmark unambiguous without editing the accepted page.
        */}
          <header className="app-shell__header" aria-label="כותרת CloudVision">
            <div className="app-shell__brand">
              {/* Drawn, not typed: the cloud character is a different picture on every platform's
                  fonts, and at this size the difference is the mark. */}
              <span className="app-shell__logo" aria-hidden="true">
                <svg
                  className="app-shell__logo-mark"
                  viewBox="0 0 24 24"
                  fill="currentColor"
                  focusable="false"
                >
                  <path d="M17.6 19H7.1a5.1 5.1 0 0 1-.9-10.12A6.5 6.5 0 0 1 18.7 9.4 4.8 4.8 0 0 1 17.6 19z" />
                </svg>
              </span>
              <span className="app-shell__title">CloudVision</span>
            </div>
            <AppNav />
            {/* The search of every page: it names the records of the page it is on. */}
            <PageSearch />
            {/*
            In the shell rather than on the AI page, because the question it
            answers - how current is what CloudVision knows - is the same
            question on every dashboard. A reader looking at a chart with a
            date they doubt is exactly who needs it.
          */}
            <KnowledgeSourcesButton />
            {/* The last control of the header: bright or dark, remembered in this browser. */}
            <ThemeToggle />
          </header>

          {/*
            On every page, under the header, only while the system is behind ServiceNow: the same
            question as the knowledge sources button above, answered without anyone opening it.
          */}
          <SyncBanner />

          {/*
          A div, not a <main>. Every routed page already provides its own main
          landmark - AI/Home has done since Phase 11 - and nesting one inside
          another is invalid, gives the document two main regions, and breaks
          any test that asks for "the" main. The shell owns the chrome; a page
          owns its content landmark.
        */}
          <div className="app-shell__content">
            <Outlet />
          </div>
        </div>
      </PageSearchProvider>
    </TimeRangeProvider>
  );
}
