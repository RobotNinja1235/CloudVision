import { Outlet, useLocation } from "react-router-dom";

import { KnowledgeSourcesButton } from "@/features/ai/KnowledgeSources";
import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";
import { findRoute } from "@/navigation/routes";

import { AppNav } from "./AppNav";

/**
 * The shared CloudVision chrome.
 *
 * A layout route: routed pages render into the `Outlet` below rather than each
 * page importing a header for itself. That is what makes the shell one thing
 * to change instead of one thing per page.
 *
 * **The toolbar is opt-in.** A route declares `usesTimeFilter` and the shell
 * mounts the shared filter above it; every other page gets none. Forcing the
 * dashboard filter onto every route would put a time control on AI/Home - where
 * it means nothing and would invite exactly the confusion Phase 11's per-turn
 * timezone contract exists to avoid - and onto Activity Coordination, which
 * owns its own week navigation in Phase 18.
 *
 * The provider wraps the outlet regardless, so selection survives navigation
 * between dashboards. Mounting it per page would reset the range every time
 * the user moved between two dashboards that share it.
 */
export function AppShell() {
  const { pathname } = useLocation();
  const route = findRoute(pathname);
  const showTimeFilter = route?.usesTimeFilter ?? false;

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

        {showTimeFilter ? (
          <div className="app-shell__toolbar">
            <TimeRangeSelector />
          </div>
        ) : null}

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
