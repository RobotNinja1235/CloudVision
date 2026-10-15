import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";

import { App } from "@/App";
import { createQueryClient } from "@/queryClient";
import "@/styles/global.css";
// After the global sheet, and scoped to the three dashboards it styles: see its header.
import "@/styles/dashboards.css";
// The AI page in motion: scoped to `.page--ai`, so it cannot reach anything else.
import "@/styles/ai-motion.css";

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
