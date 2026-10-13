import { useEffect } from "react";

import { apiFetch } from "@/api/client";

/**
 * Tells the server that CloudVision is open in this browser, once a minute.
 *
 * The scheduled synchronisation of ServiceNow runs only while somebody has the application open; this
 * is how it knows. It sends nothing but the fact - no page, no user - writes only a timestamp on the
 * server, and never makes the server contact ServiceNow. A failure is ignored: the next beat tries
 * again, and the synchronisation simply waits.
 */
export const PRESENCE_INTERVAL_MS = 60_000;

export function usePresence(): void {
  useEffect(() => {
    const beat = () => {
      void apiFetch("/presence", { method: "POST" }).catch(() => undefined);
    };
    beat();
    const timer = window.setInterval(beat, PRESENCE_INTERVAL_MS);
    const visible = () => {
      if (!document.hidden) beat();
    };
    document.addEventListener("visibilitychange", visible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, []);
}
