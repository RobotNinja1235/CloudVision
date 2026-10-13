/**
 * Loading a board's records in the background.
 *
 * What matters is the behaviour a meeting would notice - every record arrives, the
 * earliest first, without ever asking for one twice or for more than the server
 * accepts - and the behaviour it must never notice: a failed request, a filter
 * changed mid-load, a record approved while its batch was still in flight.
 */

import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { RECORDS_PER_REQUEST, RECORD_FRESH_MS, recordKey } from "@/api/coordination";
import {
  MAX_PREFETCHED,
  PREFETCH_DELAY_MS,
  chunk,
  isCovered,
  prefetchOrder,
  useRecordPrefetch,
} from "@/features/coordination/useRecordPrefetch";
import type { ActivityRecord, CoordinationActivity } from "@/types/coordination";

import { SYS, recordPayload } from "./coordinationFixtures";
import { createTestQueryClient, jsonResponse } from "./testUtils";

function activity(n: number, start = "2026-09-08T06:00:00+00:00"): CoordinationActivity {
  return {
    sys_id: SYS(n),
    number: `CHG${n}`,
    title: `Activity ${n}`,
    team: "Team",
    service: null,
    planned_start: start,
    planned_end: new Date(Date.parse(start) + 3_600_000).toISOString(),
    u_state: -5,
    state_label: "נפתח",
    u_type: 0,
    type_label: null,
    change_type: null,
    updated_at: null,
    approval: null,
  };
}

/** `count` activities, the n-th starting n minutes after the first. */
function activities(count: number, offset = 0): CoordinationActivity[] {
  return Array.from({ length: count }, (_, i) =>
    activity(offset + i + 1, new Date(Date.UTC(2026, 8, 8, 6, i)).toISOString()),
  );
}

interface Call {
  ids: string[];
  signal: AbortSignal | null | undefined;
  release: () => void;
}

/**
 * A fetch that answers `/records` with a whole record for every identity asked for.
 * `gated` holds each answer until the test releases it, so what is in flight is
 * known.
 */
function stubRecords(options: { gated?: boolean; failing?: boolean; failFirst?: number } = {}) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((input: unknown, init?: RequestInit) => {
      const ids = (new URL(String(input)).searchParams.get("ids") ?? "").split(",");
      const failing = options.failing || calls.length < (options.failFirst ?? 0);
      return new Promise<Response>((resolve, reject) => {
        const answer = () =>
          resolve(
            failing
              ? jsonResponse({ detail: "down" }, 503)
              : jsonResponse({
                  records: ids.map((id) => recordPayload(id, `Activity ${id}`)),
                  unknown: [],
                }),
          );
        init?.signal?.addEventListener("abort", () =>
          reject(new DOMException("aborted", "AbortError")),
        );
        calls.push({ ids, signal: init?.signal, release: answer });
        if (!options.gated) answer();
      });
    }),
  );
  return calls;
}

let client: QueryClient;

function mount(initial: CoordinationActivity[]) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  return renderHook(({ items }) => useRecordPrefetch(items), {
    wrapper,
    initialProps: { items: initial },
  });
}

const cached = (n: number) => client.getQueryData<ActivityRecord>(recordKey(SYS(n)));
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

beforeEach(() => {
  client = createTestQueryClient();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the order and the size of what is asked", () => {
  it("is earliest first, with the identity breaking a tie", () => {
    const items = [
      activity(3, "2026-09-08T09:00:00+00:00"),
      activity(2, "2026-09-08T06:00:00+00:00"),
      activity(1, "2026-09-08T06:00:00+00:00"),
    ];

    expect(prefetchOrder(items)).toEqual([SYS(1), SYS(2), SYS(3)]);
  });

  it("stops at a bound, keeping the earliest", () => {
    const many = activities(MAX_PREFETCHED + 25);

    const order = prefetchOrder([...many].reverse());

    expect(order).toHaveLength(MAX_PREFETCHED);
    expect(order[0]).toBe(SYS(1));
    expect(order.at(-1)).toBe(SYS(MAX_PREFETCHED));
  });

  it("divides into groups of at most the size, in order", () => {
    expect(chunk([1, 2, 3, 4, 5], 2)).toEqual([[1, 2], [3, 4], [5]]);
    expect(chunk([], 20)).toEqual([]);
    expect(chunk([1, 2], 20)).toEqual([[1, 2]]);
  });

  it("never asks the server for more than it accepts", () => {
    expect(RECORDS_PER_REQUEST).toBe(20);
  });
});

describe("what needs no request", () => {
  const key = recordKey(SYS(1));
  const record = () => recordPayload(SYS(1), "x") as unknown as ActivityRecord;

  it("is not covered when nothing is cached", () => {
    expect(isCovered(client, SYS(1))).toBe(false);
  });

  it("is covered by a fresh record", () => {
    client.setQueryData(key, record());

    expect(isCovered(client, SYS(1))).toBe(true);
  });

  it("is not covered by a record older than a record stays fresh", () => {
    client.setQueryData(key, record(), { updatedAt: Date.now() - RECORD_FRESH_MS - 1_000 });

    expect(isCovered(client, SYS(1))).toBe(false);
  });

  it("is not covered by a record that was invalidated", async () => {
    client.setQueryData(key, record());
    await client.invalidateQueries({ queryKey: key, refetchType: "none" });

    expect(isCovered(client, SYS(1))).toBe(false);
  });

  it("is covered while a request for it is on its way", () => {
    void client.fetchQuery({ queryKey: key, queryFn: () => new Promise<never>(() => {}) });

    expect(isCovered(client, SYS(1))).toBe(true);
  });
});

describe("loading a board", () => {
  it("asks for nothing when there are no activities", async () => {
    const calls = stubRecords();

    const { result } = mount([]);
    await sleep(PREFETCH_DELAY_MS + 100);

    expect(calls).toHaveLength(0);
    expect(result.current).toEqual({ total: 0, loaded: 0, state: "idle" });
  });

  it("puts every record in the cache the modal reads", async () => {
    stubRecords();

    const { result } = mount(activities(3));

    await waitFor(() => expect(result.current.state).toBe("done"));
    for (const n of [1, 2, 3]) {
      expect(cached(n)?.summary.sys_id).toBe(SYS(n));
    }
    expect(result.current).toEqual({ total: 3, loaded: 3, state: "done" });
  });

  it("goes twenty at a time, earliest first, one request after the other", async () => {
    const calls = stubRecords({ gated: true });

    const { result } = mount(activities(45));
    await waitFor(() => expect(calls).toHaveLength(1));

    expect(calls[0]!.ids).toEqual(Array.from({ length: 20 }, (_, i) => SYS(i + 1)));
    expect(result.current).toEqual({ total: 45, loaded: 0, state: "loading" });
    // The second request waits for the first: one in flight at a time.
    await sleep(100);
    expect(calls).toHaveLength(1);

    act(() => calls[0]!.release());
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]!.ids).toEqual(Array.from({ length: 20 }, (_, i) => SYS(i + 21)));
    expect(result.current.loaded).toBe(20);

    act(() => calls[1]!.release());
    await waitFor(() => expect(calls).toHaveLength(3));
    expect(calls[2]!.ids).toEqual(Array.from({ length: 5 }, (_, i) => SYS(i + 41)));

    act(() => calls[2]!.release());
    await waitFor(() => expect(result.current).toEqual({ total: 45, loaded: 45, state: "done" }));
  });

  it("asks for records and for nothing else - never for a file's bytes", async () => {
    stubRecords();
    const asked: string[] = [];
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", (input: unknown, init?: RequestInit) => {
      asked.push(new URL(String(input)).pathname);
      return inner(input as RequestInfo, init);
    });

    const { result } = mount(activities(3));

    await waitFor(() => expect(result.current.state).toBe("done"));
    // Every request is the batch of records; a record carries its files' metadata, and
    // loading it in the background never loads what the metadata describes.
    expect(asked.length).toBeGreaterThan(0);
    for (const path of asked) {
      expect(path).toMatch(/\/activity-coordination\/records$/);
      expect(path).not.toMatch(/attachments/);
    }
  });

  it("does not ask again for a record that is already fresh", async () => {
    const calls = stubRecords();
    client.setQueryData(recordKey(SYS(2)), recordPayload(SYS(2), "x") as unknown as ActivityRecord);

    const { result } = mount(activities(3));

    await waitFor(() => expect(result.current.state).toBe("done"));
    expect(calls).toHaveLength(1);
    expect(calls[0]!.ids).toEqual([SYS(1), SYS(3)]);
    expect(result.current.total).toBe(3);
  });

  it("asks for nothing at all when every record is already fresh", async () => {
    const calls = stubRecords();
    for (const n of [1, 2]) {
      client.setQueryData(
        recordKey(SYS(n)),
        recordPayload(SYS(n), "x") as unknown as ActivityRecord,
      );
    }

    const { result } = mount(activities(2));

    await waitFor(() => expect(result.current).toEqual({ total: 2, loaded: 2, state: "done" }));
    expect(calls).toHaveLength(0);
  });

  it("leaves a record whose own request is on its way to that request", async () => {
    const calls = stubRecords();
    void client.fetchQuery({
      queryKey: recordKey(SYS(1)),
      queryFn: () => new Promise<never>(() => {}),
    });

    const { result } = mount(activities(2));

    await waitFor(() => expect(result.current.state).toBe("done"));
    expect(calls[0]!.ids).toEqual([SYS(2)]);
  });

  it("keeps records for a meeting, not for the default five minutes", async () => {
    stubRecords();

    const { result } = mount(activities(1));
    await waitFor(() => expect(result.current.state).toBe("done"));

    expect(client.getQueryCache().find({ queryKey: recordKey(SYS(1)) })?.gcTime).toBe(30 * 60_000);
  });
});

describe("when the board changes", () => {
  it("does not start over because the list was rebuilt with the same members", async () => {
    const calls = stubRecords();
    const { result, rerender } = mount(activities(3));
    await waitFor(() => expect(result.current.state).toBe("done"));

    rerender({ items: [...activities(3)].reverse() });
    await sleep(PREFETCH_DELAY_MS + 100);

    expect(calls).toHaveLength(1);
    expect(result.current.state).toBe("done");
  });

  it("stops the job in flight and starts one for the new activities", async () => {
    const calls = stubRecords({ gated: true });
    const { result, rerender } = mount(activities(3));
    await waitFor(() => expect(calls).toHaveLength(1));

    rerender({ items: activities(2, 100) });

    expect(calls[0]!.signal?.aborted).toBe(true);
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]!.ids).toEqual([SYS(101), SYS(102)]);
    // The new board never shows the old one's progress.
    expect(result.current.total).toBe(2);

    act(() => calls[1]!.release());
    await waitFor(() => expect(result.current).toEqual({ total: 2, loaded: 2, state: "done" }));
    // What the abandoned job never delivered is not claimed.
    expect(cached(1)).toBeUndefined();
  });

  it("starts nothing for a board that is replaced before the pause is over", async () => {
    const calls = stubRecords();
    const { rerender } = mount(activities(3));

    rerender({ items: [] });
    await sleep(PREFETCH_DELAY_MS + 150);

    expect(calls).toHaveLength(0);
  });

  it("goes idle when the board empties", async () => {
    stubRecords();
    const { result, rerender } = mount(activities(2));
    await waitFor(() => expect(result.current.state).toBe("done"));

    rerender({ items: [] });

    expect(result.current).toEqual({ total: 0, loaded: 0, state: "idle" });
  });

  it("stops when the page is left", async () => {
    const calls = stubRecords({ gated: true });
    const { unmount } = mount(activities(3));
    await waitFor(() => expect(calls).toHaveLength(1));

    unmount();

    expect(calls[0]!.signal?.aborted).toBe(true);
  });
});

describe("what it must not disturb", () => {
  it("a failed request is silent, and the next group is still asked for", async () => {
    const calls = stubRecords({ failFirst: 1 });

    const { result } = mount(activities(25));

    await waitFor(() => expect(result.current).toEqual({ total: 25, loaded: 25, state: "done" }));
    expect(calls).toHaveLength(2);
    // The group that failed was not stored; the one after it was.
    expect(cached(1)).toBeUndefined();
    expect(cached(25)?.summary.sys_id).toBe(SYS(25));
  });

  it("gives up on a group quietly when the server fails, and finishes", async () => {
    stubRecords({ failing: true });

    const { result } = mount(activities(3));

    await waitFor(() => expect(result.current).toEqual({ total: 3, loaded: 3, state: "done" }));
    expect(cached(1)).toBeUndefined();
  });

  it("does not overwrite a record that was written while its batch was in flight", async () => {
    const calls = stubRecords({ gated: true });
    mount(activities(1));
    await waitFor(() => expect(calls).toHaveLength(1));

    // Opened and approved while the background request was still on its way.
    const approved = {
      ...(recordPayload(SYS(1), "x") as unknown as ActivityRecord),
      approval: { approved_at: "2026-09-03T07:30:00+00:00" },
    };
    client.setQueryData(recordKey(SYS(1)), approved);
    await act(async () => {
      calls[0]!.release();
      await sleep(100);
    });

    expect(cached(1)?.approval).not.toBeNull();
  });

  it("does replace a record that was older than the request", async () => {
    const calls = stubRecords({ gated: true });
    client.setQueryData(
      recordKey(SYS(1)),
      { ...(recordPayload(SYS(1), "old") as unknown as ActivityRecord) },
      { updatedAt: Date.now() - RECORD_FRESH_MS - 60_000 },
    );
    mount(activities(1));
    await waitFor(() => expect(calls).toHaveLength(1));

    act(() => calls[0]!.release());

    await waitFor(() => expect(cached(1)?.summary.title).toBe(`Activity ${SYS(1)}`));
  });
});
