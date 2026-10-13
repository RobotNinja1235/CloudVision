import { Outlet } from "react-router-dom";

import { KnowledgeSourcesButton } from "@/features/ai/KnowledgeSources";
import { usePresence } from "@/features/presence/usePresence";
import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";

import { AppNav } from "./AppNav";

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
      <div className="app-shell" dir="rtl" lang="he">
        {/*
          Named explicitly. Phase 11's page renders its own <header> inside its
          <main>, and the accessibility mapping some tooling uses still treats
          that as a second banner. Labelling this one keeps the shell's
          landmark unambiguous without editing the accepted page.
        */}
        <header className="app-shell__header" aria-label="כותרת CloudVision">
          <div className="app-shell__brand">
            <span className="app-shell__logo" aria-hidden="true">
              ☁
            </span>
            <span className="app-shell__title">CloudVision</span>
          </div>
          <AppNav />
          {/*
            In the shell rather than on the AI page, because the question it
            answers - how current is what CloudVision knows - is the same
            question on every dashboard. A reader looking at a chart with a
            date they doubt is exactly who needs it.
          */}
          <KnowledgeSourcesButton />
        </header>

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
    </TimeRangeProvider>
  );
}
