/**
 * The DCI page's own range selection.
 *
 * It is the shared time-range state held separately, so the cases are the ones
 * the provider's own tests ask of that state - a default, a preset, a custom
 * range, an invalid one, a zone arriving late - plus what is its own: the hour
 * presets, a custom range to the minute, and a rolling hour that keeps rolling.
 */

import { QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useDciRange } from "@/features/dci/useDciRange";

import { createTestQueryClient, jsonResponse } from "./testUtils";

const NOW = Date.parse("2026-09-30T12:00:00+03:00");
const HOUR = 3_600_000;

function stubConfig(timezone = "Asia/Jerusalem") {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => jsonResponse({ timezone, servicenow_base_url: null })),
  );
}

function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={createTestQueryClient()}>{children}</QueryClientProvider>;
}

function render(options: Parameters<typeof useDciRange>[0] = { now: NOW }) {
  return renderHook(() => useDciRange(options), { wrapper });
}

beforeEach(() => stubConfig());

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the default", () => {
  it("opens on the same range every other dashboard opens on: the last three months", () => {
    const { result } = render();

    expect(result.current.preset).toBe("last_3_months");
    // From the start of 30 June to the start of 1 October, Jerusalem time: the three
    // months up to and including today - the same window the shared range resolves.
    expect(result.current.range?.from).toBe("2026-06-29T21:00:00.000Z");
    expect(result.current.range?.to).toBe("2026-09-30T21:00:00.000Z");
    expect(result.current.error).toBe("");
    expect(result.current.timezone).toBe("Asia/Jerusalem");
  });

  it("holds today, from its first minute to its last, for a custom range", () => {
    const { result } = render();

    expect(result.current.custom).toEqual({ start: "2026-09-30T00:00", end: "2026-09-30T23:59" });
  });
});

describe("the hour presets", () => {
  it.each([
    ["last_hour", 1],
    ["last_3_hours", 3],
    ["last_12_hours", 12],
  ] as const)("%s ends at the clock and spans %i hours", (preset, hours) => {
    const { result } = render();

    act(() => result.current.setPreset(preset));

    expect(result.current.preset).toBe(preset);
    expect(Date.parse(result.current.range?.to ?? "")).toBe(NOW);
    expect(
      Date.parse(result.current.range?.to ?? "") - Date.parse(result.current.range?.from ?? ""),
    ).toBe(hours * HOUR);
  });
});

describe("a custom range to the minute", () => {
  it("resolves the two moments in the application zone", () => {
    const { result } = render();

    act(() => result.current.setPreset("custom"));
    act(() => result.current.setCustom({ start: "2026-09-30T13:00", end: "2026-09-30T15:30" }));

    expect(result.current.range?.from).toBe("2026-09-30T10:00:00.000Z");
    expect(result.current.range?.to).toBe("2026-09-30T12:30:00.000Z");
    expect(result.current.error).toBe("");
  });

  it("offers no range, and says why, while the end is not after the start", () => {
    const { result } = render();

    act(() => result.current.setPreset("custom"));
    act(() => result.current.setCustom({ start: "2026-09-30T15:00", end: "2026-09-30T13:00" }));

    expect(result.current.range).toBeNull();
    expect(result.current.error).toBe(
      "טווח הזמן אינו תקין. מועד הסיום חייב להיות אחרי מועד ההתחלה.",
    );
  });

  it("recovers once the moments make sense again", () => {
    const { result } = render();
    act(() => result.current.setPreset("custom"));
    act(() => result.current.setCustom({ start: "2026-09-30T15:00", end: "2026-09-30T13:00" }));

    act(() => result.current.setCustom({ start: "2026-09-30T12:00", end: "2026-09-30T13:00" }));

    expect(result.current.range).not.toBeNull();
    expect(result.current.error).toBe("");
  });

  it("is not carried by a day: a default range does not turn into the previous one", () => {
    const { result } = render();
    act(() => result.current.setPreset("custom"));

    // Untouched defaults are today's whole day; they resolve, and are a day long.
    expect(
      Date.parse(result.current.range?.to ?? "") - Date.parse(result.current.range?.from ?? ""),
    ).toBe(24 * HOUR - 60_000);
  });
});

describe("a zone that arrives late", () => {
  it("moves an untouched default to the zone's own day", async () => {
    stubConfig("America/Los_Angeles");
    const { result } = render({ now: Date.parse("2026-10-01T02:00:00Z") });

    // Before the configuration answers the product fallback (Jerusalem) is the
    // zone: it is already the first of October there.
    expect(result.current.custom.start).toBe("2026-10-01T00:00");

    // Los Angeles is still on the thirtieth.
    await waitFor(() => expect(result.current.custom.start).toBe("2026-09-30T00:00"));
    expect(result.current.timezone).toBe("America/Los_Angeles");
  });

  it("leaves a range the reader edited where they put it", async () => {
    stubConfig("America/Los_Angeles");
    const { result } = render({ now: Date.parse("2026-10-01T02:00:00Z") });
    act(() => result.current.setCustom({ start: "2026-08-01T08:00", end: "2026-08-01T09:00" }));

    await waitFor(() => expect(result.current.timezone).toBe("America/Los_Angeles"));

    expect(result.current.custom).toEqual({ start: "2026-08-01T08:00", end: "2026-08-01T09:00" });
  });
});

describe("a rolling hour", () => {
  it("is read again every minute, so it keeps ending at the present", () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    vi.setSystemTime(new Date("2026-09-30T12:00:00+03:00"));
    const { result } = render({});
    act(() => result.current.setPreset("last_hour"));
    const first = result.current.range?.to;

    act(() => {
      vi.advanceTimersByTime(60_000);
    });

    expect(Date.parse(result.current.range?.to ?? "") - Date.parse(first ?? "")).toBe(60_000);
    expect(result.current.range?.preset).toBe("last_hour");
  });

  it("does not move a range that is about days", () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    vi.setSystemTime(new Date("2026-09-30T12:00:00+03:00"));
    const { result } = render({});
    const first = result.current.range?.to;

    act(() => {
      vi.advanceTimersByTime(5 * 60_000);
    });

    // `last_week` ends where it was chosen until the reader chooses again, which
    // is right for a question about days and is what the shared provider does.
    expect(result.current.range?.to).toBe(first);
  });

  it("stops rolling when the reader picks something that does not", () => {
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    vi.setSystemTime(new Date("2026-09-30T12:00:00+03:00"));
    const { result } = render({});
    act(() => result.current.setPreset("last_hour"));
    act(() => result.current.setPreset("today"));
    const first = result.current.range?.to;

    act(() => {
      vi.advanceTimersByTime(5 * 60_000);
    });

    expect(result.current.range?.to).toBe(first);
  });
});
