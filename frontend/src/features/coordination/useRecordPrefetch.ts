import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  COORDINATION_QUERY_ROOT,
  RECORDS_PER_REQUEST,
  RECORD_FRESH_MS,
  RECORD_KEPT_MS,
  fetchRecords,
  recordKey,
} from "@/api/coordination";
import type { CoordinationActivity } from "@/types/coordination";

/**
 * Loading a whole board's records in the background.
 *
 * The meeting opens activity after activity, and each record is eight or more
 * ServiceNow reads. Asked for on the click, every one of them is a wait. So as
 * soon as the board has its activities - which is as soon as a filter has been
 * chosen - the page asks for their records, twenty to a request, and puts each in
 * the cache entry the modal reads. The click then finds the record already there.
 *
 * What it takes care over:
 *
 * - **Chronological, one request at a time.** The meeting goes through the board
 *   in time order, so the records it will want first are fetched first; and one
 *   request in flight at a time keeps the load on ServiceNow small and steady.
 *   (A request is cheap for what it carries: all twenty records share each of its
 *   ServiceNow reads.)
 * - **Nothing twice.** A record that is already fresh - from an earlier load, or
 *   because somebody opened it - is not asked for again, and neither is one whose
 *   own request is on its way.
 * - **A new filter is a new job.** Choosing other dates stops the job in flight
 *   and starts one for the new board. What the old one already stored stays.
 * - **Bounded.** A month can hold hundreds of activities; the first
 *   {@link MAX_PREFETCHED} in time order are loaded and the rest load on the click.
 * - **Silent on failure.** A record that could not be preloaded is loaded when it
 *   is opened, with its own error and its own retry. There is nothing for the
 *   meeting to do about it, so nothing is said.
 */

/** How many activities one board loads in the background at most. */
export const MAX_PREFETCHED = 200;

/**
 * A short pause before the first request, so a reader clicking through three
 * week presets starts one job and not three.
 */
export const PREFETCH_DELAY_MS = 150;

export interface PrefetchProgress {
  /** Activities whose records the board is loading in the background. */
  total: number;
  /** How many of them are now in the cache (or have been given up on). */
  loaded: number;
  state: "idle" | "loading" | "done";
}

const IDLE: PrefetchProgress = { total: 0, loaded: 0, state: "idle" };

/** Earliest first - the order a meeting reads a board in. */
export function prefetchOrder(activities: readonly CoordinationActivity[]): string[] {
  return [...activities]
    .sort(
      (a, b) =>
        Date.parse(a.planned_start) - Date.parse(b.planned_start) ||
        a.sys_id.localeCompare(b.sys_id),
    )
    .slice(0, MAX_PREFETCHED)
    .map((activity) => activity.sys_id);
}

export function chunk<T>(items: readonly T[], size: number): T[][] {
  const groups: T[][] = [];
  for (let start = 0; start < items.length; start += size) {
    groups.push(items.slice(start, start + size));
  }
  return groups;
}

/** Whether a record needs no request: it is cached and fresh, or one is on its way. */
export function isCovered(queryClient: QueryClient, sysId: string): boolean {
  const state = queryClient.getQueryState(recordKey(sysId));
  if (!state) return false;
  if (state.fetchStatus === "fetching") return true;
  return (
    state.data !== undefined &&
    !state.isInvalidated &&
    Date.now() - state.dataUpdatedAt < RECORD_FRESH_MS
  );
}

async function loadBoard(
  queryClient: QueryClient,
  ids: readonly string[],
  signal: AbortSignal,
  report: (progress: PrefetchProgress) => void,
): Promise<void> {
  // Records the modal keeps cached are kept for a meeting, not for the default five
  // minutes: a board left open while the room settles still opens instantly.
  queryClient.setQueryDefaults([COORDINATION_QUERY_ROOT, "record"], { gcTime: RECORD_KEPT_MS });

  const pending = ids.filter((id) => !isCovered(queryClient, id));
  let loaded = ids.length - pending.length;
  report({ total: ids.length, loaded, state: pending.length > 0 ? "loading" : "done" });

  for (const group of chunk(pending, RECORDS_PER_REQUEST)) {
    if (signal.aborted) return;
    // Something the reader opened while the last request ran is already covered.
    const wanted = group.filter((id) => !isCovered(queryClient, id));
    if (wanted.length > 0) {
      const askedAt = Date.now();
      try {
        const answer = await fetchRecords(wanted, signal);
        for (const record of answer.records) {
          const key = recordKey(record.summary.sys_id);
          // The answer describes the moment it was asked. A record written since -
          // opened and approved while this was in flight - is newer than it is.
          const current = queryClient.getQueryState(key);
          if (current?.data !== undefined && current.dataUpdatedAt >= askedAt) continue;
          queryClient.setQueryData(key, record);
        }
      } catch {
        if (signal.aborted) return;
        // Loaded on the click instead, with its own error and retry.
      }
    }
    if (signal.aborted) return;
    loaded += group.length;
    report({ total: ids.length, loaded, state: loaded >= ids.length ? "done" : "loading" });
  }
}

/**
 * Loads the records of `activities` in the background and says how far it has got.
 * The job restarts only when the *set* of activities changes, never because the
 * list was rebuilt with the same members.
 */
export function useRecordPrefetch(activities: readonly CoordinationActivity[]): PrefetchProgress {
  const queryClient = useQueryClient();
  // What a job reports is kept with the board it was for, so a new board never
  // shows the old one's "12 of 40" in the moment before its own job has begun.
  const [reported, setReported] = useState({ signature: "", progress: IDLE });
  const signature = prefetchOrder(activities).join(",");

  useEffect(() => {
    if (signature === "") return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void loadBoard(queryClient, signature.split(","), controller.signal, (progress) => {
        if (!controller.signal.aborted) setReported({ signature, progress });
      });
    }, PREFETCH_DELAY_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [signature, queryClient]);

  return signature !== "" && reported.signature === signature ? reported.progress : IDLE;
}
