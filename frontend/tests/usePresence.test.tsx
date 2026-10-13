/**
 * The browser tells the server that CloudVision is open: once at once, then once a minute, and again
 * when the tab comes back. It sends nothing but the fact, and a failed beat is not an error.
 */

import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { PRESENCE_INTERVAL_MS, usePresence } from "@/features/presence/usePresence";

let fetchMock: ReturnType<typeof vi.fn>;

beforeEach(() => {
  vi.useFakeTimers();
  fetchMock = vi.fn(async () => new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const beats = () => fetchMock.mock.calls.filter(([url]) => String(url).endsWith("/presence"));

describe("saying that CloudVision is open", () => {
  it("says so at once, as a POST with no body", () => {
    renderHook(() => usePresence());

    expect(beats()).toHaveLength(1);
    const [, init] = beats()[0] as [string, RequestInit];
    expect(init.method).toBe("POST");
    expect(init.body).toBeUndefined();
  });

  it("says so again every minute, and not between", () => {
    renderHook(() => usePresence());

    act(() => vi.advanceTimersByTime(PRESENCE_INTERVAL_MS - 1));
    expect(beats()).toHaveLength(1);
    act(() => vi.advanceTimersByTime(1));
    expect(beats()).toHaveLength(2);
    act(() => vi.advanceTimersByTime(PRESENCE_INTERVAL_MS * 3));
    expect(beats()).toHaveLength(5);
  });

  it("says so when the tab is shown again, not when it is hidden", () => {
    renderHook(() => usePresence());
    const before = beats().length;

    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(beats()).toHaveLength(before);

    Object.defineProperty(document, "hidden", { value: false, configurable: true });
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(beats()).toHaveLength(before + 1);
  });

  it("stops when the application is closed", () => {
    const { unmount } = renderHook(() => usePresence());
    unmount();

    act(() => vi.advanceTimersByTime(PRESENCE_INTERVAL_MS * 5));

    expect(beats()).toHaveLength(1);
  });

  it("does not mind a beat that fails", async () => {
    fetchMock.mockImplementation(async () => {
      throw new Error("offline");
    });
    renderHook(() => usePresence());

    await act(async () => {
      vi.advanceTimersByTime(PRESENCE_INTERVAL_MS);
    });

    expect(beats()).toHaveLength(2); // it tried again, and nothing was thrown
  });
});
