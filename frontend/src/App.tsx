import type { ReactElement } from "react";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";

import { AppShell } from "@/layout/AppShell";
import { CHANGE_BASE_PATH, presetForSlug } from "@/navigation/changeRanges";
import { routableRoutes } from "@/navigation/routes";
import { ActivityCoordinationPage } from "@/pages/ActivityCoordinationPage";
import { AiHomePage } from "@/pages/AiHomePage";
import { BigProjectPage } from "@/pages/BigProjectPage";
import { IncidentsPage } from "@/pages/IncidentsPage";
import { RequestsPage } from "@/pages/RequestsPage";
import { ChangeActivityPage } from "@/pages/ChangeActivityPage";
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
};

/**
 * The pages whose address takes a part after the one in the navigation. The AI page's conversation
 * is `/ai/12`: one route for both `/ai` and `/ai/12`, so the page stays mounted - the answer on
 * screen is not thrown away and fetched again - when the address moves from the new chat to the
 * conversation it has just become.
 */
const ROUTE_PATTERNS: Record<string, string> = {
  "/ai": "/ai/:sessionId?",
};

/**
 * `/statistics/changes/last-week`, the address the Activities dashboard used to have, opens the
 * dashboard on `/statistics/changes?range=last-week`, the form every dashboard's address has. A
 * bookmark or a link somebody sent keeps working; the other parameters (team, dates) are kept, and
 * a slug that names no range is dropped so the page puts its own right.
 */
function LegacyChangeRange() {
  const { rangeSlug } = useParams<{ rangeSlug?: string }>();
  const { search, hash } = useLocation();
  // The range first, as every dashboard writes it, then whatever else the old address carried.
  const params = new URLSearchParams();
  if (rangeSlug !== undefined && presetForSlug(rangeSlug) !== undefined) {
    params.set("range", rangeSlug);
  }
  for (const [key, value] of new URLSearchParams(search)) {
    if (key !== "range") params.append(key, value);
  }
  const query = params.toString();
  return (
    <Navigate replace to={{ pathname: CHANGE_BASE_PATH, search: query ? `?${query}` : "", hash }} />
  );
}

export function App() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        {/* AI/Home is the product home: it is the first navigation item, and
            it is the page a person opening CloudVision wants. */}
        <Route path="/" element={<Navigate to="/ai" replace />} />
        <Route path="/teams" element={<Navigate to="/ai" replace />} />

        {routableRoutes().map((route) => (
          <Route
            key={route.path}
            path={ROUTE_PATTERNS[route.path] ?? route.path}
            element={IMPLEMENTED_PAGES[route.path] ?? <ComingSoonPage />}
          />
        ))}

        {/* The Change dashboard used to carry its range in the path. Its address is now the
            one the other dashboards have (`?range=`), and the old one is sent to it. */}
        <Route path="/statistics/changes/:rangeSlug" element={<LegacyChangeRange />} />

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
