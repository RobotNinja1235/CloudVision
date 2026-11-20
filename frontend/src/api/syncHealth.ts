import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

/**
 * Is what CloudVision shows in step with ServiceNow (`GET /api/sync/health`).
 *
 * The backend answers from what it stored, never from the instance, so this says "not synchronised"
 * exactly when the instance or the scheduler is what is down.
 */
export type SyncHealthState = "ok" | "delayed" | "out_of_sync" | "never_synced" | "not_configured";

export interface SyncProblem {
  /** The ServiceNow table, or `activity_children` for the cycle of the activities. */
  source: string;
  /** `delayed`, `stale` or `never_synced`. */
  freshness: string;
  last_success_at: string | null;
  /** How its latest run ended, when it did not succeed. */
  last_status: string | null;
  last_error: string | null;
}

export interface SyncHealth {
  state: SyncHealthState;
  generated_at: string;
  interval_minutes: number;
  /** The moment everything is surely current to: the oldest last success of any source. */
  last_success_at: string | null;
  behind_minutes: number | null;
  /** Hourly rounds that fell due since and did not complete. */
  missed_rounds: number;
  next_round_at: string | null;
  /** Where the next read of what is behind starts: the oldest stored position. */
  resumes_from: string | null;
  problems: SyncProblem[];
}

export const SYNC_HEALTH_QUERY_KEY = ["sync-health"] as const;

/**
 * Asked once a minute: an outage should show within a minute of the page being open, and go
 * within a minute of the first round that completes after it. A failed request says nothing (the
 * banner is a diagnostic; it must never be the thing that takes a page down).
 */
export function useSyncHealth() {
  return useQuery({
    queryKey: SYNC_HEALTH_QUERY_KEY,
    queryFn: () => apiFetch<SyncHealth>("/sync/health"),
    staleTime: 30_000,
    refetchInterval: 60_000,
  });
}
