import type { ReactElement } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { AppShell } from "@/layout/AppShell";
import { routableRoutes } from "@/navigation/routes";
import { ActivityCoordinationPage } from "@/pages/ActivityCoordinationPage";
import { AiHomePage } from "@/pages/AiHomePage";
import { BigProjectPage } from "@/pages/BigProjectPage";
import { IncidentsPage } from "@/pages/IncidentsPage";
import { RequestsPage } from "@/pages/RequestsPage";
import { ChangeActivityPage } from "@/pages/ChangeActivityPage";
import { CloudTeamsPage } from "@/pages/CloudTeamsPage";
import { ComingSoonPage } from "@/pages/ComingSoonPage";
import { DciPage } from "@/pages/DciPage";
import { HomePage } from "@/pages/HomePage";
import { NotFoundPage } from "@/pages/NotFoundPage";
import { ProblemsPage } from "@/pages/ProblemsPage";

/**
 * The pages a real implementation exists for, by path.
 *
 * Everything else in `NAV_ROUTES` resolves to the placeholder. Driving that
 * from the shared metadata rather than a second hand-written list means a
 * later phase makes its page real by adding it here and flipping
 * `implemented`, with no chance of the nav and the router disagreeing.
 */
const IMPLEMENTED_PAGES: Record<string, ReactElement> = {
  "/ai": <AiHomePage />,
  "/statistics/changes": <ChangeActivityPage />,
  "/statistics/incidents": <IncidentsPage />,
  "/statistics/requests": <RequestsPage />,
  "/statistics/problems": <ProblemsPage />,
  "/big-project": <BigProjectPage />,
  "/coordination": <ActivityCoordinationPage />,
  "/dci": <DciPage />,
  "/teams": <CloudTeamsPage />,
};

export function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        {/* AI/Home is the product home: it is the first navigation item, and
            it is the page a person opening CloudVision wants. */}
        <Route path="/" element={<Navigate to="/ai" replace />} />

        {routableRoutes().map((route) => (
          <Route
            key={route.path}
            path={route.path}
            element={IMPLEMENTED_PAGES[route.path] ?? <ComingSoonPage />}
          />
        ))}

        {/* The Change dashboard carries its selected time range in the path,
            so a filter selection is a place: refresh, Back, Forward and a
            pasted link all restore it without any of them being special-cased.
            The bare path above still resolves - the page canonicalises it to
            the default range with a replace navigation. */}
        <Route path="/statistics/changes/:rangeSlug" element={<ChangeActivityPage />} />

        {/* The Phase 01 infrastructure view. Kept reachable for operators but
            deliberately outside the product navigation - it reports on the
            deployment, not on the cloud estate. */}
        <Route path="/system" element={<HomePage />} />

        {/* Unknown paths render inside the shell, so the navigation is still
            there to leave by. */}
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}
