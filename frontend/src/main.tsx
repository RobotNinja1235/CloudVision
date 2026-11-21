import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { App } from "@/App";
import { initTheme } from "@/features/theme/theme";
import { createQueryClient } from "@/queryClient";
import "@/styles/global.css";
// The sources window beyond ServiceNow (Grafana, Postgres DB) and the choice between them.
import "@/styles/sources.css";
// After the global sheet, and scoped to the three dashboards it styles: see its header.
import "@/styles/dashboards.css";
// The chip and the tile in the corners of a chart card: classes of their own, on every dashboard.
import "@/styles/card-corners.css";
// Scoped record details for Tickets, Requests and Problems; Activities keep their existing styles.
import "@/styles/record-detail.css";
// The AI page in motion: scoped to `.page--ai`, so it cannot reach anything else.
import "@/styles/ai-motion.css";
// Everything else that moves: a page arriving, a dialog opening, a control answering the pointer.
import "@/styles/motion.css";
// The theme switch in the header, and the motion of the switch itself.
import "@/styles/theme-toggle.css";
// A phone: the page, the header, the dialogs and the dashboards for a screen of 640px and under. It is
// one media query from top to bottom, so nothing of it reaches a laptop or a desktop.
import "@/styles/mobile.css";
// Last: the dark theme answers to `html[data-theme="dark"]` and to nothing else, so bright is untouched.
import "@/styles/theme-dark.css";

// The remembered theme is applied before the first render (index.html did it before the first paint).
initTheme();

const container = document.getElementById("root");
if (!container) {
  throw new Error("Root element #root was not found in index.html");
}

createRoot(container).render(
  <StrictMode>
    <QueryClientProvider client={createQueryClient()}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
